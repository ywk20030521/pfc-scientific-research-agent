#!/usr/bin/env python3
"""Pure-stdlib probe for bridge-connection residuals (hook-safe, no deps).

The Stop gate must decide whether a modelling session left a PFC bridge
connection behind. It must NOT import pfc-headless (bare interpreter), so this
module reads instance.json files directly from explicitly configured external
project roots and classifies them.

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


def project_roots() -> list[Path]:
    """Return explicitly configured external project roots."""
    return _host.project_roots()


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


INSTANCE_DIRS = ("instances", ".runtime/instances")


def _has_instance_root(path: Path) -> bool:
    return any((path / name).is_dir() for name in INSTANCE_DIRS)


def scan_connections() -> list[dict[str, Any]]:
    """Scan configured project roots for bridge connection states."""
    found: list[dict[str, Any]] = []
    projects: set[Path] = set()
    for root in project_roots():
        if not root.is_dir():
            continue
        if _has_instance_root(root):
            projects.add(root)
            continue
        try:
            for child in root.iterdir():
                if child.is_dir() and _has_instance_root(child):
                    projects.add(child)
        except OSError:
            pass
    for project in sorted(projects):
        seen: set[str] = set()
        for name in INSTANCE_DIRS:
            inst_root = project / name
            try:
                for d in sorted(inst_root.iterdir()):
                    if d.is_dir() and d.name not in seen:
                        seen.add(d.name)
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
