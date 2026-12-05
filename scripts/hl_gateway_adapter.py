#!/usr/bin/env python3
"""Thin controlled HL adapter used by the plugin's single MCP gateway.

Raw itasca-mcp tools are started only inside this process. They are never
registered with the Agent host. Every formal call first passes the persistent
project-boundary verifier.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HEADLESS_SCRIPTS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS_SCRIPTS))

from pfc_headless.common import read_json  # noqa: E402
from pfc_headless.mcp_evidence import EVIDENCE_SCHEMA_VERSION  # noqa: E402
from pfc_headless.execution_authorization import execution_dispatch  # noqa: E402
from pfc_headless.model_build import compile_spec  # noqa: E402
from pfc_headless.policy_authorization import policy_dispatch  # noqa: E402
from pfc_headless.project import Project  # noqa: E402
from pfc_headless.runtime.itasca_mcp_execution import (  # noqa: E402
    ItascaMCPClient,
    MCPStdioTransport,
    unwrap_upstream_reply,
)
from pfc_headless.runtime.runtime_connection_manager import (  # noqa: E402
    command_for_instance,
)
from pfc_headless.simulation import (  # noqa: E402
    attach_task,
    finalize_run,
    interrupt_operation,
    prepare_planned_run,
    prepare_project_case,
    record_interrupt,
    record_status,
)


def _json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=True, indent=2, allow_nan=False))


def _find_key(value: Any, names: set[str]) -> Any:
    if isinstance(value, dict):
        for name in names:
            if value.get(name) not in (None, ""):
                return value[name]
        for child in value.values():
            found = _find_key(child, names)
            if found not in (None, ""):
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_key(child, names)
            if found not in (None, ""):
                return found
    return None


def _mcp_call(
    tool: str,
    arguments: dict[str, Any],
    *,
    request_id: int,
    project: Path,
    instance_id: str,
) -> dict[str, Any]:
    if not str(instance_id or "").strip():
        raise RuntimeError(f"Run has no instance_id; cannot route {tool} to a Bridge")
    command = command_for_instance(project, instance_id)
    client = ItascaMCPClient(MCPStdioTransport(command=command))
    try:
        client.initialize()
        client.validate_contract()
        reply = client.transport.request(request_id, "tools/call", {
            "name": tool,
            "arguments": arguments,
        })
        return unwrap_upstream_reply(reply, tool=tool)
    finally:
        client.close()


def _operation_args(
    *,
    domain: str,
    command: str,
    project: Path,
    run_id: str | None = None,
    instance_id: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        domain=domain,
        command=command,
        project=str(project),
        run_id=run_id,
        instance_id=instance_id,
    )


def _evidence(
    *,
    tool: str,
    run: dict[str, Any],
    request: dict[str, Any],
    response: dict[str, Any],
    task_id: str | None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "status": "PASS",
        "tool": tool,
        "run_id": str(run["run_id"]),
        "instance_id": str(run["instance_id"]),
        "task_id": str(task_id) if task_id is not None else "",
        "connection_id": str(run["mcp_connection_id"]),
        "mcp_connection_id": str(run["mcp_connection_id"]),
        "identity_fingerprint": str(run["instance_identity_fingerprint"]),
        "observed_utc": now,
        "expires_utc": (
            datetime.now(timezone.utc) + timedelta(seconds=600)
        ).isoformat(timespec="seconds"),
        "request": request,
        "response": response,
    }


def prepare_run(args: argparse.Namespace) -> dict[str, Any]:
    project_path = Path(args.project).resolve()
    parameters = json.loads(args.parameters or "{}")
    if not isinstance(parameters, dict):
        raise ValueError("--parameters must be a JSON object")
    build_spec = None
    if getattr(args, "build_spec", None):
        build_spec = json.loads(args.build_spec)
        if not isinstance(build_spec, dict):
            raise ValueError("--build-spec must be a JSON object")
    operation = _operation_args(
        domain="run",
        command="prepare",
        project=project_path,
        instance_id=args.instance_id,
    )

    def execute() -> dict[str, Any]:
        project = Project.open(project_path)
        return prepare_project_case(
            project,
            case_id=args.case_id,
            run_id=args.run_id,
            parameters=parameters,
            instance_id=args.instance_id,
            build_spec=build_spec,
            allow_freeform_model=bool(parameters.get("allow_freeform_model", False)),
        )

    return execution_dispatch(args, execute)


def execute_run(args: argparse.Namespace) -> dict[str, Any]:
    project_path = Path(args.project).resolve()
    project = Project.open(project_path)
    run = project.get_run(args.run_id)
    operation = _operation_args(
        domain="run",
        command="execute",
        project=project_path,
        run_id=args.run_id,
        instance_id=str(run.get("instance_id") or ""),
    )

    def execute() -> dict[str, Any]:
        if run.get("task_status") != "PREPARED":
            if run.get("task_status") in {"SUBMITTED", "RUNNING", "COMPLETED"}:
                return {
                    "status": "PASS",
                    "idempotent": True,
                    "run": run,
                    "message": "Run already has a bound MCP task.",
                }
            raise RuntimeError(
                f"Only PREPARED Runs can execute; got {run.get('task_status')}"
            )
        existing_evidence = (
            project.run_root(args.run_id)
            / "metadata"
            / "gateway_execute_task.json"
        )
        if existing_evidence.is_file():
            evidence = read_json(existing_evidence)
            evidence["connection_id"] = str(run["mcp_connection_id"])
            evidence["mcp_connection_id"] = str(run["mcp_connection_id"])
            existing_evidence.write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            attached = attach_task(
                project,
                args.run_id,
                evidence_path=existing_evidence,
            )
            return {
                "status": "PASS",
                "task_id": attached["run"].get("mcp_task_id"),
                "run": attached["run"],
                "mcp_evidence": attached["mcp_evidence"],
                "recovered_existing_submission": True,
            }
        prepared = prepare_planned_run(project, args.run_id)
        request = dict(prepared["mcp_operation"]["arguments"])
        reply = _mcp_call(
            "itasca_execute_task",
            request,
            request_id=101,
            project=project_path,
            instance_id=str(run.get("instance_id") or ""),
        )
        task_id = _find_key(reply, {"task_id", "taskId"})
        if not task_id:
            raise RuntimeError("itasca_execute_task response has no task_id")
        evidence = _evidence(
            tool="itasca_execute_task",
            run=run,
            request=request,
            response=reply,
            task_id=str(task_id),
        )
        evidence_path = project.run_root(args.run_id) / "metadata" / "gateway_execute_task.json"
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        attached = attach_task(project, args.run_id, evidence_path=evidence_path)
        return {
            "status": "PASS",
            "task_id": str(task_id),
            "run": attached["run"],
            "mcp_evidence": attached["mcp_evidence"],
        }

    return execution_dispatch(args, execute)


def run_status(args: argparse.Namespace) -> dict[str, Any]:
    project_path = Path(args.project).resolve()
    project = Project.open(project_path)
    run = project.get_run(args.run_id)
    task_id = str(run.get("mcp_task_id") or "")
    if not task_id:
        raise RuntimeError("Run has no MCP task_id")
    operation = _operation_args(
        domain="run",
        command="status",
        project=project_path,
        run_id=args.run_id,
        instance_id=str(run.get("instance_id") or ""),
    )

    def execute() -> dict[str, Any]:
        request = {"task_id": task_id}
        reply = _mcp_call(
            "itasca_check_task_status",
            request,
            request_id=201,
            project=project_path,
            instance_id=str(run.get("instance_id") or ""),
        )
        evidence = _evidence(
            tool="itasca_check_task_status",
            run=run,
            request=request,
            response=reply,
            task_id=task_id,
        )
        evidence_path = project.run_root(args.run_id) / "metadata" / "gateway_task_status.json"
        evidence_path.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        recorded = record_status(project, args.run_id, evidence_path=evidence_path)
        return {"status": "PASS", **recorded}

    return policy_dispatch(operation, execute)


def finalize(args: argparse.Namespace) -> dict[str, Any]:
    project_path = Path(args.project).resolve()
    project = Project.open(project_path)
    run = project.get_run(args.run_id)
    operation = _operation_args(
        domain="run",
        command="finalize",
        project=project_path,
        run_id=args.run_id,
        instance_id=str(run.get("instance_id") or ""),
    )
    return execution_dispatch(
        args,
        lambda: {"status": "PASS", **finalize_run(project, args.run_id)},
    )


def interrupt(args: argparse.Namespace) -> dict[str, Any]:
    project_path = Path(args.project).resolve()
    project = Project.open(project_path)
    run = project.get_run(args.run_id)
    operation = _operation_args(
        domain="run",
        command="interrupt",
        project=project_path,
        run_id=args.run_id,
        instance_id=str(run.get("instance_id") or ""),
    )
    return execution_dispatch(args, lambda: interrupt_operation(project, args.run_id))


def compile_model(args: argparse.Namespace) -> dict[str, Any]:
    """Compile a ModelBuildSpec without executing or preparing a Run."""
    if args.spec_file:
        spec = json.loads(Path(args.spec_file).read_text(encoding="utf-8"))
    else:
        spec = json.loads(args.spec or "{}")
    if not isinstance(spec, dict):
        raise ValueError("--spec must be a JSON object")
    compiled = compile_spec(spec)
    if args.output:
        output = Path(args.output).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(compiled, ensure_ascii=False, indent=2, allow_nan=False)
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        compiled["output"] = str(output)
    return compiled


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    prepare = commands.add_parser("prepare")
    prepare.add_argument("--project", required=True)
    prepare.add_argument("--case-id", type=int, required=True)
    prepare.add_argument("--run-id", required=True)
    prepare.add_argument("--instance-id", required=True)
    prepare.add_argument("--parameters", default="{}")
    prepare.add_argument("--build-spec")
    prepare.add_argument("--authorization-credential", required=True)

    compile_parser = commands.add_parser("compile")
    compile_parser.add_argument("--spec")
    compile_parser.add_argument("--spec-file")
    compile_parser.add_argument("--output")

    execute = commands.add_parser("execute")
    execute.add_argument("--project", required=True)
    execute.add_argument("--run-id", required=True)
    execute.add_argument("--authorization-credential", required=True)

    status = commands.add_parser("status")
    status.add_argument("--project", required=True)
    status.add_argument("--run-id", required=True)

    done = commands.add_parser("finalize")
    done.add_argument("--project", required=True)
    done.add_argument("--run-id", required=True)
    done.add_argument("--authorization-credential", required=True)

    stop = commands.add_parser("interrupt")
    stop.add_argument("--project", required=True)
    stop.add_argument("--run-id", required=True)
    stop.add_argument("--authorization-credential", required=True)

    args = parser.parse_args()
    args.domain = "run"
    handlers = {
        "prepare": prepare_run,
        "compile": compile_model,
        "execute": execute_run,
        "status": run_status,
        "finalize": finalize,
        "interrupt": interrupt,
    }
    try:
        result = handlers[args.command](args)
    except Exception as exc:  # noqa: BLE001 - CLI must return a machine-readable failure
        _json({
            "status": "FAIL",
            "error_type": type(exc).__name__,
            "error": str(exc),
        })
        return 1
    _json(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
