#!/usr/bin/env python3
"""Issue a short-lived, signed execution credential from the IT decision ledger."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

from pfc_plugin.runtime import (  # noqa: E402
    WorkflowStore,
    canonical_hash,
    file_sha256,
    read_json,
)
from pfc_plugin.execution_guard import (  # noqa: E402
    OPERATION_ALIASES,
    STOP_WORKFLOW_STATES,
)
from pfc_plugin.workflow_integrity import sign_record, verify_record  # noqa: E402


# Private aliases kept for callers/tests that imported the old helpers.
_sha256 = file_sha256
_canonical_hash = canonical_hash


def _project_file(project_path: Path, reference: Any) -> Path:
    candidate = Path(str(reference or "")).expanduser()
    if not candidate.is_absolute():
        candidate = project_path / candidate
    resolved = candidate.resolve()
    resolved.relative_to(project_path.resolve())
    return resolved


def _same_path(left: Any, right: Any) -> bool:
    if not left or not right:
        return False
    try:
        left_path = os.path.normcase(str(Path(str(left)).expanduser().resolve()))
        right_path = os.path.normcase(str(Path(str(right)).expanduser().resolve()))
        return left_path == right_path
    except OSError:
        return False


def _request_hash(
    *,
    operation: str,
    project_path: str,
    experiment_id: str,
    model_ref: str,
    model_version: str,
    model_hash: str,
    parameter_set_ref: str,
    parameter_version: str,
    run_config: dict[str, Any],
) -> str:
    payload = {
        "operation": operation,
        "project_id": project_path,
        "experiment_id": experiment_id,
        "model_ref": model_ref,
        "model_version": model_version,
        "model_hash": model_hash,
        "parameter_set_ref": parameter_set_ref,
        "parameter_set_version": parameter_version,
        "run_config": run_config,
        "target_object_ref": model_ref,
        "target_object_version": model_version,
        "target_object_hash": model_hash,
    }
    return _canonical_hash(payload)


def issue(
    *,
    ledger_path: Path,
    state_dir: Path,
    authorization_id: str,
    operation: str,
    project_path: Path,
    run_config: dict[str, Any],
    output: Path,
) -> dict[str, Any]:
    ledger_path = ledger_path.resolve()
    state_dir = state_dir.resolve()
    project_path = project_path.resolve()
    ledger = read_json(ledger_path)
    try:
        verify_record(ledger)
    except ValueError as exc:
        raise ValueError("EXECUTION_LEDGER_INTEGRITY_INVALID") from exc
    task = ledger.get("research_task")
    if not isinstance(task, dict):
        raise ValueError("DECISION_LEDGER_TASK_MISSING")
    decisions = {
        str(item.get("decision_id")): item
        for item in task.get("decisions", [])
        if isinstance(item, dict)
    }
    authorizations = {
        str(item.get("authorization_id")): item
        for item in task.get("authorizations", [])
        if isinstance(item, dict)
    }
    auth = authorizations.get(authorization_id)
    if auth is None:
        raise ValueError("EXECUTION_AUTHORIZATION_NOT_FOUND")
    auth_operation = str(auth.get("operation") or "")
    allowed_operations = OPERATION_ALIASES.get(
        str(operation),
        {str(operation)},
    )
    if auth_operation != str(operation) and auth_operation not in allowed_operations:
        raise ValueError(
            "EXECUTION_OPERATION_MISMATCH:%s!=%s"
            % (auth_operation, operation)
        )
    auth_nonce = str(auth.get("nonce") or "")
    audit = project_path / "audit" / "execution_authorization.jsonl"
    if auth_nonce and audit.is_file():
        for line in audit.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("nonce") == auth_nonce:
                raise ValueError("EXECUTION_NONCE_ALREADY_CONSUMED")
    workflow = WorkflowStore(
        state_dir,
        project_id=str(auth.get("project_id") or ""),
        experiment_id=str(auth.get("experiment_id") or ""),
    )
    workflow_record = workflow.load()
    workflow_state = str(workflow_record.get("state") or "")
    if operation in OPERATION_ALIASES["instance.stop"]:
        allowed_states = STOP_WORKFLOW_STATES
    else:
        allowed_states = frozenset({"SIMULATION_READY"})
    if workflow_state not in allowed_states:
        raise ValueError(
            "EXECUTION_WORKFLOW_STAGE_INVALID:%s" % workflow_state
        )
    if str(workflow_record.get("project_id") or "") != str(auth.get("project_id") or ""):
        raise ValueError(
            "EXECUTION_WORKFLOW_PROJECT_MISMATCH: workflow=%r authorization=%r"
            % (
                workflow_record.get("project_id"),
                auth.get("project_id"),
            )
        )
    workflow_experiment = str(workflow_record.get("experiment_id") or "")
    authorized_experiment = str(auth.get("experiment_id") or "")
    if not workflow_experiment:
        hint = (
            repr(authorized_experiment)
            if authorized_experiment
            else "<the P3 experiment_id>"
        )
        raise ValueError(
            "EXECUTION_WORKFLOW_EXPERIMENT_UNSET: the signed workflow has no "
            "experiment_id; call workflow_create with experiment_id=%s to "
            "adopt it before issuing a credential" % hint
        )
    if workflow_experiment != authorized_experiment:
        raise ValueError(
            "EXECUTION_WORKFLOW_EXPERIMENT_MISMATCH: workflow=%r "
            "authorization=%r"
            % (workflow_experiment, authorized_experiment)
        )
    ledger_binding = (workflow_record.get("objects") or {}).get("decision_ledger")
    if not ledger_binding:
        raise ValueError("EXECUTION_DECISION_LEDGER_NOT_BOUND")
    if Path(str(ledger_binding.get("resolved_path") or "")).resolve() != ledger_path:
        raise ValueError("EXECUTION_DECISION_LEDGER_PATH_MISMATCH")
    if ledger_binding.get("content_hash") != file_sha256(ledger_path):
        raise ValueError("EXECUTION_DECISION_LEDGER_HASH_STALE")
    decision = decisions.get(str(auth.get("decision_id") or ""))
    if decision is None or decision.get("status") != "CONFIRMED":
        raise ValueError("EXECUTION_DECISION_NOT_CONFIRMED")
    if decision.get("decision_kind") != "OPERATION_PERMIT":
        raise ValueError("EXECUTION_DECISION_KIND_NOT_OPERATION_PERMIT")
    if not isinstance(decision.get("user_response"), dict) or decision["user_response"].get("confirmed") is not True:
        raise ValueError("EXECUTION_USER_RESPONSE_NOT_CONFIRMED")
    required = (
        "project_id", "project_path", "experiment_id", "model_ref",
        "model_hash", "parameter_set_ref", "parameter_set_hash",
        "run_config_hash", "nonce", "expires_utc",
    )
    missing = [name for name in required if not auth.get(name)]
    if missing:
        raise ValueError("EXECUTION_AUTHORIZATION_BINDING_INCOMPLETE:" + ",".join(missing))
    if auth.get("revoked") is True or auth.get("decision_kind") != "operation_permit":
        raise ValueError("EXECUTION_AUTHORIZATION_INVALID")
    if str(auth.get("context_version") or "") != str(task.get("context_version") or ""):
        raise ValueError("EXECUTION_CONTEXT_VERSION_STALE")
    try:
        expires = datetime.fromisoformat(str(auth["expires_utc"]).replace("Z", "+00:00"))
        if expires <= datetime.now(timezone.utc):
            raise ValueError("EXECUTION_AUTHORIZATION_EXPIRED")
    except ValueError as exc:
        if "EXECUTION_AUTHORIZATION_EXPIRED" in str(exc):
            raise
        raise ValueError("EXECUTION_AUTHORIZATION_EXPIRY_INVALID") from exc
    if not _same_path(auth["project_path"], project_path):
        raise ValueError("EXECUTION_PROJECT_MISMATCH")
    for label, ref_key, hash_key in (
        ("MODEL", "model_ref", "model_hash"),
        ("PARAMETER_SET", "parameter_set_ref", "parameter_set_hash"),
    ):
        try:
            bound_file = _project_file(project_path, auth.get(ref_key))
        except (OSError, ValueError) as exc:
            raise ValueError(f"EXECUTION_{label}_PATH_OUTSIDE_PROJECT") from exc
        if not bound_file.is_file():
            raise ValueError(f"EXECUTION_{label}_FILE_NOT_FOUND")
        if _sha256(bound_file) != str(auth.get(hash_key) or ""):
            raise ValueError(f"EXECUTION_{label}_FILE_HASH_STALE")
    if _canonical_hash(run_config) != str(auth.get("run_config_hash") or ""):
        raise ValueError(
            "EXECUTION_RUN_CONFIG_MISMATCH: provided=%r authorized=%r"
            % (
                _canonical_hash(run_config),
                auth.get("run_config_hash"),
            )
        )
    workflow_objects = workflow_record.get("objects") or {}
    for object_type, ref_key, hash_key in (
        ("model", "model_ref", "model_hash"),
        ("parameter_set", "parameter_set_ref", "parameter_set_hash"),
    ):
        binding = workflow_objects.get(object_type)
        if not binding or binding.get("verified") is not True:
            raise ValueError("EXECUTION_WORKFLOW_OBJECT_NOT_VERIFIED:%s" % object_type)
        bound_path = Path(str(binding.get("resolved_path") or "")).resolve()
        try:
            expected_path = _project_file(project_path, auth.get(ref_key))
        except (OSError, ValueError) as exc:
            raise ValueError("EXECUTION_WORKFLOW_OBJECT_PATH_INVALID:%s" % object_type) from exc
        if bound_path != expected_path:
            raise ValueError(
                "EXECUTION_WORKFLOW_OBJECT_MISMATCH:%s workflow=%s authorized=%s"
                % (object_type, bound_path, expected_path)
            )
        if binding.get("content_hash") != str(auth.get(hash_key) or ""):
            raise ValueError("EXECUTION_WORKFLOW_OBJECT_HASH_STALE:%s" % object_type)
    run_config_binding = workflow_objects.get("run_config")
    if not run_config_binding or run_config_binding.get("verified") is not True:
        raise ValueError("EXECUTION_WORKFLOW_RUN_CONFIG_NOT_VERIFIED")
    run_config_path = Path(
        str(run_config_binding.get("resolved_path") or "")
    ).resolve()
    if not run_config_path.is_file():
        raise ValueError("EXECUTION_WORKFLOW_RUN_CONFIG_NOT_FOUND")
    if run_config_binding.get("content_hash") != file_sha256(run_config_path):
        raise ValueError("EXECUTION_WORKFLOW_RUN_CONFIG_FILE_HASH_STALE")
    try:
        bound_run_config = read_json(run_config_path)
    except (OSError, ValueError) as exc:
        raise ValueError("EXECUTION_WORKFLOW_RUN_CONFIG_INVALID") from exc
    if _canonical_hash(bound_run_config) != str(auth.get("run_config_hash") or ""):
        raise ValueError(
            "EXECUTION_WORKFLOW_RUN_CONFIG_MISMATCH: bound=%r authorized=%r"
            % (
                _canonical_hash(bound_run_config),
                auth.get("run_config_hash"),
            )
        )
    transition_receipts = workflow_record.get("transition_receipts") or {}
    transition_receipt = next(
        (
            receipt
            for receipt in reversed(list(transition_receipts.values()))
            if receipt.get("from_state") == "CALIBRATION_READY"
            and receipt.get("to_state") == "SIMULATION_READY"
        ),
        None,
    )
    if transition_receipt is None:
        raise ValueError("EXECUTION_TRANSITION_RECEIPT_REQUIRED")
    transition_receipt_id = str(
        transition_receipt.get("transition_id") or ""
    )
    if not transition_receipt_id:
        raise ValueError("EXECUTION_TRANSITION_RECEIPT_INVALID")
    workflow_snapshot = {
        "state": str(workflow_record.get("state") or ""),
        "record_path": str(workflow.record_path),
        "record_version": int(workflow_record.get("record_version") or 0),
        "record_sha256": _sha256(workflow.record_path),
        "transition_receipt_id": transition_receipt_id,
        "transition_receipt_sha256": _canonical_hash(transition_receipt),
    }

    binding = {
        "operation": operation,
        "project_id": str(auth["project_id"]),
        "project_path": str(project_path),
        "experiment_id": str(auth["experiment_id"]),
        "target": str(auth.get("target") or ""),
        "scope": str(auth.get("scope") or ""),
        "model_ref": str(auth["model_ref"]),
        "model_version": str(auth.get("model_version") or ""),
        "model_hash": str(auth["model_hash"]),
        "parameter_set_ref": str(auth["parameter_set_ref"]),
        "parameter_set_version": str(auth.get("parameter_version") or ""),
        "parameter_version": str(auth.get("parameter_version") or ""),
        "parameter_set_hash": str(auth["parameter_set_hash"]),
        "matrix_version": str(auth.get("matrix_version") or ""),
        "assumption_version": str(auth.get("assumption_version") or ""),
        "context_version": str(auth.get("context_version") or ""),
        "run_config": run_config,
        "run_config_hash": str(auth["run_config_hash"]),
        "expires_utc": str(auth["expires_utc"]),
    }
    binding["request_hash"] = _request_hash(
        operation=operation,
        project_path=str(project_path),
        experiment_id=str(auth["experiment_id"]),
        model_ref=str(auth["model_ref"]),
        model_version=str(auth.get("model_version") or ""),
        model_hash=str(auth["model_hash"]),
        parameter_set_ref=str(auth["parameter_set_ref"]),
        parameter_version=str(auth.get("parameter_version") or ""),
        run_config=run_config,
    )
    credential = sign_record({
        "schema_version": "1.0.0",
        "authorization_id": authorization_id,
        "decision_id": str(auth["decision_id"]),
        "nonce": str(auth["nonce"]),
        "expires_utc": str(auth["expires_utc"]),
        "decision_ledger": {
            "path": str(ledger_path),
            "snapshot_sha256": _sha256(ledger_path),
        },
        "workflow": workflow_snapshot,
        "authorization": dict(auth),
        "decision": dict(decision),
        "binding": binding,
    })
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(
        json.dumps(credential, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, output)
    return credential


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--authorization-id", required=True)
    parser.add_argument("--operation", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument(
        "--run-config",
        default="{}",
        help="Run configuration as a JSON object or path to a JSON file",
    )
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        value = args.run_config
        candidate = Path(value).expanduser()
        if candidate.is_file():
            run_config = read_json(candidate)
        else:
            run_config = json.loads(value)
        if not isinstance(run_config, dict):
            raise ValueError("run-config must be a JSON object")
        result = issue(
            ledger_path=Path(args.ledger),
            state_dir=Path(args.state_dir),
            authorization_id=args.authorization_id,
            operation=args.operation.replace("-", "_"),
            project_path=Path(args.project),
            run_config=run_config,
            output=Path(args.output),
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({
        "status": "PASS",
        "authorization_id": result["authorization_id"],
        "decision_id": result["decision_id"],
        "output": str(Path(args.output).resolve()),
        "expires_utc": result["expires_utc"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
