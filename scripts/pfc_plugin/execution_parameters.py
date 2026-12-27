"""Deterministic loading-parameter consistency across design, execution and data.

The build manifest records the *design* loading speed on the nominal geometry.
Post-build platen adjustment can shorten the specimen and therefore re-apply a
different final speed.  This module extracts all three layers from the formal
Run artifacts and reports explicit mismatches instead of trusting one source.
"""

from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path
from typing import Any


_COMMAND_RE = re.compile(
    r"wall\s+attribute\s+velocity-([xyz])\s+"
    r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
    r".*?\bname\s+['\"]?top['\"]?",
    re.IGNORECASE,
)


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _close(left: float | None, right: float | None, rel: float = 1.0e-6) -> bool:
    if left is None or right is None:
        return False
    return abs(left - right) <= rel * max(abs(left), abs(right), 1.0e-12)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _command_velocity(run_dir: Path, axis: str) -> dict[str, Any] | None:
    trace = run_dir / "command_trace.jsonl"
    try:
        lines = trace.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    selected: dict[str, Any] | None = None
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if str(record.get("status") or "").upper() != "PASS":
            continue
        match = _COMMAND_RE.search(str(record.get("command") or ""))
        if not match:
            continue
        if match.group(1).lower() != axis:
            continue
        signed = float(match.group(2))
        selected = {
            "command": str(record.get("command")),
            "label": record.get("label"),
            "velocity_signed_m_s": signed,
            "velocity_magnitude_m_s": abs(signed),
        }
    return selected


def _observed_velocity(
    run_dir: Path,
    axis: str,
    top_position: float | None,
    bottom_position: float | None,
) -> dict[str, Any] | None:
    frame_index = run_dir / "data" / "raw" / "frame_index.csv"
    try:
        with frame_index.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except OSError:
        return None
    if len(rows) < 2:
        return None
    columns = [name for name in rows[0] if re.fullmatch(r"wall\d+_%s" % axis, name)]
    if not columns:
        return None
    first, last = rows[0], rows[-1]
    chosen = None
    for column in columns:
        value = _finite(first.get(column))
        if value is None:
            continue
        if top_position is not None and abs(value - top_position) <= 1.0e-6:
            chosen = column
            break
    if chosen is None:
        # Fallback: the top platen is the maximum coordinate along the axis.
        candidates = [
            (value, column)
            for column in columns
            if (value := _finite(first.get(column))) is not None
        ]
        if not candidates:
            return None
        chosen = max(candidates)[1]
    start = _finite(first.get(chosen))
    end = _finite(last.get(chosen))
    t0 = _finite(first.get("mechanical_time_total"))
    t1 = _finite(last.get("mechanical_time_total"))
    if start is None or end is None or t0 is None or t1 is None or t1 <= t0:
        return None
    signed = (end - start) / (t1 - t0)
    return {
        "column": chosen,
        "start_m": start,
        "end_m": end,
        "start_time_s": t0,
        "end_time_s": t1,
        "velocity_signed_m_s": signed,
        "velocity_magnitude_m_s": abs(signed),
        "source": str(frame_index),
    }


