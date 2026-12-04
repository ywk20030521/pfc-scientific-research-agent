"""Bridge-compatible capture entry and static-topology validation."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def validate_capture_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(config, dict):
        return ["CAPTURE_CONFIG_NOT_OBJECT"]
    for key in ("run_id", "case_id"):
        if config.get(key) in (None, ""):
            errors.append("CAPTURE_CONFIG_REQUIRED:%s" % key)
    setup = config.get("setup", [])
    if not isinstance(setup, list) or not all(
        isinstance(item, str) for item in setup
    ):
        errors.append("CAPTURE_SETUP_MUST_BE_STRING_LIST")
    sample_mode = str(config.get("sample_mode", "cycle"))
    if sample_mode not in {"cycle", "time", "event"}:
        errors.append("CAPTURE_SAMPLE_MODE_INVALID:%s" % sample_mode)
    return errors


def create_bridge_entry(
    entry_dir: Path,
    config_path: Path,
    trace_path: Path,
) -> Path:
    """Write a minimal submitted entry so Bridge never rewrites capture_case."""
    entry_dir = entry_dir.resolve()
    path = entry_dir / "bridge_entry.py"
    capture_path = entry_dir / "capture_case.py"
    source = f"""# -*- coding: utf-8 -*-
import importlib.util
import os
import sys

ENTRY_DIR = r'{entry_dir}'
CONFIG = r'{config_path.resolve()}'
TRACE = r'{trace_path.resolve()}'
CAPTURE = r'{capture_path.resolve()}'
sys.path.insert(0, ENTRY_DIR)
os.environ['PFC_LIVE_CAPTURE_CONFIG'] = CONFIG
os.environ['PFC_COMMAND_TRACE_PATH'] = TRACE
sys.dont_write_bytecode = True

_spec = importlib.util.spec_from_file_location('pfc_capture_run_entry', CAPTURE)
if _spec is None or _spec.loader is None:
    raise RuntimeError('Unable to load capture_case.py for this Run')
_capture_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _capture_module
_spec.loader.exec_module(_capture_module)

_capture_status = int(_capture_module.main())
if _capture_status != 0:
    raise RuntimeError(f"PFC capture returned status {{_capture_status}}")
"""
    path.write_text(source, encoding="utf-8", newline="\n")
    return path


def _finite_vector(value: Any, dimensions: int = 3) -> bool:
    try:
        numbers = [float(item) for item in list(value)]
    except (TypeError, ValueError):
        return False
    return len(numbers) >= dimensions and all(math.isfinite(item) for item in numbers[:dimensions])


def validate_static_topology(static: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    balls_section = static.get("balls")
    walls_section = static.get("walls")
    balls = balls_section.get("balls") if isinstance(balls_section, dict) else None
    walls = walls_section.get("walls") if isinstance(walls_section, dict) else None
    if not isinstance(balls, list):
        errors.append("STATIC_BALLS_LIST_MISSING")
        balls = []
    if not isinstance(walls, list):
        errors.append("STATIC_WALLS_LIST_MISSING")
        walls = []
    if isinstance(balls_section, dict) and balls_section.get("count") != len(balls):
        errors.append("STATIC_BALL_COUNT_MISMATCH")
    if isinstance(walls_section, dict) and walls_section.get("count") != len(walls):
        errors.append("STATIC_WALL_COUNT_MISMATCH")
    seen_balls: set[int] = set()
    for index, ball in enumerate(balls):
        if not isinstance(ball, dict):
            errors.append("STATIC_BALL_NOT_OBJECT:%d" % index)
            continue
        ball_id = ball.get("id")
        if isinstance(ball_id, bool) or not isinstance(ball_id, int):
            errors.append("STATIC_BALL_ID_INVALID:%d" % index)
        elif ball_id in seen_balls:
            errors.append("STATIC_BALL_ID_DUPLICATE:%d" % ball_id)
        else:
            seen_balls.add(ball_id)
        if not _finite_vector(
            [ball.get("x"), ball.get("y"), ball.get("z")],
            3,
        ):
            errors.append("STATIC_BALL_POSITION_INVALID:%s" % ball_id)
        radius = ball.get("radius")
        if (
            isinstance(radius, bool)
            or not isinstance(radius, (int, float))
            or not math.isfinite(float(radius))
            or float(radius) <= 0
        ):
            errors.append("STATIC_BALL_RADIUS_INVALID:%s" % ball_id)
    seen_walls: set[int] = set()
    for index, wall in enumerate(walls):
        if not isinstance(wall, dict):
            errors.append("STATIC_WALL_NOT_OBJECT:%d" % index)
            continue
        wall_id = wall.get("id")
        if isinstance(wall_id, bool) or not isinstance(wall_id, int):
            errors.append("STATIC_WALL_ID_INVALID:%d" % index)
        elif wall_id in seen_walls:
            errors.append("STATIC_WALL_ID_DUPLICATE:%d" % wall_id)
        else:
            seen_walls.add(wall_id)
        vertices = wall.get("vertices")
        if not isinstance(vertices, list):
            errors.append("STATIC_WALL_VERTICES_MISSING:%s" % wall_id)
            continue
        for vertex in vertices:
            if not isinstance(vertex, dict) or not isinstance(vertex.get("id"), int):
                errors.append("STATIC_WALL_VERTEX_ID_INVALID:%s" % wall_id)
                continue
            if not _finite_vector((vertex.get("position") or []), 3):
                errors.append("STATIC_WALL_VERTEX_POSITION_INVALID:%s" % wall_id)
    return {
        "status": "PASS" if not errors else "FAIL",
        "errors": errors,
        "ball_count": len(balls),
        "wall_count": len(walls),
        "wall_vertex_count": sum(
            len(wall.get("vertices") or [])
            for wall in walls
            if isinstance(wall, dict)
        ),
    }


def validate_static_file(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "FAIL",
            "errors": ["STATIC_JSON_INVALID:%s" % exc],
        }
    if not isinstance(value, dict):
        return {"status": "FAIL", "errors": ["STATIC_JSON_NOT_OBJECT"]}
    return validate_static_topology(value)
