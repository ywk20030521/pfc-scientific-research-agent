"""Classify numerical evidence provenance without promoting scientific validity."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


FORMAL = "FORMAL_AUTHORIZED_RUN"
MANUAL = "MANUAL_PFC_EXECUTION"
AD_HOC = "AD_HOC_ACCEPTANCE_DATA"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _authorization_events(project: Path) -> list[dict[str, Any]]:
    path = project / "audit" / "execution_authorization.jsonl"
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            events.append(value)
    return events


def classify_run(project: str | Path, run_id: str) -> dict[str, Any]:
    project_path = Path(project).resolve()
    run_root = project_path / "runs" / run_id
    run_record = _read_json(run_root / "metadata" / "run.json")
    consumed_events = [
        event for event in _authorization_events(project_path)
        if event.get("event") == "EXECUTION_AUTHORIZATION_CONSUMED"
    ]
    operation_links = [
        event for event in _authorization_events(project_path)
        if event.get("event") == "EXECUTION_OPERATION_COMPLETED"
        and str(event.get("run_id") or "") == str(run_id)
        and any(
            str(event.get("credential_nonce") or "") == str(consumed.get("nonce") or "")
            for consumed in consumed_events
        )
    ]
    formal = (
        bool(run_record)
        and str(run_record.get("run_id") or "") == str(run_id)
        and run_record.get("task_status") == "COMPLETED"
        and (run_record.get("finalization") or {}).get("status") == "VALIDATED"
        and bool(run_record.get("mcp_task_id"))
        and bool(operation_links)
    )
    if formal:
        classification = FORMAL
        reason = "Run is FINALIZED with a matching consumed execution authorization."
    else:
        static = _read_json(run_root / "data" / "static.json")
        if static.get("data_boundary") == "REAL_PFC":
            classification = MANUAL
            reason = "Real PFC data exists but no matching formal authorization trail was found."
        else:
            classification = AD_HOC
            reason = "No complete formal Run or real-PFC capture record was found."
    return {
        "status": "PASS",
        "provenance_class": classification,
        "formal_workflow_eligible": classification == FORMAL,
        "scientific_validation": "NOT_VERIFIED",
        "reason": reason,
        "run_id": str(run_id),
        "execution_nonce": str(run_record.get("execution_nonce") or "") or None,
        "authorization_events": [
            consumed for consumed in consumed_events
            if any(
                str(consumed.get("nonce") or "") == str(link.get("credential_nonce") or "")
                for link in operation_links
            )
        ],
        "operation_links": operation_links,
    }
