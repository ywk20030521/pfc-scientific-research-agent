"""Bridge-connection residual cleanup.

Ending a modelling session must not leave bridge runtime state behind: a stale
instance dir makes the next `instance start` with the same id fail with
FileExistsError, and stale bridge tasks/nonces can be misread as a live link.

This module clears ONLY connection-runtime state and keeps scientific data:
  removed : .itasca-mcp-bridge/  (bridge.log, tasks.json, logs/)
            readiness_nonce.txt
            instance.json        (connection record; audit keeps the history)
            .pfc-console/bridge_bootstrap.py, runtime.json,
                         console_stdout.log, console_stderr.log,
                         lifecycle_audit.jsonl is KEPT
  kept    : *.sav models, lifecycle_audit.jsonl, run data, project audits

Cleanup is safe to call twice (idempotent): a missing instance dir returns
status=NOOP. It never touches a LIVE process: the instance must be STOPPED or
the caller must pass --force-stop after an explicit verified stop.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .common import append_audit, read_json, utc_now
from .instance import instance_dir, load_instance
from .project import INSTANCES_DIR, LEGACY_INSTANCES_DIR

# Files inside .pfc-console/ that are pure connection runtime (never models).
CONSOLE_RUNTIME_FILES = (
    "bridge_bootstrap.py",
    "console_stdout.log",
    "console_stderr.log",
    "runtime.json",
)
# Files we deliberately keep inside .pfc-console/.
CONSOLE_KEEP = ("lifecycle_audit.jsonl",)

CONNECTION_STATE_NAME = "bridge_connection_state.json"


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def inspect_connection(project: Any, instance_id: str) -> dict[str, Any]:
    """Report the residual state of one instance without changing anything."""
    root = instance_dir(project, instance_id)
    result: dict[str, Any] = {
        "instance_id": instance_id,
        "instance_dir": str(root),
        "exists": root.is_dir(),
        "state": "ABSENT",
        "has_live_process": False,
        "residual_files": [],
        "models_kept": [],
    }
    if not root.is_dir():
        return result

    inst_path = root / "instance.json"
    if inst_path.is_file():
        try:
            rec = read_json(inst_path)
            result["state"] = str(rec.get("state", "UNKNOWN"))
            result["has_live_process"] = result["state"] in {"ATTACHED", "READY", "RUNNING"}
            result["pid"] = rec.get("pid")
            result["bridge_port"] = rec.get("bridge_port")
        except Exception:  # noqa: BLE001 - report, never fabricate
            result["state"] = "UNREADABLE"
    else:
        result["state"] = "MISSING_RECORD"

    for name in ("instance.json", "readiness_nonce.txt", ".itasca-mcp-bridge"):
        if (root / name).exists():
            result["residual_files"].append(name)
    console = root / ".pfc-console"
    if console.is_dir():
        for name in CONSOLE_RUNTIME_FILES:
            if (console / name).exists():
                result["residual_files"].append(".pfc-console/" + name)
        for sav in sorted(console.glob("*.sav")):
            result["models_kept"].append(sav.name)
    return result


def cleanup_connection(
    project: Any,
    instance_id: str,
    *,
    allow_live: bool = False,
) -> dict[str, Any]:
    """Clear connection-runtime residuals for a STOPPED instance.

    Returns a receipt with what was removed and what was preserved. Idempotent.
    """
    root = instance_dir(project, instance_id)
    receipt: dict[str, Any] = {
        "instance_id": instance_id,
        "at": utc_now(),
        "status": "CLEANED",
        "removed": [],
        "kept": {"models": [], "audit": False},
        "blocks": [],
    }
    if not root.is_dir():
        receipt["status"] = "NOOP"
        return receipt

    inst_path = root / "instance.json"
    state = "MISSING_RECORD"
    if inst_path.is_file():
        try:
            state = str(read_json(inst_path).get("state", "UNKNOWN"))
        except Exception:  # noqa: BLE001
            state = "UNREADABLE"
    receipt["prior_state"] = state

    if state in {"ATTACHED", "READY", "RUNNING"} and not allow_live:
        receipt["status"] = "BLOCKED"
        receipt["blocks"].append(
            "instance %s is %s; stop the process first (instance stop)" % (instance_id, state)
        )
        return receipt

    # Keep models + lifecycle audit; snapshot their names before deleting siblings.
    console = root / ".pfc-console"
    if console.is_dir():
        receipt["kept"]["models"] = [p.name for p in sorted(console.glob("*.sav"))]
        receipt["kept"]["audit"] = (console / "lifecycle_audit.jsonl").is_file()
        for name in CONSOLE_RUNTIME_FILES:
            target = console / name
            if target.is_file() and _within(target, root):
                target.unlink()
                receipt["removed"].append(".pfc-console/" + name)

    bridge = root / ".itasca-mcp-bridge"
    if bridge.is_dir() and _within(bridge, root):
        shutil.rmtree(bridge)
        receipt["removed"].append(".itasca-mcp-bridge/")

    nonce = root / "readiness_nonce.txt"
    if nonce.is_file() and _within(nonce, root):
        nonce.unlink()
        receipt["removed"].append("readiness_nonce.txt")

    if inst_path.is_file() and _within(inst_path, root):
        inst_path.unlink()
        receipt["removed"].append("instance.json")

    # Record the cleanup in the project audit (append-only, scientific trail).
    append_audit(
        project.audit_path,
        "CONNECTION_CLEANUP",
        instance_id=instance_id,
        prior_state=state,
        removed=receipt["removed"],
        kept_models=receipt["kept"]["models"],
    )
    return receipt


def cleanup_project_connections(
    project: Any,
    *,
    allow_live: bool = False,
    instance_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Inspect then clean every instance under a project. Used at session end."""
    ids = list(instance_ids or [])
    if not ids:
        for name in (INSTANCES_DIR, LEGACY_INSTANCES_DIR):
            root = Path(project.root) / name
            if root.is_dir():
                ids.extend(p.name for p in sorted(root.iterdir()) if p.is_dir())
        ids = sorted(set(ids))
    receipts = [cleanup_connection(project, iid, allow_live=allow_live) for iid in ids]
    return {
        "at": utc_now(),
        "instances": receipts,
        "cleaned": sum(1 for r in receipts if r["status"] == "CLEANED"),
        "blocked": sum(1 for r in receipts if r["status"] == "BLOCKED"),
        "noop": sum(1 for r in receipts if r["status"] == "NOOP"),
    }
