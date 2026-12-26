"""Shared Workflow snapshot checks for credential issuance and execution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .runtime import canonical_hash, file_sha256
from .workflow_integrity import verify_record


OPERATION_ALIASES = {
    "run.prepare": {"pilot_run", "run.prepare", "prepare_run"},
    "run.start": {"pilot_run", "run.start", "start_run"},
    "run.execute": {"pilot_run", "run.execute", "execute_run"},
    "run.retry": {"run.retry", "retry_run"},
    "run.recover": {"run.recover", "recover_run"},
    "run.interrupt": {"run.interrupt", "interrupt_run"},
    "run.brake": {"run.brake", "brake_run"},
    "run.finalize": {"run.finalize", "finalize_run"},
    "instance.start": {"instance.start", "start_instance"},
    "instance.stop": {"instance.stop", "stop_instance"},
}

# Instance release must remain possible after a successful Run has moved past
# SIMULATION_READY into post-processing, and after abnormal terminal states.
STOP_WORKFLOW_STATES = frozenset({
    "SIMULATION_READY",
    "DATA_READY",
    "ANALYSIS_READY",
    "EVIDENCE_REVIEW",
    "REPORT_READY",
    "INTERRUPTED",
    "FAILED",
    "RECOVERY_REQUIRED",
    "BLOCKED",
    "CANCELLED",
    "SAFETY_STOPPED",
})

def workflow_snapshot_reasons(
    credential: dict[str, Any],
    *,
    expected_project_id: str | None = None,
    operation: str | None = None,
) -> tuple[list[str], dict[str, Any] | None]:
    snapshot = credential.get("workflow")
    if not isinstance(snapshot, dict):
        return ["EXECUTION_WORKFLOW_SNAPSHOT_REQUIRED"], None
    record_path = Path(str(snapshot.get("record_path") or "")).expanduser()
    if not record_path.is_file():
        return ["EXECUTION_WORKFLOW_SNAPSHOT_MISSING"], None
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        verify_record(record)
    except (OSError, json.JSONDecodeError, ValueError):
        return ["EXECUTION_WORKFLOW_SNAPSHOT_UNTRUSTED"], None

    reasons: list[str] = []
    if file_sha256(record_path) != str(snapshot.get("record_sha256") or ""):
        reasons.append("EXECUTION_WORKFLOW_SNAPSHOT_STALE")
    stop_operation = str(operation or "") in OPERATION_ALIASES["instance.stop"]
    if stop_operation:
        if record.get("state") not in STOP_WORKFLOW_STATES:
            reasons.append("EXECUTION_WORKFLOW_STAGE_MISMATCH")
    elif record.get("state") != "SIMULATION_READY":
        reasons.append("EXECUTION_WORKFLOW_STAGE_MISMATCH")
    if expected_project_id is not None and str(
        record.get("project_id") or ""
    ) != str(expected_project_id):
        reasons.append("EXECUTION_WORKFLOW_PROJECT_MISMATCH")
    if int(record.get("record_version") or 0) != int(
        snapshot.get("record_version") or 0
    ):
        reasons.append("EXECUTION_WORKFLOW_VERSION_STALE")
    receipt_id = str(snapshot.get("transition_receipt_id") or "")
    receipt = (record.get("transition_receipts") or {}).get(receipt_id)
    if not isinstance(receipt, dict):
        reasons.append("EXECUTION_TRANSITION_RECEIPT_MISSING")
    else:
        if (
            receipt.get("from_state") != "CALIBRATION_READY"
            or receipt.get("to_state") != "SIMULATION_READY"
        ):
            reasons.append("EXECUTION_TRANSITION_STAGE_MISMATCH")
        if canonical_hash(receipt) != str(
            snapshot.get("transition_receipt_sha256") or ""
        ):
            reasons.append("EXECUTION_TRANSITION_RECEIPT_STALE")
    return reasons, record


def credential_operation_reasons(
    credential: dict[str, Any],
    *,
    operation: str,
    allowed_aliases: dict[str, set[str]],
) -> list[str]:
    auth = credential.get("authorization") or {}
    binding = credential.get("binding") or {}
    allowed = allowed_aliases.get(operation, {operation})
    auth_operation = str(auth.get("operation") or "")
    binding_operation = str(binding.get("operation") or auth_operation)
    reasons: list[str] = []
    if auth_operation not in allowed:
        reasons.append("EXECUTION_OPERATION_MISMATCH")
    if binding_operation not in allowed:
        reasons.append("EXECUTION_BINDING_OPERATION_MISMATCH")
    return reasons


def decision_ledger_snapshot_reasons(
    credential: dict[str, Any],
) -> list[str]:
    ledger_ref = credential.get("decision_ledger")
    if not isinstance(ledger_ref, dict):
        return ["EXECUTION_DECISION_LEDGER_SNAPSHOT_REQUIRED"]
    ledger_path = Path(str(ledger_ref.get("path") or "")).expanduser()
    if not ledger_path.is_file():
        return ["EXECUTION_DECISION_LEDGER_MISSING"]
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        verify_record(ledger)
    except (OSError, json.JSONDecodeError, ValueError):
        return ["EXECUTION_DECISION_LEDGER_UNTRUSTED"]
    reasons: list[str] = []
    if file_sha256(ledger_path) != str(
        ledger_ref.get("snapshot_sha256") or ""
    ):
        reasons.append("EXECUTION_DECISION_LEDGER_STALE")
    task = ledger.get("research_task")
    if not isinstance(task, dict):
        reasons.append("EXECUTION_DECISION_LEDGER_INVALID")
    return reasons
