#!/usr/bin/env python3
"""Pure-stdlib probe for bridge-connection residuals (hook-safe, no deps).

The Stop gate must decide whether a modelling session left a PFC bridge
connection behind. It must NOT import pfc-headless (bare interpreter), so this
module reads instance.json files directly from every project under the plugin
root and classifies them.

Classification per instance:
  LIVE      : state in {ATTACHED, READY, RUNNING}            -> must ask
  RESIDUAL  : state STOPPED but runtime files still present  -> must ask
  CLEAN     : no instance.json (connection state removed)     -> no ask
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import _host

# Connection-runtime artifacts that mean "not yet cleaned" for a stopped instance.
RESIDUAL_NAMES = (
    ".itasca-mcp-bridge",
    "readiness_nonce.txt",
    "instance.json",
    ".pfc-console/bridge_bootstrap.py",
    ".pfc-console/runtime.json",
    ".pfc-console/console_stdout.log",
    ".pfc-console/console_stderr.log",
)


def projects_root() -> Path:
    return _host.plugin_root() / "projects"


def _classify(instance_dir: Path) -> dict[str, Any]:
    inst_path = instance_dir / "instance.json"
    if not inst_path.is_file():
        return {"instance_id": instance_dir.name, "status": "CLEAN",
                "state": "ABSENT", "dir": str(instance_dir)}
    state = "UNKNOWN"
    pid = None
    try:
        rec = json.loads(inst_path.read_text(encoding="utf-8"))
        state = str(rec.get("state", "UNKNOWN"))
        pid = rec.get("pid")
    except (OSError, json.JSONDecodeError):
        state = "UNREADABLE"
    residual = [n for n in RESIDUAL_NAMES if (instance_dir / n).exists()]
    if state in {"ATTACHED", "READY", "RUNNING"}:
        status = "LIVE"
    elif residual:
        status = "RESIDUAL"
    else:
        status = "CLEAN"
    return {"instance_id": instance_dir.name, "status": status,
            "state": state, "pid": pid, "residual": residual, "dir": str(instance_dir)}


def scan_connections() -> list[dict[str, Any]]:
    """Scan all projects under the plugin root for bridge connection states."""
    root = projects_root()
    found: list[dict[str, Any]] = []
    if not root.is_dir():
        return found
    try:
        for project in sorted(root.iterdir()):
            inst_root = project / "instances"
            if not inst_root.is_dir():
                continue
            for d in sorted(inst_root.iterdir()):
                if d.is_dir():
                    found.append(_classify(d))
    except OSError:
        pass
    return found


def pending_connections() -> list[dict[str, Any]]:
    """Connections that still need the end-of-session question."""
    return [c for c in scan_connections() if c["status"] in {"LIVE", "RESIDUAL"}]


def tcp_listening(host: str = "127.0.0.1", port: int = 9001,
                  timeout: float = 0.8) -> bool:
    """Pure-stdlib check whether a TCP endpoint is actually listening.

    Used by the GUI launch-path gate so a hand-typed "connected" answer can
    never open the execution gate while the bridge is down.
    """
    import socket
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def connection_fingerprint(connections: list[dict[str, Any]]) -> str:
    """Stable fingerprint of the current pending-connection set.

    Binding the marker to this value means a new/changed connection
    automatically invalidates a previous "keep" answer.
    """
    import hashlib
    payload = json.dumps(
        [{"id": c["instance_id"], "state": c["state"], "status": c["status"]}
         for c in sorted(connections, key=lambda x: x["instance_id"])],
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
