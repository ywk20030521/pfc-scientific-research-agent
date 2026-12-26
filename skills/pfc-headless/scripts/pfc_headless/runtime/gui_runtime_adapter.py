"""PR-GUI-1: attach-only GUI Runtime Adapter.

Design boundary (verified against yusong652/itasca-mcp and itasca-mcp-bridge):
  * The GUI process is owned and managed by the user. HL only attaches; it never
    launches, drives, or closes a GUI.
  * Bridge runs inside the host product's embedded Python and drives the PFC
    main thread itself (Qt timer in a GUI host). HL does NOT implement a Qt
    timer, a blocking poll, or any second task pump.
  * Bridge health (`GET /health`) reports only status/version/runtime_mode.
    It does NOT report host PID, product version or process identity. Identity
    is therefore obtained from the HL read-only probe executed through the
    controlled broker, which runs in the engine main thread and echoes
    os.getpid()/sys.executable/itasca dimension.
  * GUI bootstrap is a set of instructions the user runs in the GUI IPython
    console; no desktop automation, no mouse/keyboard control.

This module reuses existing HL primitives and adds no upstream capability.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from .runtime_state import RuntimeStateMachine

DEFAULT_PORT = 9002  # GUI suggestion; configurable, not a fixed requirement.


def gui_bootstrap_instructions(*, host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> Dict[str, Any]:
    """Return the exact snippet the USER must paste into the PFC GUI console.

    `start()` auto-detects the host: in a GUI it selects the Qt timer pump.
    `auto_upgrade=True` follows the upstream default (best-effort upgrade; set
    ITASCA_MCP_BRIDGE_AUTO_UPGRADE=0 to opt out). HL never executes this snippet.
    """
    snippet = (
        "import itasca_mcp_bridge\n"
        "itasca_mcp_bridge.start(\n"
        "    host=%r,\n"
        "    port=%d,\n"
        "    auto_upgrade=True,\n"
        ")\n"
    ) % (str(host), int(port))
    return {
        "host": str(host),
        "port": int(port),
        "mode_argument": None,
        "mode_note": "start() auto-detects GUI and installs the Qt timer pump; "
                     "mode='gui' is also valid but not required.",
        "snippet": snippet,
        "executed_by": "user",
        "hl_executes": False,
    }


def probe_bridge_health(host: str, port: int, *, timeout_s: float = 3.0) -> Dict[str, Any]:
    """Diagnostic-only GET /health; never used as proof of host identity.

    Returns a normalized record. On failure returns status=UNREACHABLE with an
    error string; it never raises, so callers can degrade gracefully.
    """
    url = f"http://{host}:{int(port)}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {"status": "UNREACHABLE", "url": url, "error": str(exc)}
    return {
        "status": "REACHABLE",
        "url": url,
        "health": {
            "status": payload.get("status"),
            "version": payload.get("version"),
            "runtime_mode": payload.get("runtime_mode"),
        },
        "scope": "diagnostic only; not host identity",
    }


def identity_from_probe(probe: Dict[str, Any]) -> Dict[str, Any]:
    """Extract host identity from the HL read-only probe result.

    `probe` is the structured payload produced by HLMCPBroker.probe_runtime via
    READ_ONLY_PROBE_TEMPLATE: {marker, pid, executable, cwd, dimension, cycle,
    balls, version_sources, python}. Any field not present is reported as
    NOT_CAPTURED rather than inferred.
    """
    version_sources = probe.get("version_sources") or {}

    def _usable(value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and not text.startswith("ERR:")

    version = next(
        (
            version_sources.get(key)
            for key in (
                "itasca.version",
                "itasca.get_version",
                "itasca.model_version",
                "itasca.__version__",
                "itasca.version.version",
                "model_version_command",
            )
            if _usable(version_sources.get(key))
        ),
        "NOT_CAPTURED",
    )
    return {
        "pid": probe.get("pid") if probe.get("pid") is not None else "NOT_CAPTURED",
        "executable": probe.get("executable") or "NOT_CAPTURED",
        "cwd": probe.get("cwd") or "NOT_CAPTURED",
        "dimension": probe.get("dimension") if probe.get("dimension") is not None else "NOT_CAPTURED",
        "product_version": str(version)[:500] if version != "NOT_CAPTURED" else "NOT_CAPTURED",
        "python": probe.get("python") or "NOT_CAPTURED",
        "source": "HL_read_only_probe_via_broker",
    }


class GuiRuntimeAdapter:
    """Attach-only adapter for a user-managed PFC GUI with a running Bridge.

    Lifecycle states mirror the Console adapter but stop before any action that
    would modify or close the user's GUI.
    """

    def __init__(self, runtime_session_id: str, *, host: str = "127.0.0.1",
                 port: int = DEFAULT_PORT) -> None:
        self.runtime_session_id = str(runtime_session_id)
        self.host = str(host)
        self.port = int(port)
        self.state = RuntimeStateMachine(self.runtime_session_id)
        self.identity: Optional[Dict[str, Any]] = None
        self.health: Optional[Dict[str, Any]] = None

    def describe(self) -> Dict[str, Any]:
        return {
            "runtime_session_id": self.runtime_session_id,
            "mode": "gui",
            "ownership": "user_managed",
            "bridge_endpoint": f"http://{self.host}:{self.port}",
            "state": self.state.snapshot(),
            "identity": self.identity,
            "health": self.health,
        }

    def attach(self, broker_probe_result: Dict[str, Any]) -> Dict[str, Any]:
        """Bind only after a real broker probe supplies engine identity.

        Port/health success alone is never sufficient. The probe must be an
        actual result from HLMCPBroker.probe_runtime (RUNTIME_BOOTSTRAP scope).
        """
        probe = broker_probe_result or {}
        identity = identity_from_probe(probe)
        if identity["pid"] == "NOT_CAPTURED" or identity["executable"] == "NOT_CAPTURED":
            raise ValueError("GUI_PROBE_IDENTITY_INCOMPLETE")
        health = probe_bridge_health(self.host, self.port)
        if health["status"] != "REACHABLE":
            raise ValueError("GUI_BRIDGE_UNREACHABLE:" + str(health.get("error", "")))
        mode = str((health.get("health") or {}).get("runtime_mode") or "").lower()
        if mode and mode not in ("gui", "auto"):
            raise ValueError("GUI_RUNTIME_MODE_MISMATCH:" + mode)
        self.identity = identity
        self.health = health
        # The host process is already running (owned by the user); the shared
        # state machine names that step CONSOLE_STARTED. Reuse it verbatim so
        # the GUI adapter does not fork a second lifecycle model.
        self.state.transition("BOOTSTRAPPING", reason="attach user-managed GUI via probe")
        for target in ("CONSOLE_STARTED", "BRIDGE_READY", "MCP_CONNECTED", "IDLE"):
            self.state.transition(target, reason="probe identity + bridge health")
        return self.describe()

    def shutdown(self) -> Dict[str, Any]:
        """Never close a user-managed GUI; only detach HL-side references."""
        self.identity = None
        self.health = None
        return {
            "gui_closed": False,
            "action": "detached_hl_references_only",
            "note": "The user owns the GUI process; HL cannot close it.",
        }
