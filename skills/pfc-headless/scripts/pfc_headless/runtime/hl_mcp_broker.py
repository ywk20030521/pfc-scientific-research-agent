"""PR7.1 HL controlled MCP Broker.

Every formal upstream call is dispatched through PR3 controlled_execution.
The Agent never receives raw upstream execution tools; it can only reach the
broker's controlled methods through the HL capability adapter.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from ..controlled_execution import ExecutionAuthorizationDenied, ExecutionRequest
from .itasca_mcp_execution import ItascaMCPClient

RUNTIME_BOOTSTRAP = "RUNTIME_BOOTSTRAP"
SIMULATION_EXECUTE = "SIMULATION_EXECUTE"

# PR7.1 Phase 4: a FIXED, read-only probe. The Agent never supplies code; the
# only knob is a caller-supplied marker echoed back for correlation. It queries
# engine identity/state only and performs no model create/modify/save.
READ_ONLY_PROBE_TEMPLATE = """import json, os, sys
def _ver_source():
    import itasca as _it
    out = {}
    try:
        out["itasca.__version__"] = str(getattr(_it, "__version__", "NA"))
    except Exception as _e:
        out["itasca.__version__"] = "ERR:" + str(_e)
    for _n in ("version", "get_version", "model_version"):
        if hasattr(_it, _n):
            try:
                out["itasca." + _n] = str(getattr(_it, _n)())
            except Exception as _e:
                out["itasca." + _n] = "ERR:" + str(_e)
    try:
        _ver_mod = __import__("itasca.version", fromlist=["version"])
        out["itasca.version.version"] = str(getattr(_ver_mod, "version", "NA"))
    except Exception as _e:
        out["itasca.version.module"] = "ERR:" + str(_e)
    # Read-only diagnostic: 'model version' prints the product build to the
    # console; it does not create or modify any model state.
    try:
        import io, contextlib
        _buf = io.StringIO()
        with contextlib.redirect_stdout(_buf):
            _it.command("model version")
        out["model_version_command"] = _buf.getvalue().strip()[:500]
    except Exception as _e:
        out["model_version_command"] = "ERR:" + str(_e)
    return out

try:
    import itasca
    _dim = int(itasca.dim())
    _cyc = int(itasca.cycle())
    try:
        _balls = int(itasca.ball.count())
    except Exception:
        _balls = -1
    _ver_sources = _ver_source()
except Exception as _e:
    _dim, _cyc, _balls = -1, -1, -1
    _ver_sources = {"error": "ERR:" + str(_e)}
print("PR71_RUNTIME_PROBE=" + json.dumps({
    "marker": %r,
    "pid": os.getpid(),
    "executable": sys.executable,
    "cwd": os.getcwd(),
    "dimension": _dim,
    "cycle": _cyc,
    "balls": _balls,
    "version_sources": _ver_sources,
    "python": sys.version.split()[0],
}, ensure_ascii=False))
"""


class BrokerDenied(RuntimeError):
    """Broker-level denial; always before any upstream call."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__("HL MCP broker denied: " + reason)


