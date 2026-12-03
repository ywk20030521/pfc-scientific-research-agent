"""HL unified controlled execution service (PR3 decision B).

This module is the ONLY sanctioned boundary for formal PFC execution.
Plugin Adapter, CLI, Python API, MCP/RPC and internal calls must all end up
here.  A ``contextvars.ContextVar`` token is issued by the service *after*
authorization succeeds; the raw transport and process controls refuse to run
without a valid token.  That is a programmatic in-process barrier, not a
naming convention: direct calls to the internal executor are rejected.

The authorization verifier is injected.  The default is fail-closed.  The
Plugin package injects PR2's single trusted ``verify_execution_authorization``
implementation; the CLI uses the same configured service.

Fail-closed rules:
  * no credential            -> reject, raw executor call count stays 0
  * forged / stale credential -> reject
  * no verifier configured    -> reject (never default-local-trust)
  * ``authorized=True`` bool  -> rejected as a malformed credential
"""


from __future__ import annotations

import contextvars
import hashlib
import json
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .common import HeadlessError

# ---------------------------------------------------------------------------
# Operation classification
# ---------------------------------------------------------------------------

READ = "READ"
MODIFY = "MODIFY"
EXECUTE = "EXECUTE"
DESTRUCTIVE = "DESTRUCTIVE"

FORMAL_OPERATION_TYPES = {MODIFY, EXECUTE, DESTRUCTIVE}
ALL_OPERATION_TYPES = {READ, MODIFY, EXECUTE, DESTRUCTIVE}

# operation_id -> operation_type.  Every formal HL entry is registered here.
FORMAL_OPERATIONS: Dict[str, str] = {
    "instance.start": EXECUTE,            # HL-EP-01
    "run.start": MODIFY,                  # prepares a formal run directory
    "run.prepare": MODIFY,                # prepares a formal run directory
    "run.execute": EXECUTE,               # HL-EP-02
    "run.retry": EXECUTE,                 # HL-EP-03
    "run.rebind": MODIFY,                 # HL-EP-04
    "run.recover": EXECUTE,               # HL-EP-05
    "run.interrupt": MODIFY,              # HL-EP-06
    "run.brake": DESTRUCTIVE,             # HL-EP-07
    "run.finalize": MODIFY,               # HL-EP-08
    "instance.stop": DESTRUCTIVE,         # HL-EP-09
    "feedback.prepare_run": MODIFY,       # HL-EP-10
    "bridge.execute_code": EXECUTE,       # HL-EP-11
    "bridge.submit_task": EXECUTE,        # HL-EP-12
    "bridge.interrupt_task": MODIFY,      # HL-EP-13
    "process.start": EXECUTE,
    "process.stop": DESTRUCTIVE,
}

READ_OPERATIONS = {
    "run.status", "run.list", "run.diagnose", "run.probe", "run.monitor",
    "instance.health", "instance.list", "environment.discover",
    "environment.check", "project.show", "data.verify", "bridge.health",
    "bridge.list_tasks", "bridge.check_task",
    # PR7.1 Phase 4: controlled, read-only runtime probe registered as READ.
    # It dispatches a FIXED read-only code snippet through the broker; it never
    # accepts arbitrary Agent code and never creates/modifies a model.
    "runtime.probe",
}

# Bridge endpoints that actually touch PFC execution state.
FORMAL_BRIDGE_ENDPOINTS = {"execute_code", "execute_task", "interrupt_task"}


# ---------------------------------------------------------------------------
# Runtime token barrier
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _ExecutionToken:
    """Unforgeable-by-normal-calls token issued only by the service."""

    token_id: str
    operation: str
    issued_at: str
    _seal: str = field(default_factory=lambda: uuid.uuid4().hex)


_TOKEN_SECRET = uuid.uuid4().hex  # module-private; not exported
_TOKEN: contextvars.ContextVar[Optional[_ExecutionToken]] = contextvars.ContextVar(
    "pfc_hl_execution_token", default=None
)


class ExecutionAuthorizationDenied(HeadlessError):
    """Formal execution was denied. Carries machine-readable reason codes."""

    def __init__(self, reason_codes: List[str], detail: str = "") -> None:
        self.reason_codes = list(dict.fromkeys(reason_codes))
        message = "HL execution authorization denied: " + ", ".join(self.reason_codes)
        if detail:
            message += " | " + detail
        super().__init__(message)

    def to_dict(self) -> Dict[str, Any]:
        return {"status": "DENIED", "reason_codes": self.reason_codes}


