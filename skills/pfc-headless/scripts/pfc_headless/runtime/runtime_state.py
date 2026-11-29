"""PR7.1 Runtime lifecycle state machine.

Separate from PR3 task state: this tracks the PFC Console/Bridge/MCP runtime,
not scientific tasks.  Unknown results never auto-return to IDLE.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

STATES = (
    "STOPPED", "BOOTSTRAPPING", "CONSOLE_STARTED", "BRIDGE_READY",
    "MCP_CONNECTED", "IDLE", "TASK_RUNNING", "COMPLETED", "FAILED",
    "INTERRUPTED", "SHUTTING_DOWN", "RECOVERY_REQUIRED",
)

ALLOWED: Dict[str, set[str]] = {
    "STOPPED": {"BOOTSTRAPPING"},
    "BOOTSTRAPPING": {"CONSOLE_STARTED", "RECOVERY_REQUIRED", "STOPPED"},
    "CONSOLE_STARTED": {"BRIDGE_READY", "RECOVERY_REQUIRED", "SHUTTING_DOWN"},
    "BRIDGE_READY": {"MCP_CONNECTED", "RECOVERY_REQUIRED", "SHUTTING_DOWN"},
    "MCP_CONNECTED": {"IDLE", "RECOVERY_REQUIRED", "SHUTTING_DOWN"},
    "IDLE": {"TASK_RUNNING", "SHUTTING_DOWN", "RECOVERY_REQUIRED"},
    "TASK_RUNNING": {"COMPLETED", "FAILED", "INTERRUPTED", "RECOVERY_REQUIRED"},
    "COMPLETED": {"IDLE", "RECOVERY_REQUIRED"},
    "FAILED": {"IDLE", "RECOVERY_REQUIRED"},
    "INTERRUPTED": {"IDLE", "RECOVERY_REQUIRED"},
    "SHUTTING_DOWN": {"STOPPED", "RECOVERY_REQUIRED"},
    # Recovery requires an explicit operator action; no automatic task restart.
    "RECOVERY_REQUIRED": {"RECOVERY_REQUIRED", "IDLE", "SHUTTING_DOWN"},
}


class RuntimeStateError(RuntimeError):
    pass


class RuntimeStateMachine:
    """Small explicit lifecycle guard; no hidden auto transitions."""

    def __init__(self, runtime_session_id: str) -> None:
        self.runtime_session_id = runtime_session_id
        self.current = "STOPPED"
        self.history: List[Dict[str, Any]] = []
        self.unknown_tasks: set[str] = set()

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def transition(self, target: str, *, reason: str = "",
                   recovery_token: Optional[str] = None) -> Dict[str, Any]:
        if target not in STATES:
            raise RuntimeStateError(f"unknown state: {target}")
        if target not in ALLOWED[self.current]:
            raise RuntimeStateError(
                f"illegal transition {self.current} -> {target}: {reason}"
            )
        if self.current == "RECOVERY_REQUIRED" and not recovery_token:
            raise RuntimeStateError(
                "RECOVERY_REQUIRED requires explicit recovery_token; no automatic restart"
            )
        event = {
            "at": self._now(),
            "runtime_session_id": self.runtime_session_id,
            "from": self.current,
            "to": target,
            "reason": reason,
        }
        self.current = target
        self.history.append(event)
        return event

    def mark_unknown_task(self, task_id: str) -> None:
        self.unknown_tasks.add(str(task_id))
        if self.current != "RECOVERY_REQUIRED":
            # Force through the explicit recovery state without a restart.
            self.current = "RECOVERY_REQUIRED"
            self.history.append({
                "at": self._now(),
                "runtime_session_id": self.runtime_session_id,
                "from": "TASK_RUNNING",
                "to": "RECOVERY_REQUIRED",
                "reason": f"unknown task {task_id}",
            })

    def assert_no_auto_restart(self, task_id: str) -> None:
        if str(task_id) in self.unknown_tasks:
            raise RuntimeStateError(
                f"task {task_id} has unknown terminal state; automatic resubmission forbidden"
            )

    def snapshot(self) -> Dict[str, Any]:
        return {
            "runtime_session_id": self.runtime_session_id,
            "state": self.current,
            "history": list(self.history),
            "unknown_tasks": sorted(self.unknown_tasks),
        }
