#!/usr/bin/env python3
"""Bridge session helper: make PFC Bridge connection idempotent and cheap.

Method encoded here:
1. Do not repeat a full MCP handshake for every status poll.
2. Treat MCP evidence as a short-lived token: verify first, refresh only when
   missing, expired, or bound to a stale instance nonce.
3. Batch monitoring into one long-lived stdio MCP session (`watch`) instead of
   spawning `uvx itasca-mcp` repeatedly from shell/gateway calls.
4. Keep setup/probe calls behind the plugin's project-boundary policy and
   label them non-formal. Formal PFC execution still requires the signed
   execution credential; this script cannot substitute for it.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HEADLESS_SCRIPTS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS_SCRIPTS))

from pfc_headless.instance import load_instance  # noqa: E402
from pfc_headless.policy_authorization import policy_dispatch  # noqa: E402
from pfc_headless.project import Project  # noqa: E402
from pfc_headless.runtime.itasca_mcp_execution import (  # noqa: E402
    ItascaMCPClient,
    MCPStdioTransport,
    UpstreamToolError,
    unwrap_upstream_reply,
)
from pfc_headless.runtime.runtime_connection_manager import (  # noqa: E402
    command_for_instance,
)


def _operation_args(
    *,
    domain: str,
    command: str,
    project: Path,
    instance_id: str | None = None,
):
    from types import SimpleNamespace

    return SimpleNamespace(
        domain=domain,
        command=command,
        project=str(project),
        instance_id=instance_id,
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def _update_status(path: Path, **fields: Any) -> dict[str, Any]:
    current: dict[str, Any] = {}
    if path.is_file():
        try:
            current = _load_json(path)
        except (OSError, json.JSONDecodeError):
            current = {}
    current.update(fields)
    current["updated_utc"] = _now()
    _write_json(path, current)
    return current


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        process_query_limited_information = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(
            process_query_limited_information, False, int(pid)
        )
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(
                handle, ctypes.byref(exit_code)
            ):
                return True
            return exit_code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _terminate_pid(pid: int) -> bool:
    if pid <= 0 or not _pid_alive(pid):
        return False
    if os.name == "nt":
        process_terminate = 0x0001
        handle = ctypes.windll.kernel32.OpenProcess(
            process_terminate, False, int(pid)
        )
        if not handle:
            return False
        try:
            return bool(ctypes.windll.kernel32.TerminateProcess(handle, 1))
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), signal.SIGTERM)
    except OSError:
        return False
    return True


def _watch_paths(project: Path, run_id: str) -> tuple[Path, Path]:
    metadata = project / "runs" / run_id / "metadata"
    return metadata / "bridge_watch.json", metadata / "bridge_watch.log"


def _last_json_object(text: str) -> dict[str, Any] | None:
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    idx = 0
    while idx < len(text):
        while idx < len(text) and text[idx] not in "{[":
            idx += 1
        if idx >= len(text):
            break
        try:
            value, end = decoder.raw_decode(text[idx:])
            if isinstance(value, dict):
                found.append(value)
            idx += end
        except json.JSONDecodeError:
            idx += 1
    return found[-1] if found else None


def _run_headless(args: list[str], *, timeout: int = 180) -> dict[str, Any]:
    env = os.environ.copy()
    env["PFC_EXPERT_PLUGIN_ROOT"] = str(ROOT)
    process = subprocess.run(
        [sys.executable, str(ROOT / "skills" / "pfc-headless" / "scripts" / "headless.py"), *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    parsed = _last_json_object(process.stdout or "")
    if parsed is not None:
        return parsed
    raise RuntimeError(
        "headless command returned no JSON: %s"
        % ((process.stdout or "")[-500:] + " | stderr=" + (process.stderr or "")[-500:])
    )


def _verify(project: Path, instance_id: str, evidence: Path) -> dict[str, Any] | None:
    if not evidence.is_file():
        return None
    try:
        result = _run_headless(
            [
                "connection",
                "verify",
                "--project",
                str(project),
                "--instance-id",
                instance_id,
                "--mcp-evidence",
                str(evidence),
            ]
        )
        return result if result.get("ready") is True else None
    except Exception:
        return None


def _refresh_evidence(
    project: Path,
    instance_id: str,
    evidence: Path,
    output: Path,
    task_id: str | None,
) -> dict[str, Any]:
    project_obj = Project.open(project)
    instance = load_instance(project_obj, instance_id)
    nonce = str(instance.get("readiness_nonce") or "")
    if not nonce:
        raise RuntimeError("instance has no readiness_nonce")

    transport = MCPStdioTransport(
        command=command_for_instance(project, instance_id)
    )
    try:
        transport.connect()
        transport.notify_initialized()
        reply = transport.request(
            11,
            "tools/call",
            {
                "name": "itasca_execute_code",
                "arguments": {"code": 'print("PFC_EVIDENCE_NONCE=%s")' % nonce},
            },
        )
    finally:
        transport.close()
    _write_json(output, reply)

    cmd = [
        "connection",
        "record-mcp",
        "--project",
        str(project),
        "--instance-id",
        instance_id,
        "--tool",
        "itasca_execute_code",
        "--output-file",
        str(output),
        "--json-out",
        str(evidence),
    ]
    if task_id:
        cmd.extend(["--task-id", task_id])
    return _run_headless(cmd)


def _ensure_connection(
    project: Path,
    instance_id: str,
    evidence: Path,
    output: Path,
    task_id: str | None,
) -> dict[str, Any]:
    verified = _verify(project, instance_id, evidence)
    refreshed = False
    if verified is None:
        _refresh_evidence(project, instance_id, evidence, output, task_id)
        refreshed = True
        verified = _verify(project, instance_id, evidence)
    if verified is None:
        raise RuntimeError("Bridge evidence could not be verified after refresh")
    return {
        "status": "PASS",
        "ready": True,
        "state": verified.get("state"),
        "evidence": str(evidence),
        "evidence_expires_utc": verified.get("evidence_expires_utc"),
        "refreshed": refreshed,
        "verified_utc": _now(),
    }


def _run_id_from_project(project: Path, run_id: str) -> dict[str, Any]:
    return _load_json(project / "runs" / run_id / "metadata" / "run.json")


def _task_status(reply: dict[str, Any]) -> dict[str, Any]:
    try:
        payload = unwrap_upstream_reply(reply, tool="itasca_check_task_status")
    except UpstreamToolError as exc:
        return {
            "task_status": "ERROR",
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            },
        }
    data = payload.get("data")
    if not isinstance(data, dict):
        data = payload
    return {
        "task_status": data.get("task_status") or data.get("status") or "UNKNOWN",
        "data": data,
    }


def _connect_transport(project: Path, instance_id: str) -> MCPStdioTransport:
    transport = MCPStdioTransport(
        command=command_for_instance(project, instance_id)
    )
    transport.connect()
    transport.notify_initialized()
    return transport


def _label_setup_result(result: Any) -> dict[str, Any]:
    """Mark setup/probe calls as non-formal so they are not read as execution."""
    if isinstance(result, dict):
        authorization = result.get("authorization")
        authorization = (
            dict(authorization) if isinstance(authorization, dict) else {}
        )
        authorization.update({
            "mode": "policy_boundary_only",
            "formal_operation": False,
            "credential_required": False,
        })
        result["authorization"] = authorization
    return result


def cmd_connect(args: argparse.Namespace) -> dict[str, Any]:
    project = Path(args.project).resolve()
    evidence = Path(args.evidence).resolve()
    output = Path(args.output).resolve()
    operation = _operation_args(
        domain="bridge",
        command="execute_code",
        project=project,
        instance_id=args.instance_id,
    )
    return _label_setup_result(policy_dispatch(
        operation,
        lambda: _ensure_connection(
            project,
            args.instance_id,
            evidence,
            output,
            args.task_id,
        ),
    ))


def cmd_positions(args: argparse.Namespace) -> dict[str, Any]:
    """Read one diagnostic snapshot without printing large arrays to MCP."""
    project = Path(args.project).resolve()
    output = Path(args.output).resolve()
    output.relative_to(project)
    operation = _operation_args(domain="bridge", command="execute_code",
                                project=project, instance_id=args.instance_id)

    def execute() -> dict[str, Any]:
        if not _verify(project, args.instance_id, Path(args.evidence)):
            raise RuntimeError("Refresh instance evidence with bridge_session.py connect")
        client = ItascaMCPClient(_connect_transport(project, args.instance_id))
        try:
            data = client.read_ball_positions().encode("utf-8")
        finally:
            client.close()
        count = len(json.loads(data))
        with output.open("xb") as stream:
            stream.write(data)
        return {"status": "PASS", "path": str(output), "balls": count,
                "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    return _label_setup_result(policy_dispatch(operation, execute))


def cmd_status(args: argparse.Namespace) -> dict[str, Any]:
    project = Path(args.project).resolve()
    run = _run_id_from_project(project, args.run_id)
    task_id = str(run.get("mcp_task_id") or "")
    if not task_id:
        raise RuntimeError("run has no mcp_task_id")
    instance_id = str(run.get("instance_id") or "")
    if not instance_id:
        raise RuntimeError("run has no instance_id")
    operation = _operation_args(
        domain="bridge",
        command="check_task",
        project=project,
        instance_id=instance_id,
    )

    def execute() -> dict[str, Any]:
        transport = _connect_transport(project, instance_id)
        try:
            reply = transport.request(
                21,
                "tools/call",
                {"name": "itasca_check_task_status", "arguments": {"task_id": task_id}},
            )
        finally:
            transport.close()
        parsed = _task_status(reply)
        return {
            "status": "FAIL" if parsed["task_status"] == "ERROR" else "PASS",
            "run_id": args.run_id,
            "task_id": task_id,
            "task_status": parsed["task_status"],
            "data": parsed.get("data"),
        }

    return _label_setup_result(policy_dispatch(operation, execute))


def cmd_watch(args: argparse.Namespace) -> dict[str, Any]:
    project = Path(args.project).resolve()
    run = _run_id_from_project(project, args.run_id)
    task_id = str(run.get("mcp_task_id") or "")
    if not task_id:
        raise RuntimeError("run has no mcp_task_id")
    instance_id = str(run.get("instance_id") or args.instance_id or "")
    if not instance_id:
        raise RuntimeError("run has no instance_id")
    status_path = (
        Path(args.status_file).resolve()
        if getattr(args, "status_file", None)
        else _watch_paths(project, args.run_id)[0]
    )
    terminal_states = {"completed", "failed", "cancelled", "error"}
    _update_status(
        status_path,
        run_id=args.run_id,
        task_id=task_id,
        state="RUNNING",
        task_status="STARTING",
        watcher_pid=os.getpid(),
        started_utc=_now(),
        terminal=False,
        error=None,
    )

    operation = _operation_args(
        domain="bridge",
        command="execute_code" if args.ensure else "check_task",
        project=project,
        instance_id=instance_id,
    )

    def execute() -> dict[str, Any]:
        if args.ensure:
            if not args.evidence or not args.output:
                raise RuntimeError("--ensure requires --evidence and --output")
            evidence = Path(args.evidence).resolve()
            output = Path(args.output).resolve()
            _ensure_connection(project, instance_id, evidence, output, args.task_id)

        deadline = time.monotonic() + args.timeout_s
        interval = args.interval_s
        transport: MCPStdioTransport | None = None
        request_id = 30
        last: dict[str, Any] = {"task_status": "UNKNOWN"}
        reconnects = 0
        try:
            while time.monotonic() < deadline:
                if transport is None:
                    transport = _connect_transport(project, instance_id)
                try:
                    reply = transport.request(
                        request_id,
                        "tools/call",
                        {"name": "itasca_check_task_status", "arguments": {"task_id": task_id}},
                    )
                    request_id += 1
                    last = _task_status(reply)
                    status = str(last["task_status"])
                    # Keep terminal=false until the final update below writes the
                    # terminal state together with terminal=true, so readers never
                    # observe terminal=true with state still RUNNING.
                    _update_status(
                        status_path,
                        task_status=status,
                        reconnects=reconnects,
                        terminal=False,
                    )
                    print(
                        json.dumps(
                            {
                                "run_id": args.run_id,
                                "task_id": task_id,
                                "task_status": status,
                                "at": _now(),
                            },
                            ensure_ascii=True,
                        ),
                        flush=True,
                    )
                    if status.lower() in terminal_states:
                        break
                    time.sleep(interval)
                    interval = min(args.max_interval_s, max(interval * 1.5, interval + 1))
                except Exception:
                    reconnects += 1
                    if transport is not None:
                        transport.close()
                    transport = None
                    if reconnects > 3:
                        _update_status(
                            status_path,
                            state="ERROR",
                            terminal=True,
                            error="watch reconnect limit exceeded",
                        )
                        raise
                    time.sleep(2)
        finally:
            if transport is not None:
                transport.close()

        ok = str(last.get("task_status")).lower() == "completed"
        final_state = (
            "COMPLETED"
            if ok
            else "CANCELLED"
            if str(last.get("task_status")).lower() == "cancelled"
            else "FAILED"
        )
        _update_status(
            status_path,
            state=final_state,
            task_status=last.get("task_status"),
            terminal=True,
            reconnects=reconnects,
        )
        return {
            "status": "PASS" if ok else "FAIL",
            "run_id": args.run_id,
            "task_id": task_id,
            "task_status": last.get("task_status"),
            "reconnects": reconnects,
            "method": "single_long_lived_mcp_session",
            "status_file": str(status_path),
        }

    try:
        return _label_setup_result(policy_dispatch(operation, execute))
    except Exception as exc:
        _update_status(
            status_path,
            state="ERROR",
            terminal=True,
            error=f"{type(exc).__name__}: {exc}",
        )
        raise


def cmd_watch_start(args: argparse.Namespace) -> dict[str, Any]:
    project = Path(args.project).resolve()
    status_path, log_path = _watch_paths(project, args.run_id)
    if status_path.is_file():
        existing = _load_json(status_path)
        pid = int(existing.get("watcher_pid") or 0)
        if _pid_alive(pid) and not bool(existing.get("terminal")):
            return {
                "status": "PASS",
                "state": "ALREADY_RUNNING",
                "watcher_pid": pid,
                "status_file": str(status_path),
                "watch": existing,
            }
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "watch",
        "--project",
        str(project),
        "--run-id",
        args.run_id,
        "--instance-id",
        str(args.instance_id or "pfc3d_9001"),
        "--status-file",
        str(status_path),
        "--timeout-s",
        str(args.timeout_s),
        "--interval-s",
        str(args.interval_s),
        "--max-interval-s",
        str(args.max_interval_s),
    ]
    if args.evidence:
        command.extend(["--evidence", str(Path(args.evidence).resolve())])
    if args.output:
        command.extend(["--output", str(Path(args.output).resolve())])
    if args.task_id:
        command.extend(["--task-id", str(args.task_id)])
    if args.ensure:
        command.append("--ensure")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = log_path.open("a", encoding="utf-8", newline="\n")
    try:
        kwargs: dict[str, Any] = {
            "cwd": str(ROOT),
            "stdin": subprocess.DEVNULL,
            "stdout": log,
            "stderr": subprocess.STDOUT,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = (
                subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP
            )
        else:
            kwargs["start_new_session"] = True
        process = subprocess.Popen(command, **kwargs)
    finally:
        log.close()
    initial = {
        "run_id": args.run_id,
        "state": "STARTING",
        "task_status": "STARTING",
        "watcher_pid": process.pid,
        "started_utc": _now(),
        "updated_utc": _now(),
        "terminal": False,
        "status_file": str(status_path),
        "log_file": str(log_path),
    }
    _write_json(status_path, initial)
    return {
        "status": "PASS",
        "state": "STARTED",
        "watcher_pid": process.pid,
        "status_file": str(status_path),
        "log_file": str(log_path),
    }


def cmd_watch_status(args: argparse.Namespace) -> dict[str, Any]:
    project = Path(args.project).resolve()
    status_path, log_path = _watch_paths(project, args.run_id)
    if not status_path.is_file():
        return {
            "status": "FAIL",
            "state": "NOT_STARTED",
            "run_id": args.run_id,
            "status_file": str(status_path),
        }
    current = _load_json(status_path)
    pid = int(current.get("watcher_pid") or 0)
    alive = _pid_alive(pid)
    terminal = bool(current.get("terminal"))
    if not alive and not terminal:
        current = _update_status(
            status_path,
            state="STALE",
            watcher_alive=False,
            terminal=False,
        )
    else:
        current["watcher_alive"] = alive
    return {
        "status": "PASS",
        "run_id": args.run_id,
        "status_file": str(status_path),
        "log_file": str(log_path),
        **current,
    }


def cmd_watch_stop(args: argparse.Namespace) -> dict[str, Any]:
    project = Path(args.project).resolve()
    status_path, _ = _watch_paths(project, args.run_id)
    if not status_path.is_file():
        return {
            "status": "PASS",
            "state": "NOT_RUNNING",
            "run_id": args.run_id,
        }
    current = _load_json(status_path)
    pid = int(current.get("watcher_pid") or 0)
    stopped = _terminate_pid(pid)
    current = _update_status(
        status_path,
        state="STOPPED",
        terminal=True,
        watcher_alive=False,
        stopped_utc=_now(),
    )
    return {
        "status": "PASS",
        "state": "STOPPED" if stopped else "ALREADY_EXITED",
        "watcher_pid": pid,
        "watch": current,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    connect = sub.add_parser("connect")
    connect.add_argument("--project", required=True)
    connect.add_argument("--instance-id", default="pfc3d_9001")
    connect.add_argument("--evidence", required=True)
    connect.add_argument("--output", required=True)
    connect.add_argument("--task-id")

    positions = sub.add_parser("positions", help="Export a verified ball coordinate snapshot")
    positions.add_argument("--project", required=True)
    positions.add_argument("--instance-id", default="pfc3d_9001")
    positions.add_argument("--evidence", required=True)
    positions.add_argument("--output", required=True)

    status = sub.add_parser("status")
    status.add_argument("--project", required=True)
    status.add_argument("--run-id", required=True)

    watch = sub.add_parser("watch")
    watch.add_argument("--project", required=True)
    watch.add_argument("--run-id", required=True)
    watch.add_argument("--instance-id", default="pfc3d_9001")
    watch.add_argument("--evidence")
    watch.add_argument("--output")
    watch.add_argument("--task-id")
    watch.add_argument("--status-file")
    watch.add_argument("--ensure", action="store_true")
    watch.add_argument("--timeout-s", type=float, default=1800)
    watch.add_argument("--interval-s", type=float, default=5)
    watch.add_argument("--max-interval-s", type=float, default=30)

    watch_start = sub.add_parser("watch-start")
    watch_start.add_argument("--project", required=True)
    watch_start.add_argument("--run-id", required=True)
    watch_start.add_argument("--instance-id", default="pfc3d_9001")
    watch_start.add_argument("--evidence")
    watch_start.add_argument("--output")
    watch_start.add_argument("--task-id")
    watch_start.add_argument("--ensure", action="store_true")
    watch_start.add_argument("--timeout-s", type=float, default=1800)
    watch_start.add_argument("--interval-s", type=float, default=5)
    watch_start.add_argument("--max-interval-s", type=float, default=30)

    watch_status = sub.add_parser("watch-status")
    watch_status.add_argument("--project", required=True)
    watch_status.add_argument("--run-id", required=True)

    watch_stop = sub.add_parser("watch-stop")
    watch_stop.add_argument("--project", required=True)
    watch_stop.add_argument("--run-id", required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    handlers = {
        "connect": cmd_connect,
        "positions": cmd_positions,
        "status": cmd_status,
        "watch": cmd_watch,
        "watch-start": cmd_watch_start,
        "watch-status": cmd_watch_status,
        "watch-stop": cmd_watch_stop,
    }
    try:
        result = handlers[args.command](args)
        print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False))
        return 0 if result.get("status", "PASS") in {"PASS", "COMPLETED"} else 2
    except Exception as exc:  # noqa: BLE001 - CLI reports machine-readable errors
        print(
            json.dumps(
                {"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"},
                ensure_ascii=True,
                indent=2,
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