def require_any_token() -> _ExecutionToken:
    """Raise unless a valid service-issued token is present in context.

    Used by raw PFC primitives (bridge transport, process control).  The
    service issues the token only after authorization succeeds, so a direct
    call to an internal executor without going through dispatch is rejected.
    """
    token = _TOKEN.get()
    if token is None:
        raise ExecutionAuthorizationDenied(
            ["EXECUTION_TOKEN_MISSING"],
            "raw PFC primitive reached without the unified controlled service",
        )
    if not token._seal or len(token._seal) != 32:
        raise ExecutionAuthorizationDenied(["EXECUTION_TOKEN_INVALID"])
    return token


def require_token(operation: str) -> _ExecutionToken:
    """Raise unless a valid token for this operation is present in context."""
    token = _TOKEN.get()
    if token is None:
        raise ExecutionAuthorizationDenied(
            ["EXECUTION_TOKEN_MISSING"],
            f"operation={operation} reached the raw executor without service authorization",
        )
    if token.operation != operation:
        raise ExecutionAuthorizationDenied(
            ["EXECUTION_TOKEN_OPERATION_MISMATCH"],
            f"token issued for {token.operation}, not {operation}",
        )
    if not token._seal or len(token._seal) != 32:
        raise ExecutionAuthorizationDenied(["EXECUTION_TOKEN_INVALID"])
    return token


@contextmanager
def policy_execution_scope(operation: str):
    """Issue a runtime-only token after the project boundary has been checked.

    The token prevents direct calls to the raw process/bridge primitives. It is
    not a user approval, scientific decision or reusable credential.
    """
    token = _ExecutionToken(
        token_id=f"policy-{uuid.uuid4().hex[:12]}",
        operation=operation,
        issued_at=datetime.now(timezone.utc).isoformat(),
    )
    reset = _TOKEN.set(token)
    try:
        yield token
    finally:
        _TOKEN.reset(reset)


# ---------------------------------------------------------------------------
# Verification result (single shape, produced by the injected PR2 verifier)
# ---------------------------------------------------------------------------

@dataclass
class VerificationResult:
    authorized: bool
    reason_codes: List[str] = field(default_factory=list)
    decision_id: Optional[str] = None
    identity_trusted: bool = False

    @classmethod
    def from_any(cls, value: Any) -> "VerificationResult":
        """Accept PR2 ExecutionAuthorizationResult or a compatible mapping."""
        if isinstance(value, cls):
            return value
        if isinstance(value, bool):
            # A bare boolean is never a trusted credential result.
            return cls(False, ["EXECUTION_AUTH_BOOLEAN_NOT_TRUSTED"])
        if value is None:
            return cls(False, ["EXECUTION_AUTH_VERIFIER_UNAVAILABLE"])
        if hasattr(value, "to_dict"):
            value = value.to_dict()
        if not isinstance(value, dict):
            return cls(False, ["EXECUTION_AUTH_RESULT_MALFORMED"])
        return cls(
            authorized=bool(value.get("authorized", False)),
            reason_codes=list(value.get("reason_codes", []) or []),
            decision_id=value.get("decision_id"),
            identity_trusted=bool(value.get("identity_trusted", False)),
        )


def _fail_closed_verifier(**_: Any) -> VerificationResult:
    return VerificationResult(False, ["EXECUTION_AUTH_VERIFIER_NOT_CONFIGURED"])


# ---------------------------------------------------------------------------
# Execution request
# ---------------------------------------------------------------------------

def request_hash(request: Dict[str, Any]) -> str:
    keys = [
        "operation", "project_id", "experiment_id", "model_ref", "model_version",
        "model_hash", "parameter_set_ref", "parameter_set_version", "run_config",
        "target_object_ref", "target_object_version", "target_object_hash",
    ]
    payload = {k: request.get(k) for k in keys}
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass
class ExecutionRequest:
    operation: str
    credential: Optional[Dict[str, Any]] = None
    project_id: Optional[str] = None
    experiment_id: Optional[str] = None
    model_ref: Optional[str] = None
    model_version: Optional[str] = None
    model_hash: Optional[str] = None
    parameter_set_ref: Optional[str] = None
    parameter_set_version: Optional[str] = None
    run_config: Dict[str, Any] = field(default_factory=dict)
    operation_id: Optional[str] = None
    execution_mode: str = "LIVE"
    actor: str = "agent"
    actor_type: str = "AGENT"
    workflow_state: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def operation_type(self) -> str:
        return operation_type_for(self.operation)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation": self.operation,
            "operation_type": self.operation_type,
            "project_id": self.project_id,
            "experiment_id": self.experiment_id,
            "model_ref": self.model_ref,
            "model_version": self.model_version,
            "parameter_set_ref": self.parameter_set_ref,
            "operation_id": self.operation_id,
            "execution_mode": self.execution_mode,
            "request_hash": request_hash(self.to_plain()),
        }

    def to_plain(self) -> Dict[str, Any]:
        return {
            "operation": self.operation,
            "project_id": self.project_id,
            "experiment_id": self.experiment_id,
            "model_ref": self.model_ref,
            "model_version": self.model_version,
            "model_hash": self.model_hash,
            "parameter_set_ref": self.parameter_set_ref,
            "parameter_set_version": self.parameter_set_version,
            "run_config": self.run_config,
            "target_object_ref": self.model_ref,
            "target_object_version": self.model_version,
            "target_object_hash": self.model_hash,
        }