def _static_wall_endpoints(run_dir: Path, axis: str) -> tuple[float | None, float | None]:
    """Read initial top/bottom platen positions along axis from data/static.json.

    Used when HL platen seating was disabled (explicit program-spec loading), so
    result.json has no build_adjustment block. Never fabricates a value: returns
    (None, None) if static.json or valid wall positions are unavailable.
    """
    if axis not in {"x", "y", "z"}:
        return None, None
    static = _read_json(run_dir / "data" / "static.json")
    if not static:
        return None, None
    raw_walls = static.get("walls")
    if isinstance(raw_walls, dict):
        walls_list = raw_walls.get("walls") or []
    elif isinstance(raw_walls, list):
        walls_list = raw_walls
    else:
        walls_list = []
    positions: dict[int, list[Any]] = {}
    for item in walls_list:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        try:
            wid = int(item["id"])
        except (TypeError, ValueError):
            continue
        pos = item.get("position")
        if isinstance(pos, (list, tuple)):
            positions[wid] = list(pos)
    if len(positions) < 2:
        return None, None
    k = "xyz".index(axis)
    roles = static.get("wall_roles") if isinstance(static.get("wall_roles"), dict) else {}
    top_id, bottom_id = roles.get("top"), roles.get("bottom")
    top_val = bottom_val = None
    if top_id is not None and bottom_id is not None:
        try:
            t_pos = positions.get(int(top_id))
            b_pos = positions.get(int(bottom_id))
            if t_pos is not None and b_pos is not None and len(t_pos) > k and len(b_pos) > k:
                top_val = _finite(t_pos[k])
                bottom_val = _finite(b_pos[k])
        except (TypeError, ValueError):
            top_val = bottom_val = None
    if top_val is None or bottom_val is None:
        coords = [_finite(p[k]) for p in positions.values() if len(p) > k and _finite(p[k]) is not None]
        if len(coords) >= 2:
            top_val, bottom_val = max(coords), min(coords)
        else:
            return None, None
    return top_val, bottom_val


def assess_run_loading(run_dir: str | Path) -> dict[str, Any]:
    """Return design/executed/observed loading parameters and consistency."""
    run_dir = Path(run_dir)
    result_path = run_dir / "data" / "metadata" / "result.json"
    result = _read_json(result_path)
    if not result:
        return {
            "status": "NOT_AVAILABLE",
            "reason": "result.json missing or unreadable",
            "run_dir": str(run_dir),
            "issues": [],
        }
    config = result.get("config") if isinstance(result.get("config"), dict) else {}
    build = config.get("build_provenance") if isinstance(config.get("build_provenance"), dict) else {}
    loading = build.get("loading") if isinstance(build.get("loading"), dict) else {}
    adjustment = result.get("build_adjustment") if isinstance(result.get("build_adjustment"), dict) else {}
    axis = str(loading.get("axis") or adjustment.get("axis") or config.get("load_axis") or "").lower()
    design_speed = _finite(loading.get("top_velocity_m_s"))
    target_strain = _finite(loading.get("target_strain"))
    duration = _finite(loading.get("duration_s"))
    nominal_length = _finite(loading.get("characteristic_length_m"))
    actual_length = _finite(adjustment.get("actual_length_m"))
    length_source = "result.json build_adjustment" if actual_length is not None else None
    adjustment_top = _finite(adjustment.get("top_position"))
    adjustment_bottom = _finite(adjustment.get("bottom_position"))
    if actual_length is None and axis:
        static_top, static_bottom = _static_wall_endpoints(run_dir, axis)
        if static_top is not None and static_bottom is not None and static_top != static_bottom:
            actual_length = abs(static_top - static_bottom)
            length_source = "data/static.json initial platen separation"
            if adjustment_top is None:
                adjustment_top = static_top
            if adjustment_bottom is None:
                adjustment_bottom = static_bottom
    adjustment_speed = _finite(adjustment.get("loading_velocity_m_s"))
    command = _command_velocity(run_dir, axis) if axis else None
    observed = _observed_velocity(
        run_dir,
        axis,
        adjustment_top,
        adjustment_bottom,
    ) if axis else None
    expected_from_actual = (
        target_strain * actual_length / duration
        if target_strain is not None and actual_length is not None and duration
        else None
    )
    executed_magnitude = adjustment_speed
    if executed_magnitude is None and command is not None:
        executed_magnitude = command["velocity_magnitude_m_s"]
    signed_candidates = [
        item["velocity_signed_m_s"]
        for item in (command, observed)
        if isinstance(item, dict) and _finite(item.get("velocity_signed_m_s")) is not None
    ]
    executed_signed = signed_candidates[0] if signed_candidates else None

    checks = {
        "design_present": design_speed is not None and bool(axis),
        "executed_present": executed_magnitude is not None,
        "expected_from_actual_length_matches_executed": _close(
            expected_from_actual, executed_magnitude
        ),
        "command_matches_executed": (
            _close(command["velocity_magnitude_m_s"], executed_magnitude)
            if command is not None
            else None
        ),
        "observed_matches_executed": (
            _close(observed["velocity_magnitude_m_s"], executed_magnitude, rel=1.0e-3)
            if observed is not None
            else None
        ),
        "observed_signed_matches_command": (
            _close(observed["velocity_signed_m_s"], command["velocity_signed_m_s"], rel=1.0e-3)
            if observed is not None and command is not None
            else None
        ),
        "design_matches_nominal": (
            _close(design_speed, target_strain * nominal_length / duration)
            if (
                design_speed is not None
                and target_strain is not None
                and nominal_length is not None
                and duration
            )
            else None
        ),
    }
    issues = [name for name, value in checks.items() if value is False]
    if design_speed is None and executed_magnitude is None:
        status = "NOT_AVAILABLE"
    elif issues:
        status = "CONFLICT"
    else:
        status = "PASS"
    return {
        "status": status,
        "run_dir": str(run_dir),
        "result_path": str(result_path),
        "axis": axis,
        "design": {
            "top_velocity_m_s": design_speed,
            "target_strain": target_strain,
            "duration_s": duration,
            "characteristic_length_m": nominal_length,
            "source": "run.json build_provenance.loading",
        },
        "executed": {
            "velocity_magnitude_m_s": executed_magnitude,
            "velocity_signed_m_s": executed_signed,
            "actual_length_m": actual_length,
            "actual_length_source": length_source,
            "expected_from_actual_length_m_s": expected_from_actual,
            "build_adjustment": adjustment or None,
            "command": command,
            "source": "result.json build_adjustment + command_trace.jsonl",
        },
        "observed": observed,
        "checks": checks,
        "issues": issues,
    }


