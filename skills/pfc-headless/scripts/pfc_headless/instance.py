"""Managed isolated Console instance registry."""
from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path
from typing import Any

from console_runtime import ConsoleProcessMissing, ConsoleRuntime, ConsoleRuntimeError

from .controlled_execution import require_any_token
from .common import (
    HeadlessError,
    append_audit,
    atomic_write_json,
    new_id,
    read_json,
    utc_now,
    validate_id,
)
from .contracts import make_instance, validate_document
from .project import INSTANCES_DIR, LEGACY_INSTANCES_DIR, Project
from .runtime.gui_runtime_adapter import identity_from_probe, probe_bridge_health


def instance_dir(project: Project, instance_id: str) -> Path:
    instance_id = validate_id(instance_id, "instance_id")
    primary = project.root / INSTANCES_DIR / instance_id
    legacy = project.root / LEGACY_INSTANCES_DIR / instance_id
    if not primary.exists() and legacy.exists():
        return legacy
    return primary


def identity_fingerprint(
    identity: dict[str, Any],
    *,
    instance_id: str,
    engine_type: str,
    bridge_port: int,
) -> str:
    payload = {
        "instance_id": instance_id,
        "engine_type": engine_type,
        "bridge_port": int(bridge_port),
        "pid": int(identity["pid"]),
        "executable": str(Path(identity["executable"]).resolve()),
        "command_line": [str(item) for item in identity.get("command_line", [])],
        "create_time": float(identity.get("create_time", 0.0)),
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def start_instance(
    project: Project,
    *,
    dimension: int,
    port: int,
    engine: str | Path | None = None,
    instance_id: str | None = None,
    mcp_connection_id: str | None = None,
) -> dict[str, Any]:
    require_any_token()  # PR3: process launch may only occur via controlled service
    instance_id = validate_id(instance_id or new_id("instance"), "instance_id")
    root = instance_dir(project, instance_id)
    if root.exists():
        raise FileExistsError(f"Instance already exists: {root}")
    root.mkdir(parents=True)
    runtime = ConsoleRuntime(
        root,
        dimension=dimension,
        port=port,
        engine=engine,
        instance_id=instance_id,
    )
    state = runtime.start()
    identity = runtime.process_identity(state)
    nonce = secrets.token_hex(16)
    nonce_path = root / "readiness_nonce.txt"
    nonce_path.write_text(nonce + "\n", encoding="utf-8", newline="\n")
    connection_id = (
        mcp_connection_id or f"mcp_{instance_id}_{port}"
    )
    record = make_instance(
        instance_id=instance_id,
        engine_type=runtime.engine_info["engine_type"],
        executable_path=str(runtime.engine),
        pid=int(state["pid"]),
        bridge_port=port,
        bootstrap_path=str(runtime.bootstrap_path),
        state="ATTACHED",
    )
    record.update(
        {
            "engine_version": state.get("engine_version"),
            "version_source": state["probe"].get("version_source", runtime.engine_info.get("version_source")),
            "installation_version_hint": runtime.engine_info.get("engine_version"),
            "workdir": str(root),
            "command_line": state.get("command_line"),
            "executable_sha256": runtime.engine_info["file"]["sha256"],
            "started_utc": state.get("started_utc") or utc_now(),
            "identity_fingerprint": identity_fingerprint(
                identity,
                instance_id=instance_id,
                engine_type=runtime.engine_info["engine_type"],
                bridge_port=port,
            ),
            "mcp_connection_id": connection_id,
            "readiness_nonce": nonce,
            "readiness_nonce_path": str(nonce_path),
            "mcp_verified_utc": None,
            "mcp_evidence_expires_utc": None,
            "evidence_status": "NOT_VERIFIED",
        }
    )
    validate_document("instance", record)
    atomic_write_json(root / "instance.json", record)
    append_audit(
        project.audit_path,
        "INSTANCE_STARTED",
        instance_id=instance_id,
        pid=state["pid"],
        port=port,
        engine=str(runtime.engine),
    )
    return record


class RegisteredGuiRuntime:
    """Read-only runtime view for a user-managed GUI registered by probe."""

    def __init__(self, record: dict[str, Any]) -> None:
        self.record = record
        self.port = int(record["bridge_port"])

    def state(self) -> dict[str, Any]:
        return {
            "state": self.record.get("state"),
            "pid": self.record.get("pid"),
            "bridge_port": self.port,
            "mode": "gui",
            "ownership": "user_managed",
        }

    def process_identity(self, _state: dict[str, Any] | None = None) -> dict[str, Any]:
        identity = self.record.get("identity") or {}
        if not identity:
            raise HeadlessError("GUI instance has no registered probe identity")
        return dict(identity)

    def preflight(self) -> dict[str, Any]:
        return {
            "health": dict(self.record.get("health") or {}),
            "probe": dict(self.record.get("probe") or {}),
            "mode": "gui",
            "ownership": "user_managed",
        }

    def stop(self, **_: Any) -> dict[str, Any]:
        return {
            "status": "DETACHED",
            "gui_closed": False,
            "action": "detached_hl_references_only",
            "note": "The user owns the GUI process; HL cannot close it.",
        }


def attach_gui_instance(
    project: Project,
    *,
    instance_id: str,
    dimension: int,
    port: int,
    probe_file: str | Path,
    mcp_connection_id: str | None = None,
) -> dict[str, Any]:
    """Register a user-managed GUI only after a real broker probe and health check."""
    instance_id = validate_id(instance_id, "instance_id")
    root = instance_dir(project, instance_id)
    if root.exists():
        raise FileExistsError(f"Instance already exists: {root}")
    probe_path = Path(probe_file).expanduser().resolve()
    probe = read_json(probe_path)
    if not isinstance(probe, dict):
        raise HeadlessError("GUI probe must be a JSON object")
    identity = identity_from_probe(probe)
    if identity["pid"] == "NOT_CAPTURED" or identity["executable"] == "NOT_CAPTURED":
        raise HeadlessError("GUI_PROBE_IDENTITY_INCOMPLETE")
    if identity["dimension"] == "NOT_CAPTURED" or int(identity["dimension"]) != int(dimension):
        raise HeadlessError("GUI_PROBE_DIMENSION_MISMATCH")
    health = probe_bridge_health("127.0.0.1", port)
    if health.get("status") != "REACHABLE":
        raise HeadlessError("GUI_BRIDGE_UNREACHABLE:" + str(health.get("error", "")))
    mode = str((health.get("health") or {}).get("runtime_mode") or "").lower()
    if mode and mode not in {"gui", "auto"}:
        raise HeadlessError("GUI_RUNTIME_MODE_MISMATCH:" + mode)

    root.mkdir(parents=True)
    engine_type = f"PFC{int(dimension)}D_GUI"
    nonce = secrets.token_hex(16)
    nonce_path = root / "readiness_nonce.txt"
    nonce_path.write_text(nonce + "\n", encoding="utf-8", newline="\n")
    connection_id = mcp_connection_id or f"mcp_{instance_id}_{port}"
    record = make_instance(
        instance_id=instance_id,
        engine_type=engine_type,
        executable_path=str(identity["executable"]),
        pid=int(identity["pid"]),
        bridge_port=port,
        bootstrap_path=str(probe_path),
        state="ATTACHED",
    )
    record.update({
        "mode": "gui",
        "ownership": "user_managed",
        "engine_version": identity.get("product_version"),
        "workdir": identity.get("cwd"),
        "identity": identity,
        "health": health,
        "probe": probe,
        "identity_verified": True,
        "health_verified": True,
        "execution_verified": True,
        "identity_fingerprint": identity_fingerprint(
            identity,
            instance_id=instance_id,
            engine_type=engine_type,
            bridge_port=port,
        ),
        "mcp_connection_id": connection_id,
        "readiness_nonce": nonce,
        "readiness_nonce_path": str(nonce_path),
        "evidence_status": "ATTACHED; MCP round trip still required",
        "started_utc": utc_now(),
    })
    validate_document("instance", record)
    atomic_write_json(root / "instance.json", record)
    append_audit(
        project.audit_path,
        "GUI_INSTANCE_ATTACHED",
        instance_id=instance_id,
        pid=int(identity["pid"]),
        port=port,
        probe=str(probe_path),
    )
    return record


def verified_instance_identity(
    project: Project,
    instance_id: str,
    *,
    require_ready: bool = False,
) -> tuple[dict[str, Any], ConsoleRuntime, dict[str, Any], str]:
    record = load_instance(project, instance_id)
    if require_ready and record.get("state") != "READY":
        raise HeadlessError(
            f"Instance {instance_id} is {record.get('state')}, not READY"
        )
    runtime, record = runtime_for(project, instance_id)
    state = runtime.state()
    identity = runtime.process_identity(state)
    fingerprint = identity_fingerprint(
        identity,
        instance_id=instance_id,
        engine_type=record["engine_type"],
        bridge_port=int(record["bridge_port"]),
    )
    expected = record.get("identity_fingerprint")
    if expected and expected != fingerprint:
        raise HeadlessError(
            "INSTANCE_IDENTITY_MISMATCH: current process no longer matches "
            f"registered instance {instance_id}"
        )
    if not expected:
        record = update_instance(
            project,
            instance_id,
            identity_fingerprint=fingerprint,
        )
    return record, runtime, identity, fingerprint


def load_instance(project: Project, instance_id: str) -> dict[str, Any]:
    path = instance_dir(project, instance_id) / "instance.json"
    if not path.is_file():
        raise HeadlessError(f"Instance does not exist: {instance_id}")
    record = read_json(path)
    validate_document("instance", record)
    return record


def runtime_for(
    project: Project,
    instance_id: str,
) -> tuple[ConsoleRuntime | RegisteredGuiRuntime, dict[str, Any]]:
    record = load_instance(project, instance_id)
    if str(record["engine_type"]).endswith("_GUI"):
        return RegisteredGuiRuntime(record), record
    runtime = ConsoleRuntime(
        Path(record["workdir"]),
        dimension=2 if record["engine_type"] == "PFC2D_CONSOLE" else 3,
        port=int(record["bridge_port"]),
        engine=record["executable_path"],
        instance_id=instance_id,
    )
    return runtime, record


def update_instance(
    project: Project,
    instance_id: str,
    **updates: Any,
) -> dict[str, Any]:
    path = instance_dir(project, instance_id) / "instance.json"
    record = read_json(path)
    record.update(updates)
    validate_document("instance", record)
    atomic_write_json(path, record)
    return record


def stop_instance(
    project: Project,
    instance_id: str,
    *,
    save_model: bool = True,
    save_name: str | None = None,
    allow_unsaved: bool = False,
) -> dict[str, Any]:
    require_any_token()  # PR3: process stop may only occur via controlled service
    runtime, record = runtime_for(project, instance_id)
    if str(record["engine_type"]).endswith("_GUI"):
        result = runtime.stop(save_model=False, save_name=None, allow_unsaved=True)
        record.update({
            "state": "STOPPED",
            "stopped_utc": utc_now(),
            "stop_result": result,
            "evidence_status": "DETACHED; GUI remains user-managed",
        })
        validate_document("instance", record)
        atomic_write_json(instance_dir(project, instance_id) / "instance.json", record)
        append_audit(
            project.audit_path,
            "GUI_INSTANCE_DETACHED",
            instance_id=instance_id,
            pid=record.get("pid"),
            gui_closed=False,
        )
        return result
    state = runtime.state()
    if state and (
        state.get("pid") != record.get("pid")
        or state.get("port") != record["bridge_port"]
        or state.get("instance_id") != instance_id
    ):
        raise HeadlessError("INSTANCE_IDENTITY_MISMATCH: runtime does not match registered instance")
    result = runtime.stop(
        save_model=save_model,
        save_name=save_name,
        allow_unsaved=allow_unsaved,
    )
    if result.get("status") == "STOPPED":
        record.update(
            {
                "state": "STOPPED",
                "stopped_utc": utc_now(),
                "stop_result": result,
            }
        )
        validate_document("instance", record)
        atomic_write_json(
            instance_dir(project, instance_id) / "instance.json",
            record,
        )
        append_audit(
            project.audit_path,
            "INSTANCE_STOPPED",
            instance_id=instance_id,
            method=result.get("method"),
            pid=record.get("pid"),
        )
    return result


def observe_instance(record: dict[str, Any]) -> dict[str, Any]:
    """Overlay current Console liveness without mutating the registered state."""
    state = record.get("state")
    if state not in {"ATTACHED", "READY", "RUNNING", "BUSY", "STOPPING"}:
        return {"has_live_process": False}
    if str(record.get("engine_type", "")).endswith("_GUI"):
        return {"has_live_process": True}
    if not record.get("pid"):
        return {"state": "UNKNOWN", "recorded_state": state, "has_live_process": None}
    try:
        details = ConsoleRuntime._process_details(int(record["pid"]))
        fingerprint = identity_fingerprint(
            details,
            instance_id=record["instance_id"],
            engine_type=record["engine_type"],
            bridge_port=record["bridge_port"],
        )
        if fingerprint != record.get("identity_fingerprint"):
            raise ConsoleRuntimeError("Registered process identity mismatch")
    except ConsoleProcessMissing:
        return {"state": "STALE", "recorded_state": state, "has_live_process": False}
    except ConsoleRuntimeError as exc:
        return {"state": "UNKNOWN", "recorded_state": state, "has_live_process": None, "error": str(exc)}
    return {"has_live_process": True}


def list_instances(project: Project) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for name in (INSTANCES_DIR, LEGACY_INSTANCES_DIR):
        root = project.root / name
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*/instance.json")):
            record = read_json(path)
            validate_document("instance", record)
            record.update(observe_instance(record))
            by_id.setdefault(str(record["instance_id"]), record)
    return [by_id[key] for key in sorted(by_id)]