# ---------------------------------------------------------------------------
# Controlled execution service
# ---------------------------------------------------------------------------

class ControlledExecutionService:
    """The single controlled execution service for all formal HL operations."""

    def __init__(
        self,
        verifier: Optional[Callable[..., Any]] = None,
        *,
        audit_sink: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.verifier = verifier or _fail_closed_verifier
        self.audit_sink = audit_sink
        self.execution_calls: List[Dict[str, Any]] = []
        self._consumed_nonces: Dict[str, str] = {}
        self._idempotency: Dict[str, Dict[str, Any]] = {}
        self._hard_stopped = False

    # -- raw executor: the only place that calls PFC transport -------------
    def _call_raw(self, operation: str, payload: Dict[str, Any], executor: Callable[[], Any]) -> Any:
        require_token(operation)  # programmatic barrier: no token -> no PFC call
        record = {
            "operation": operation,
            "payload": payload,
            "at": datetime.now(timezone.utc).isoformat(),
        }
        self.execution_calls.append(record)
        try:
            result = executor()
        except BaseException as exc:  # noqa: BLE001 - severe anomaly -> hard stop
            self._hard_stopped = True
            self._emit_audit("HL_SEVERE_ANOMALY_HARD_STOP", operation, {
                "error_type": type(exc).__name__, "error": str(exc)[:500],
                "hard_stopped": True,
            })
            raise
        self._emit_audit("HL_FORMAL_EXECUTION", operation, {"result_status": _status(result)})
        return result

    def _emit_audit(self, event_type: str, operation: str, detail: Dict[str, Any]) -> None:
        event = {
            "event_type": event_type,
            "operation": operation,
            "detail": detail,
            "at": datetime.now(timezone.utc).isoformat(),
        }
        if self.audit_sink:
            self.audit_sink(event)

    # -- main dispatch -----------------------------------------------------
    def dispatch(
        self,
        request: ExecutionRequest,
        executor: Callable[[], Any],
        *,
        context: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Authorize, then execute.  Never calls executor on any rejection."""
        ctx = dict(context or {})
        if request.operation not in FORMAL_OPERATIONS and request.operation not in READ_OPERATIONS:
            raise ExecutionAuthorizationDenied(
                ["EXECUTION_OPERATION_NOT_REGISTERED"],
                f"operation={request.operation} is not a registered HL entry",
            )
        op_type = request.operation_type
        rhash = request_hash(request.to_plain())
        operation_id = request.operation_id or f"op-{uuid.uuid4().hex[:12]}"

        # Idempotency: same operation_id + same hash returns the stored result.
        prior = self._idempotency.get(operation_id)
        if prior is not None:
            if prior["request_hash"] != rhash:
                raise ExecutionAuthorizationDenied(
                    ["EXECUTION_IDEMPOTENCY_CONFLICT"],
                    f"operation_id={operation_id} reused with a different request_hash",
                )
            if prior.get("result_known"):
                self._emit_audit("HL_IDEMPOTENT_REPLAY", request.operation, {"operation_id": operation_id})
                return prior["result"]
            raise ExecutionAuthorizationDenied(
                ["EXECUTION_RESULT_UNKNOWN_RECOVERY_REQUIRED"],
                f"operation_id={operation_id} has no known result; do not restart PFC",
            )

        if op_type == READ:
            token = _ExecutionToken(
                token_id=f"tok-{uuid.uuid4().hex[:12]}",
                operation=request.operation,
                issued_at=datetime.now(timezone.utc).isoformat(),
            )
            reset = _TOKEN.set(token)
            try:
                result = self._call_raw(request.operation, request.to_dict(), executor)
            finally:
                _TOKEN.reset(reset)
            self._idempotency[operation_id] = {
                "request_hash": rhash, "result": result, "result_known": True,
            }
            return result

        # Formal operation: verify BEFORE any raw call.
        self._verify_or_raise(request, ctx, rhash)
        credential = request.credential or {}
        nonce = credential.get("nonce")
        if not nonce:
            raise ExecutionAuthorizationDenied(["EXECUTION_NONCE_MISSING"])
        if nonce in self._consumed_nonces and self._consumed_nonces[nonce] != operation_id:
            raise ExecutionAuthorizationDenied(
                ["EXECUTION_NONCE_REPLAY"], "nonce already consumed by another operation_id"
            )
        if operation_id in [v for v in self._consumed_nonces.values()]:
            # same operation_id legal retry reuses the stored nonce; handled above
            pass

        token = _ExecutionToken(
            token_id=f"tok-{uuid.uuid4().hex[:12]}",
            operation=request.operation,
            issued_at=datetime.now(timezone.utc).isoformat(),
        )
        reset = _TOKEN.set(token)
        self._consumed_nonces[nonce] = operation_id
        try:
            result = self._call_raw(request.operation, request.to_dict(), executor)
        finally:
            _TOKEN.reset(reset)
        self._idempotency[operation_id] = {
            "request_hash": rhash, "result": result, "result_known": True,
        }
        return result

    def _verify_or_raise(
        self,
        request: ExecutionRequest,
        context: Dict[str, Any],
        request_digest: str,
    ) -> None:
        cred = request.credential
        if not isinstance(cred, dict):
            raise ExecutionAuthorizationDenied(["EXECUTION_CREDENTIAL_MISSING"])
        if cred.get("authorized") is True and "decision_id" not in cred:
            raise ExecutionAuthorizationDenied(
                ["EXECUTION_BOOLEAN_AUTHORIZED_NOT_TRUSTED"]
            )
        if not cred.get("decision_id") or not cred.get("nonce"):
            raise ExecutionAuthorizationDenied(["EXECUTION_CREDENTIAL_MALFORMED"])
        plain = request.to_plain()
        try:
            verification = self.verifier(
                authorization_credential=cred,
                target_object_ref=request.model_ref or request.project_id or "",
                target_object_version=request.model_version or "",
                target_object_hash=request.model_hash or "",
                run_config=request.run_config,
                request_hash=request_digest,
                actor_context={
                    "actor": request.actor,
                    "actor_type": request.actor_type,
                    "project_id": request.project_id,
                    "experiment_id": request.experiment_id,
                    "operation": request.operation,
                    "operation_type": request.operation_type,
                    "workflow_state": request.workflow_state,
                    "parameter_set_ref": request.parameter_set_ref,
                    "parameter_set_version": request.parameter_set_version,
                    **context,
                },
                execution_mode=request.execution_mode,
            )
        except ExecutionAuthorizationDenied:
            raise
        except Exception as exc:  # noqa: BLE001 - verifier failure is fail-closed
            raise ExecutionAuthorizationDenied(
                ["EXECUTION_AUTH_VERIFIER_ERROR"], f"{type(exc).__name__}: {str(exc)[:300]}"
            ) from exc
        result = VerificationResult.from_any(verification)
        if not result.authorized:
            raise ExecutionAuthorizationDenied(
                result.reason_codes or ["EXECUTION_AUTH_DENIED"]
            )
        # Boundary model: authorization is decided by the injected verifier
        # against the confirmed project boundary. There is no assurance tier
        # and no identity gate at this layer.


# ---------------------------------------------------------------------------
# Module-level active service (configure from Plugin Adapter / test launcher)
# ---------------------------------------------------------------------------

_ACTIVE_SERVICE: ControlledExecutionService = ControlledExecutionService()


def configure_service(service: ControlledExecutionService) -> None:
    global _ACTIVE_SERVICE
    _ACTIVE_SERVICE = service


def get_service() -> ControlledExecutionService:
    return _ACTIVE_SERVICE


def reset_service() -> None:
    configure_service(ControlledExecutionService())


def dispatch(
    request: ExecutionRequest,
    executor: Callable[[], Any],
    *,
    context: Optional[Dict[str, Any]] = None,
) -> Any:
    return get_service().dispatch(request, executor, context=context)


def normalize_operation(operation: str) -> str:
    """CLI subcommands like ``prepare-run`` map to ``prepare_run`` ids."""
    return operation.replace("-", "_")


def operation_type_for(operation: str) -> str:
    op = normalize_operation(operation)
    if op in FORMAL_OPERATIONS:
        return FORMAL_OPERATIONS[op]
    if op in READ_OPERATIONS:
        return READ
    return EXECUTE


def is_formal(operation: str) -> bool:
    op = normalize_operation(operation)
    return op in FORMAL_OPERATIONS and operation_type_for(op) in FORMAL_OPERATION_TYPES


def _status(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("status") or value.get("task_status") or "UNKNOWN")
    return "UNKNOWN"
