"""PR3: CLI authorization bridge for the unified controlled execution service.

The CLI preserves its command structure, but every EXECUTE / MODIFY /
DESTRUCTIVE command must pass through ControlledExecutionService.dispatch with
a real authorization credential.  This module supplies:

  * ``load_credential_file(path)`` - load {decision_id, nonce, binding} JSON
  * ``configure_cli_authorization(verifier)`` - install the single trusted
    verifier (injected by the Plugin Core / PR2 verifier in production)
  * ``cli_dispatch(request, executor)`` - the one call the CLI dispatch uses

No bypass mechanism exists: no default local trust, no dev-mode skip, no
``--force``, no environment variable to disable checks, CLI identity is never
treated as user approval, and ``authorized=true`` booleans are rejected.
"""


from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .common import HeadlessError
from .controlled_execution import (
    ControlledExecutionService,
    ExecutionRequest,
    VerificationResult,
    configure_service,
    get_service,
    is_formal,
    normalize_operation,
)


def _fail_closed(**_: Any) -> VerificationResult:
    return VerificationResult(
        False,
        ["EXECUTION_AUTH_VERIFIER_NOT_CONFIGURED"],
    )


_VERIFIER: Callable[..., Any] = _fail_closed


def configure_cli_authorization(verifier: Callable[..., Any]) -> ControlledExecutionService:
    """Install the single trusted PR2-compatible verifier for CLI + adapter."""
    global _VERIFIER
    _VERIFIER = verifier
    service = ControlledExecutionService(verifier=verifier)
    configure_service(service)
    return service


def get_cli_service() -> ControlledExecutionService:
    return get_service()


def load_credential_file(path: str | Path) -> Dict[str, Any]:
    credential_path = Path(path)
    if not credential_path.is_file():
        raise HeadlessError(
            f"Authorization credential file not found: {credential_path}"
        )
    try:
        data = json.loads(credential_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise HeadlessError(f"Invalid authorization credential file: {exc}") from exc
    if not isinstance(data, dict):
        raise HeadlessError("Authorization credential file must contain a JSON object")
    return data


def build_request_from_cli(args: Any, credential: Dict[str, Any]) -> ExecutionRequest:
    """Build an ExecutionRequest from parsed CLI args and a credential file."""
    domain = getattr(args, "domain", "")
    command = getattr(args, "command", "")
    operation = normalize_operation(f"{domain}.{command}")
    binding = credential.get("binding") or {}
    project_value = getattr(args, "project", None) or getattr(args, "root", None)
    project_id = (
        str(Path(str(project_value)).expanduser().resolve())
        if project_value
        else binding.get("project_id")
    )
    return ExecutionRequest(
        operation=operation,
        credential=dict(credential),
        project_id=project_id,
        experiment_id=binding.get("experiment_id"),
        model_ref=binding.get("model_ref"),
        model_version=binding.get("model_version"),
        model_hash=binding.get("model_hash"),
        parameter_set_ref=binding.get("parameter_set_ref"),
        parameter_set_version=binding.get("parameter_set_version"),
        run_config=binding.get("run_config") or {},
        operation_id=binding.get("operation_id"),
        execution_mode=binding.get("execution_mode", "LIVE"),
        actor="cli",
        actor_type="CLI",
    )


def cli_dispatch(
    args: Any,
    executor: Callable[[], Any],
    *,
    credential_file: Optional[str] = None,
) -> Any:
    """Route a CLI command through the unified controlled service.

    Read-only commands are passed straight through (no RUN_AUTHORIZATION).
    Formal commands require a credential file and are dispatched with the
    single trusted verifier.
    """
    operation = normalize_operation(
        f"{getattr(args, 'domain', '')}.{getattr(args, 'command', '')}"
    )
    if not is_formal(operation):
        return executor()
    if not credential_file:
        raise HeadlessError(
            "FORMAL_EXECUTION_REQUIRES_AUTHORIZATION: "
            "provide --authorization-credential <file> for this command"
        )
    credential = load_credential_file(credential_file)
    request = build_request_from_cli(args, credential)
    return get_service().dispatch(
        request,
        executor,
        context={"project_path": request.project_id},
    )
