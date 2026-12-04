"""Shared workflow decision policy for gateway transitions and host hooks."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


STATE_ORDER = {
    "PROJECT_READY": 0,
    "RESEARCH_PLANNING": 1,
    "CALIBRATION_READY": 2,
    "SIMULATION_READY": 3,
    "DATA_READY": 4,
    "ANALYSIS_READY": 5,
    "EVIDENCE_REVIEW": 6,
    "REPORT_READY": 7,
}


def display_stage(state: str) -> str:
    return {
        "PROJECT_READY": "P1",
        "RESEARCH_PLANNING": "P1",
        "CALIBRATION_READY": "P2",
        "SIMULATION_READY": "P3",
        "DATA_READY": "P4",
        "ANALYSIS_READY": "P4",
        "EVIDENCE_REVIEW": "P4",
        "REPORT_READY": "P4",
        "BLOCKED": "HOLD",
        "FAILED": "HOLD",
        "INTERRUPTED": "HOLD",
        "RECOVERY_REQUIRED": "P3",
        "SAFETY_STOPPED": "HOLD",
        "CANCELLED": "HOLD",
    }.get(state, "P1")


def state_index(state: str) -> int | None:
    return STATE_ORDER.get(state)


def _path(root: str | Path | None = None) -> Path:
    base = Path(root) if root else Path(__file__).resolve().parents[2]
    return base / "hooks" / "decision_gates.json"


def load(root: str | Path | None = None) -> dict[str, Any]:
    value = json.loads(_path(root).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("DECISION_GATES_INVALID")
    return value


def _readiness_map(root: str | Path | None = None) -> dict[str, Any]:
    return load(root).get("readiness") or {}


def missing_readiness(
    stage: str,
    confirmed_topics: list[str],
    *,
    root: str | Path | None = None,
) -> list[str]:
    missing: list[str] = []
    entries = _readiness_map(root).get(stage) or {}
    for key, spec in entries.items():
        tokens = spec.get("match_any") or []
        if not any(
            str(token) in str(topic)
            for token in tokens
            for topic in confirmed_topics
        ):
            missing.append(str(key))
    return missing


def state_topics(
    state: str,
    *,
    root: str | Path | None = None,
) -> list[str]:
    gates = load(root).get("canonical_state_topics") or {}
    return [str(item) for item in gates.get(state, [])]


def transition_requirements(
    target_state: str,
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    gates = load(root).get("transition_decisions") or {}
    value = gates.get(target_state)
    return dict(value) if isinstance(value, dict) else {}
