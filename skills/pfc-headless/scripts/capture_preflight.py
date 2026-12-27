"""Bridge-compatible capture entry and static-topology validation."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any


def _solve_text(config: dict[str, Any]) -> str:
    value = config.get("solve")
    if isinstance(value, list):
        return "\n".join(str(item) for item in value).strip()
    return str(value or "").strip()


def _solve_target_error(config: dict[str, Any]) -> str | None:
    for command in _solve_text(config).splitlines():
        match = re.match(
            r"^\s*model\s+solve\s+(?:time|cycles)\s+([0-9.eE+-]+)\s*$",
            command,
            re.I,
        )
        if not match:
            continue
        try:
            target = float(match.group(1))
        except ValueError:
            continue
        if target <= 0:
            return "MODEL_SOLVE_TARGET_NOT_POSITIVE"
    return None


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
    if (
        isinstance(setup, list)
        and not setup
        and not bool(config.get("restore_initial", False))
        and not bool(config.get("allow_empty_model", False))
    ):
        errors.append("MODEL_BUILD_SOURCE_MISSING")
    if not _solve_text(config) and not bool(config.get("allow_no_solve", False)):
        errors.append("MODEL_SOLVE_MISSING")
    target_error = _solve_target_error(config)
    if target_error:
        errors.append(target_error)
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


def _facet_geometry_error(
    wall_id: int,
    facet_id: Any,
    positions: list[list[float]],
    fpos: list[float],
    normal: list[float],
) -> str | None:
    a, b = positions[:2]
    edge1 = [b[i] - a[i] for i in range(3)]
    if len(positions) == 2:
        # PFC2D facets are line segments. The third coordinate is padding.
        if any(point[2] != 0 for point in (a, b, fpos, normal)):
            return "STATIC_WALL_FACET_NONPLANAR:%s:%s" % (wall_id, facet_id)
        cross = [-edge1[1], edge1[0], 0.0]
        edge_scale = math.hypot(*edge1)
        tolerance = 0.0
    else:
        edge2 = [positions[2][i] - a[i] for i in range(3)]
        cross = [
            edge1[1] * edge2[2] - edge1[2] * edge2[1],
            edge1[2] * edge2[0] - edge1[0] * edge2[2],
            edge1[0] * edge2[1] - edge1[1] * edge2[0],
        ]
        edge_scale = max(math.hypot(*edge1), math.hypot(*edge2))
        tolerance = edge_scale * edge_scale * 1.0e-12
    cross_length = math.sqrt(sum(value * value for value in cross))
    normal_length = math.sqrt(sum(value * value for value in normal))
    if cross_length <= tolerance:
        return "STATIC_WALL_FACET_DEGENERATE:%s:%s" % (wall_id, facet_id)
    if normal_length == 0:
        return "STATIC_WALL_FACET_NORMAL_INVALID:%s:%s" % (wall_id, facet_id)
    alignment = abs(
        sum(cross[i] * normal[i] for i in range(3))
    ) / (cross_length * normal_length)
    if alignment < 1.0 - 1.0e-6:
        return "STATIC_WALL_FACET_NORMAL_MISMATCH:%s:%s" % (wall_id, facet_id)
    plane_distance = abs(
        sum((fpos[i] - a[i]) * cross[i] for i in range(3))
    ) / cross_length
    if plane_distance > edge_scale * 1.0e-6:
        return "STATIC_WALL_FACET_POSITION_OFF_PLANE:%s:%s" % (
            wall_id,
            facet_id,
        )
    return None


def validate_static_topology(static: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    dimension = static.get("dimension")
    if isinstance(dimension, bool) or (
        dimension is not None and dimension not in {2, 3}
    ):
        errors.append("STATIC_DIMENSION_INVALID:%s" % dimension)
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
    if isinstance(balls_section, dict) and not balls:
        errors.append("STATIC_BALL_COUNT_ZERO")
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
    vertex_owners: dict[int, set[int]] = {}
    facet_count = 0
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
        vertex_positions: dict[int, list[float]] = {}
        for vertex in vertices:
            if (
                not isinstance(vertex, dict)
                or isinstance(vertex.get("id"), bool)
                or not isinstance(vertex.get("id"), int)
            ):
                errors.append("STATIC_WALL_VERTEX_ID_INVALID:%s" % wall_id)
                continue
            vertex_id = int(vertex["id"])
            if vertex_id in vertex_positions:
                errors.append(
                    "STATIC_WALL_VERTEX_ID_DUPLICATE:%s:%s"
                    % (wall_id, vertex_id)
                )
                continue
            position = vertex.get("position") or []
            if not _finite_vector(position, 3):
                errors.append("STATIC_WALL_VERTEX_POSITION_INVALID:%s" % wall_id)
                continue
            vertex_positions[vertex_id] = [float(value) for value in position[:3]]
            if not isinstance(wall_id, int) or isinstance(wall_id, bool):
                continue
            vertex_owners.setdefault(vertex_id, set()).add(wall_id)

        facets = wall.get("facets")
        if facets is None:
            facets = []
        if not isinstance(facets, list):
            errors.append("STATIC_WALL_FACETS_INVALID:%s" % wall_id)
            continue
        facet_count += len(facets)
        if dimension == 3 and vertex_positions and not facets:
            errors.append("STATIC_WALL_FACETS_MISSING:%s" % wall_id)
        facet_vertices: set[int] = set()
        for facet_index, facet in enumerate(facets):
            if not isinstance(facet, dict):
                errors.append(
                    "STATIC_WALL_FACET_NOT_OBJECT:%s:%d"
                    % (wall_id, facet_index)
                )
                continue
            facet_id = facet.get("id", facet_index + 1)
            vertex_ids = facet.get("vertex_ids")
            expected_vertices = 2 if dimension == 2 else 3
            if (
                not isinstance(vertex_ids, list)
                or len(vertex_ids) != expected_vertices
                or any(
                    isinstance(vertex_id, bool)
                    or not isinstance(vertex_id, int)
                    for vertex_id in vertex_ids
                )
                or len(set(vertex_ids)) != expected_vertices
            ):
                errors.append(
                    "STATIC_WALL_FACET_VERTICES_INVALID:%s:%s"
                    % (wall_id, facet_id)
                )
                continue
            referenced = {int(vertex_id) for vertex_id in vertex_ids}
            facet_vertices.update(referenced)
            missing = referenced - set(vertex_positions)
            if missing:
                errors.append(
                    "STATIC_WALL_FACET_VERTEX_NOT_OWNED:%s:%s:%s"
                    % (wall_id, facet_id, ",".join(map(str, sorted(missing))))
                )
                continue
            fpos = facet.get("position") or []
            normal = facet.get("normal") or []
            if not _finite_vector(fpos, 3):
                errors.append(
                    "STATIC_WALL_FACET_POSITION_INVALID:%s:%s"
                    % (wall_id, facet_id)
                )
                continue
            if not _finite_vector(normal, 3):
                errors.append(
                    "STATIC_WALL_FACET_NORMAL_INVALID:%s:%s"
                    % (wall_id, facet_id)
                )
                continue
            geometry_error = _facet_geometry_error(
                wall_id if isinstance(wall_id, int) and not isinstance(wall_id, bool) else index,
                facet_id,
                [vertex_positions[vertex_id] for vertex_id in vertex_ids],
                [float(value) for value in fpos[:3]],
                [float(value) for value in normal[:3]],
            )
            if geometry_error:
                errors.append(geometry_error)
        if facets and facet_vertices != set(vertex_positions):
            errors.append(
                "STATIC_WALL_FACET_VERTEX_UNION_MISMATCH:%s" % wall_id
            )
    for vertex_id, wall_ids in sorted(vertex_owners.items()):
        if len(wall_ids) > 1:
            errors.append(
                "STATIC_WALL_VERTEX_AMBIGUOUS:%s:%s"
                % (vertex_id, ",".join(map(str, sorted(wall_ids))))
            )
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
        "wall_facet_count": facet_count,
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