class HLMCPBroker:
    """Controlled gateway between HL and upstream itasca-mcp tools."""

    EXPOSED_TO_AGENT = (
        "probe_runtime", "submit_simulation", "check_task_status", "interrupt_task",
        "list_owned_tasks",
    )

    def __init__(self, service: Any, client: ItascaMCPClient,
                 *, audit_sink: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
        self.service = service
        self.client = client
        self.audit_sink = audit_sink
        self._owned_tasks: Dict[str, Dict[str, Any]] = {}

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def _audit(self, event: str, **detail: Any) -> None:
        if self.audit_sink:
            self.audit_sink({"event": event, "at": self._now(), **detail})

    @staticmethod
    def exposed_tools() -> tuple[str, ...]:
        return HLMCPBroker.EXPOSED_TO_AGENT

    @staticmethod
    def _require_scope(request: ExecutionRequest, scope: str) -> None:
        if str(request.metadata.get("permission") or "") != scope:
            raise BrokerDenied(f"SCOPE_REQUIRED:{scope}")

    def _require_ownership(self, request: ExecutionRequest, task_id: str) -> None:
        record = self._owned_tasks.get(str(task_id))
        if record is None:
            raise BrokerDenied("TASK_NOT_OWNED_BY_THIS_AUTHORIZATION")
        decision_id = (request.credential or {}).get("decision_id")
        if record.get("decision_id") != decision_id:
            raise BrokerDenied("TASK_DECISION_MISMATCH")
        if record.get("actor") != request.actor:
            raise BrokerDenied("TASK_ACTOR_MISMATCH")

    def probe_runtime(self, request: ExecutionRequest, *, marker: str) -> Dict[str, Any]:
        """PR7.1 Phase 4 read-only round trip through PR3 dispatch.

        Scope is RUNTIME_BOOTSTRAP (not SIMULATION_EXECUTE). Code is the fixed
        READ_ONLY_PROBE_TEMPLATE; the Agent can only supply a correlation marker.
        Bridge main-thread task pump is exercised because execute_code is queued
        to the product main thread by the upstream Bridge.
        """
        self._require_scope(request, RUNTIME_BOOTSTRAP)
        probe_request = ExecutionRequest(
            operation="runtime.probe",
            credential=request.credential,
            project_id=request.project_id,
            experiment_id=request.experiment_id,
            model_ref=request.model_ref,
            model_version=request.model_version,
            model_hash=request.model_hash,
            run_config=request.run_config,
            operation_id=request.operation_id or f"probe-{uuid.uuid4().hex[:12]}",
            execution_mode=request.execution_mode,
            actor=request.actor,
            actor_type=request.actor_type,
            metadata={**request.metadata, "permission": RUNTIME_BOOTSTRAP},
        )
        safe_marker = "".join(ch for ch in str(marker) if ch.isalnum() or ch in "-_")[:64]
        code = READ_ONLY_PROBE_TEMPLATE % safe_marker

        def executor() -> Any:
            return self.client._call_tool("itasca_execute_code", {"code": code, "timeout": 30})

        self._audit("HL_RUNTIME_PROBE_DISPATCH", marker=safe_marker,
                    operation="runtime.probe")
        return self.service.dispatch(
            probe_request, executor,
            context={"broker": "HL", "permission": RUNTIME_BOOTSTRAP, "probe": "read-only"},
        )

    def submit_simulation(self, request: ExecutionRequest, *, script_path: Path,
                          description: str) -> Dict[str, Any]:
        """Submit a formal script only after PR3 re-verification."""
        self._require_scope(request, SIMULATION_EXECUTE)
        path = Path(script_path)
        if not path.is_file():
            raise BrokerDenied("SCRIPT_NOT_FOUND")
        script_hash = "sha256:" + __import__("hashlib").sha256(path.read_bytes()).hexdigest()

        def executor() -> Any:
            reply = self.client._call_tool("itasca_execute_task", {
                "entry_script": str(path.resolve()),
                "description": description,
            })
            if not isinstance(reply, dict):
                payload = {}
            else:
                result = reply.get("result") if isinstance(reply.get("result"), dict) else {}
                structured = result.get("structuredContent") or {}
                data = structured.get("data") or reply.get("data")
                payload = data if isinstance(data, dict) else reply
            task_id = str(payload.get("task_id") or uuid.uuid4().hex[:6])
            self._owned_tasks[task_id] = {
                "decision_id": (request.credential or {}).get("decision_id"),
                "actor": request.actor,
                "script_hash": script_hash,
                "runtime_session_id": request.metadata.get("runtime_session_id"),
            }
            self._audit("HL_UPSTREAM_SUBMITTED", task_id=task_id,
                        decision_id=(request.credential or {}).get("decision_id"),
                        script_hash=script_hash,
                        runtime_session_id=request.metadata.get("runtime_session_id"))
            return reply

        self._audit("HL_BROKER_DISPATCH", operation=request.operation,
                    decision_id=(request.credential or {}).get("decision_id"))
        return self.service.dispatch(
            request, executor,
            context={"broker": "HL", "upstream": "itasca-mcp", "permission": SIMULATION_EXECUTE},
        )

    def check_task_status(self, request: ExecutionRequest, *, task_id: str,
                          **kwargs: Any) -> Dict[str, Any]:
        """Status queries are scoped to tasks owned by the same decision/actor."""
        self._require_ownership(request, task_id)
        read_request = ExecutionRequest(
            operation="bridge.check_task",
            credential=request.credential,
            project_id=request.project_id,
            experiment_id=request.experiment_id,
            model_ref=request.model_ref,
            model_version=request.model_version,
            model_hash=request.model_hash,
            run_config=request.run_config,
            operation_id=f"status-{task_id}",
            execution_mode=request.execution_mode,
            actor=request.actor,
            actor_type=request.actor_type,
            metadata={**request.metadata, "permission": SIMULATION_EXECUTE},
        )

        def executor() -> Any:
            args = {"task_id": str(task_id)}
            for key in ("skip_newest", "limit", "filter", "wait_seconds"):
                if key in kwargs:
                    args[key] = kwargs[key]
            return self.client._call_tool("itasca_check_task_status", args)

        return self.service.dispatch(read_request, executor,
                                     context={"broker": "HL", "task_id": task_id})

    def interrupt_task(self, request: ExecutionRequest, *, task_id: str) -> Dict[str, Any]:
        self._require_ownership(request, task_id)
        interrupt_request = ExecutionRequest(
            operation="bridge.interrupt_task",
            credential=request.credential,
            project_id=request.project_id,
            experiment_id=request.experiment_id,
            model_ref=request.model_ref,
            model_version=request.model_version,
            model_hash=request.model_hash,
            run_config=request.run_config,
            operation_id=f"interrupt-{task_id}",
            execution_mode=request.execution_mode,
            actor=request.actor,
            actor_type=request.actor_type,
            metadata={**request.metadata, "permission": SIMULATION_EXECUTE},
        )

        def executor() -> Any:
            reply = self.client._call_tool("itasca_interrupt_task", {"task_id": str(task_id)})
            self._audit("HL_UPSTREAM_INTERRUPT", task_id=task_id)
            return reply

        return self.service.dispatch(interrupt_request, executor,
                                     context={"broker": "HL", "task_id": task_id})

    def list_owned_tasks(self, request: ExecutionRequest) -> Dict[str, Any]:
        decision_id = (request.credential or {}).get("decision_id")
        return {
            "tasks": [
                dict(record) for record in self._owned_tasks.values()
                if record.get("decision_id") == decision_id and record.get("actor") == request.actor
            ]
        }

    def _raw_tool(self, name: str, arguments: Dict[str, Any]) -> Any:
        """Private gateway. Never exposed to Agent; unit tests assert this."""
        raise BrokerDenied("RAW_UPSTREAM_TOOL_ACCESS_FORBIDDEN:" + name)
