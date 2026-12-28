"""Fail-closed execution authorization consumed by every formal HL entry."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict

from .cli_authorization import (
    build_request_from_cli,
    configure_cli_authorization,
    load_credential_file,
)
from .common import HeadlessError, append_audit, utc_now
from .controlled_execution import VerificationResult
from .policy_authorization import authorize

PLUGIN_ROOT = Path(__file__).resolve().parents[4]
PLUGIN_SCRIPTS = PLUGIN_ROOT / "scripts"

def _canonical_hash(value: Any) -> str:
    raw = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _same_path(left: Any, right: Any) -> bool:
    if not left or not right:
        return False
    try:
        left_path = os.path.normcase(str(Path(str(left)).expanduser().resolve()))
        right_path = os.path.normcase(str(Path(str(right)).expanduser().resolve()))
        return left_path == right_path
    except OSError:
        return False


def _project_file(project_path: Path, reference: Any) -> Path:
    candidate = Path(str(reference or "")).expanduser()
    if not candidate.is_absolute():
        candidate = project_path / candidate
    resolved = candidate.resolve()
    resolved.relative_to(project_path.resolve())
    return resolved


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _ledger_auth_records(task: dict[str, Any]) -> list[dict[str, Any]]:
    records = task.get("authorizations")
    if isinstance(records, list):
        return [item for item in records if isinstance(item, dict)]
    return []


def _ledger_decisions(task: dict[str, Any]) -> list[dict[str, Any]]:
    records = task.get("decisions")
    if isinstance(records, list):
        return [item for item in records if isinstance(item, dict)]
    return []


def _consume_nonce(
    project_path: Path,
    *,
    nonce: str,
    authorization_id: str,
    operation: str,
) -> None:
    audit = project_path / "audit" / "execution_authorization.jsonl"
    audit.parent.mkdir(parents=True, exist_ok=True)
    if audit.is_file():
        for line in audit.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("nonce") == nonce:
                raise ValueError("EXECUTION_NONCE_ALREADY_CONSUMED")
    event = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": "EXECUTION_AUTHORIZATION_CONSUMED",
        "nonce": nonce,
        "authorization_id": authorization_id,
        "operation": operation,
    }
    with audit.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")


def verify_execution_authorization(
    *,
    authorization_credential: Dict[str, Any],
    target_object_ref: str,
    target_object_version: str,
    target_object_hash: str,
    run_config: Dict[str, Any],
    request_hash: str,
    actor_context: Dict[str, Any],
    execution_mode: str,
    **_: Any,
) -> VerificationResult:
    """Validate a signed IT credential and the current mutable ledger state."""
    reasons: list[str] = []
    credential = authorization_credential or {}
    try:
        import sys

        if str(PLUGIN_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(PLUGIN_SCRIPTS))
        from pfc_plugin.execution_guard import (
            OPERATION_ALIASES,
            credential_operation_reasons,
            decision_ledger_snapshot_reasons,
            workflow_snapshot_reasons,
        )
        from pfc_plugin.workflow_integrity import verify_record

        verify_record(credential)
    except Exception as exc:  # noqa: BLE001 - malformed credentials fail closed
        return VerificationResult(False, ["EXECUTION_CREDENTIAL_UNTRUSTED"],)

    auth = credential.get("authorization")
    decision_snapshot = credential.get("decision")
    binding = credential.get("binding")
    if not isinstance(auth, dict) or not isinstance(decision_snapshot, dict) or not isinstance(binding, dict):
        return VerificationResult(False, ["EXECUTION_CREDENTIAL_MALFORMED"])

    authorization_id = str(credential.get("authorization_id") or auth.get("authorization_id") or "")
    decision_id = str(credential.get("decision_id") or auth.get("decision_id") or "")
    nonce = str(credential.get("nonce") or "")
    ledger_ref = credential.get("decision_ledger") or {}
    ledger_path = Path(str(ledger_ref.get("path") or "")).expanduser()
    if not authorization_id or not decision_id or not nonce or not ledger_path.is_file():
        return VerificationResult(False, ["EXECUTION_CREDENTIAL_MALFORMED"])
    operation = str(actor_context.get("operation") or "")
    snapshot_reasons, _ = workflow_snapshot_reasons(
        credential,
        expected_project_id=str(auth.get("project_id") or ""),
        operation=operation,
    )
    reasons.extend(snapshot_reasons)
    reasons.extend(decision_ledger_snapshot_reasons(credential))

    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return VerificationResult(False, ["EXECUTION_DECISION_LEDGER_INVALID"])
    task = ledger.get("research_task") if isinstance(ledger, dict) else None
    if not isinstance(task, dict):
        return VerificationResult(False, ["EXECUTION_DECISION_LEDGER_INVALID"])

    decisions = {str(item.get("decision_id")): item for item in _ledger_decisions(task)}
    authorizations = {str(item.get("authorization_id")): item for item in _ledger_auth_records(task)}
    decision = decisions.get(decision_id)
    current_auth = authorizations.get(authorization_id)
    if not decision or decision.get("status") != "CONFIRMED":
        reasons.append("EXECUTION_DECISION_NOT_CONFIRMED")
    elif not isinstance(decision.get("user_response"), dict) or decision["user_response"].get("confirmed") is not True:
        reasons.append("EXECUTION_USER_RESPONSE_NOT_CONFIRMED")
    elif decision.get("decision_kind") != "OPERATION_PERMIT":
        reasons.append("EXECUTION_DECISION_KIND_NOT_OPERATION_PERMIT")
    if not current_auth:
        reasons.append("EXECUTION_AUTHORIZATION_NOT_FOUND")
    else:
        if current_auth.get("revoked") is True:
            reasons.append("EXECUTION_AUTHORIZATION_REVOKED")
        if current_auth.get("decision_kind") != "operation_permit":
            reasons.append("EXECUTION_DECISION_KIND_INVALID")
        if str(current_auth.get("nonce") or "") != nonce:
            reasons.append("EXECUTION_NONCE_MISMATCH")
        if str(current_auth.get("context_version") or "") != str(task.get("context_version") or ""):
            reasons.append("EXECUTION_CONTEXT_VERSION_STALE")
        critical = (
            "decision_id", "operation", "target", "scope", "model_version",
            "parameter_version", "matrix_version", "assumption_version",
            "context_version", "project_id", "project_path", "experiment_id",
            "model_ref", "model_hash", "parameter_set_ref", "parameter_set_hash",
            "run_config_hash", "expires_utc",
        )
        for key in critical:
            if str(current_auth.get(key) or "") != str(auth.get(key) or ""):
                reasons.append("EXECUTION_LEDGER_CREDENTIAL_MISMATCH:" + key)

    operation = str(actor_context.get("operation") or "")
    auth_operation = str(auth.get("operation") or "")
    reasons.extend(
        credential_operation_reasons(
            credential,
            operation=operation,
            allowed_aliases=OPERATION_ALIASES,
        )
    )

    if str(task.get("research_task_id") or "") != str(auth.get("research_task_id") or ""):
        reasons.append("EXECUTION_TASK_ID_MISMATCH")
    if str(task.get("context_version") or "") != str(binding.get("context_version") or ""):
        reasons.append("EXECUTION_BINDING_CONTEXT_STALE")
    if str(actor_context.get("experiment_id") or "") != str(binding.get("experiment_id") or ""):
        reasons.append("EXECUTION_EXPERIMENT_MISMATCH")
    if not _same_path(actor_context.get("project_path") or actor_context.get("project_id"), binding.get("project_path")):
        reasons.append("EXECUTION_PROJECT_MISMATCH")

    if str(binding.get("target") or "") != str(auth.get("target") or ""):
        reasons.append("EXECUTION_TARGET_MISMATCH")
    if str(binding.get("scope") or "") != str(auth.get("scope") or ""):
        reasons.append("EXECUTION_SCOPE_MISMATCH")
    for key in (
        "model_version", "parameter_version", "matrix_version",
        "assumption_version", "context_version", "project_id",
        "experiment_id", "model_ref", "model_hash",
        "parameter_set_ref", "parameter_set_hash", "run_config_hash",
        "expires_utc",
    ):
        if str(binding.get(key) or "") != str(auth.get(key) or ""):
            reasons.append("EXECUTION_BINDING_AUTH_MISMATCH:" + key)
    if not _same_path(auth.get("project_path"), binding.get("project_path")):
        reasons.append("EXECUTION_BINDING_AUTH_MISMATCH:project_path")
    if str(target_object_ref or "") != str(binding.get("model_ref") or ""):
        reasons.append("EXECUTION_MODEL_REF_MISMATCH")
    if str(target_object_version or "") != str(binding.get("model_version") or ""):
        reasons.append("EXECUTION_MODEL_VERSION_MISMATCH")
    if not target_object_hash or str(target_object_hash) != str(binding.get("model_hash") or ""):
        reasons.append("EXECUTION_MODEL_HASH_MISMATCH")
    if str(actor_context.get("parameter_set_ref") or "") != str(binding.get("parameter_set_ref") or ""):
        reasons.append("EXECUTION_PARAMETER_REF_MISMATCH")
    if str(actor_context.get("parameter_set_version") or "") != str(
        binding.get("parameter_set_version") or binding.get("parameter_version") or ""
    ):
        reasons.append("EXECUTION_PARAMETER_VERSION_MISMATCH")
    if not binding.get("parameter_set_hash"):
        reasons.append("EXECUTION_PARAMETER_HASH_MISSING")
    if not binding.get("run_config_hash") or _canonical_hash(run_config) != str(binding.get("run_config_hash")):
        reasons.append("EXECUTION_RUN_CONFIG_MISMATCH")
    if str(binding.get("request_hash") or "") != str(request_hash):
        reasons.append("EXECUTION_REQUEST_HASH_MISMATCH")

    project_path = Path(str(binding.get("project_path") or "")).expanduser()
    if not project_path.is_absolute():
        reasons.append("EXECUTION_PROJECT_PATH_INVALID")
    else:
        for label, ref_key, hash_key in (
            ("MODEL", "model_ref", "model_hash"),
            ("PARAMETER_SET", "parameter_set_ref", "parameter_set_hash"),
        ):
            try:
                bound_file = _project_file(project_path, binding.get(ref_key))
            except (OSError, ValueError):
                reasons.append(f"EXECUTION_{label}_PATH_OUTSIDE_PROJECT")
                continue
            if not bound_file.is_file():
                reasons.append(f"EXECUTION_{label}_FILE_NOT_FOUND")
            elif _file_hash(bound_file) != str(binding.get(hash_key) or ""):
                reasons.append(f"EXECUTION_{label}_FILE_HASH_STALE")

    try:
        expires = datetime.fromisoformat(
            str(credential.get("expires_utc") or auth.get("expires_utc") or "").replace("Z", "+00:00")
        )
        if expires <= datetime.now(timezone.utc):
            reasons.append("EXECUTION_CREDENTIAL_EXPIRED")
    except ValueError:
        reasons.append("EXECUTION_CREDENTIAL_EXPIRY_INVALID")

    if reasons:
        return VerificationResult(False, list(dict.fromkeys(reasons)))
    project_path = project_path.resolve()
    try:
        _consume_nonce(
            project_path,
            nonce=nonce,
            authorization_id=authorization_id,
            operation=operation,
        )
    except (OSError, ValueError) as exc:
        return VerificationResult(False, [str(exc) or "EXECUTION_NONCE_CONSUMPTION_FAILED"])
    return VerificationResult(
        authorized=True,
        reason_codes=[],
        decision_id=decision_id,
        identity_trusted=False,
    )


def execution_dispatch(args: Any, executor: Callable[[], Any]) -> Any:
    """Validate boundary + signed IT credential before one formal operation."""
    grant = authorize(args)
    credential_path = getattr(args, "authorization_credential", None)
    if not credential_path:
        raise HeadlessError(
            "FORMAL_EXECUTION_REQUIRES_AUTHORIZATION: "
            "provide --authorization-credential <file> for this command"
        )
    credential = load_credential_file(credential_path)
    run_id = str(getattr(args, "run_id", "") or "")
    binding = credential.get("binding") or {}
    target = str(binding.get("target") or "")
    # Feedback runs share the project model, but have their own operation targets.
    if run_id and "/" in target:
        instance, expected = target.rsplit("/", 1)
        instance_id = getattr(args, "instance_id", None)
        if expected != run_id or (instance_id and instance_id != instance):
            raise HeadlessError("EXECUTION_TARGET_MISMATCH")
    request = build_request_from_cli(args, credential)
    service = configure_cli_authorization(verify_execution_authorization)
    result = service.dispatch(
        request,
        executor,
        context={
            "project_path": grant["project_path"],
            "policy_sha256": grant["policy_sha256"],
        },
    )
    if run_id:
        project_path = Path(str(grant["project_path"]))
        append_audit(
            project_path / "audit" / "execution_authorization.jsonl",
            "EXECUTION_OPERATION_COMPLETED",
            run_id=run_id,
            authorization_id=str(credential.get("authorization_id") or ""),
            credential_nonce=str(credential.get("nonce") or ""),
            operation=str(request.operation),
            completed_utc=utc_now(),
        )
    return result