def velocity_token(magnitude: float | None) -> str:
    if magnitude is None:
        return "NOT_RECORDED"
    return "%s m/s" % format(float(magnitude), ".6g")


def report_loading_issues(report_text: str, assessment: dict[str, Any]) -> list[str]:
    """Check that a report states the executed speed, not only the design one."""
    if not isinstance(assessment, dict) or assessment.get("status") != "PASS":
        return []
    magnitude = (assessment.get("executed") or {}).get("velocity_magnitude_m_s")
    token = velocity_token(_finite(magnitude))
    issues: list[str] = []
    if token != "NOT_RECORDED" and token not in report_text:
        issues.append("REPORT_EXECUTED_VELOCITY_MISSING:%s" % token)
    return issues


def ledger_loading_issues(ledger: dict[str, Any], assessment: dict[str, Any]) -> list[str]:
    """Check the formal RE ledger records the executed parameters."""
    if not isinstance(assessment, dict) or assessment.get("status") != "PASS":
        return []
    executed = assessment.get("executed") or {}
    magnitude = _finite(executed.get("velocity_magnitude_m_s"))
    actual_length = _finite(executed.get("actual_length_m"))
    objects = ledger.get("objects") if isinstance(ledger.get("objects"), dict) else {}
    experiments = [
        item for item in objects.values()
        if isinstance(item, dict) and item.get("object_type") == "Experiment"
    ]
    if not experiments:
        return ["LEDGER_EXPERIMENT_MISSING"]
    issues: list[str] = []
    for experiment in experiments:
        conditions = experiment.get("conditions") if isinstance(experiment.get("conditions"), dict) else {}
        recorded = conditions.get("loading_execution")
        if not isinstance(recorded, dict):
            issues.append("LEDGER_LOADING_EXECUTION_MISSING")
            continue
        if not _close(_finite(recorded.get("velocity_magnitude_m_s")), magnitude):
            issues.append("LEDGER_LOADING_VELOCITY_MISMATCH")
        if actual_length is not None and not _close(
            _finite(recorded.get("actual_length_m")), actual_length
        ):
            issues.append("LEDGER_LOADING_LENGTH_MISMATCH")
    return issues
