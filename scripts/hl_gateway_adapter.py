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
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HEADLESS_SCRIPTS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS_SCRIPTS))

from pfc_headless.common import HeadlessError, append_audit, atomic_write_json, read_json  # noqa: E402
from pfc_headless.mcp_evidence import EVIDENCE_SCHEMA_VERSION  # noqa: E402
from pfc_headless.execution_authorization import execution_dispatch  # noqa: E402
from pfc_headless.model_build import compile_spec  # noqa: E402
from pfc_headless.script_compiler.compiler import is_program_spec  # noqa: E402
from pfc_headless.script_compiler.planner import (  # noqa: E402
    build_execution_plan,
    command_patch_sha256,
    compile_to_plan,
    is_execution_plan,
    load_execution_plan,
    plan_from_compiled,
)
from pfc_headless.runtime_monitor import (  # noqa: E402
    probe_and_classify_live,
)
from pfc_headless.runtime.bridge_http_client import (  # noqa: E402
    bridge_client_for_instance,
    call_execution_tool_with_fallback,
)
from pfc_headless.policy_authorization import policy_dispatch  # noqa: E402
from pfc_headless.project import Project  # noqa: E402
from pfc_headless.runtime.itasca_mcp_execution import (  # noqa: E402
    ItascaMCPClient,
    MCPStdioTransport,
    default_server_command,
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
    # Readiness can populate uv's cache. Keep index access out of submission.
    command = command_for_instance(
        project, instance_id, command=default_server_command(offline=tool == "itasca_execute_task")
    )
    client = ItascaMCPClient(MCPStdioTransport(command=command))
    try:
        client.initialize()
        client.validate_contract()
        try:
            reply = client.transport.request(request_id, "tools/call", {
                "name": tool,
                "arguments": arguments,
            })
        except (OSError, RuntimeError) as exc:
            # The request may have reached the engine before the stream closed.
            raise ConnectionError(str(exc)) from exc
        return unwrap_upstream_reply(reply, tool=tool)
    finally:
        client.close()


class _McpSession:
    """Lazily opened, single MCP stdio client shared within one adapter command.

    Only spawns `uvx itasca-mcp` when bridge HTTP was unavailable or unsuitable;
    multiple calls inside one command share the same stdio handshake.
    """

    def __init__(self, project: Path, instance_id: str) -> None:
        self.project = project
        self.instance_id = instance_id
        self._client: ItascaMCPClient | None = None
        self._next_id = 500

    def __enter__(self) -> "_McpSession":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                try:
                    self._client.transport.close()
                except Exception:
                    pass
            self._client = None

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._client is None:
            command = command_for_instance(
                self.project,
                self.instance_id,
                command=default_server_command(offline=False),
            )
            client = ItascaMCPClient(MCPStdioTransport(command=command))
            client.initialize()
            client.validate_contract()
            self._client = client
        self._next_id += 1
        reply = self._client.transport.request(
            self._next_id, "tools/call", {"name": tool, "arguments": arguments}
        )
        return unwrap_upstream_reply(reply, tool=tool)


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


def _project_input_file(project_path: Path, reference: str) -> Path:
    candidate = Path(str(reference)).expanduser()
    if not candidate.is_absolute():
        candidate = project_path / candidate
    resolved = candidate.resolve()
    try:
        resolved.relative_to(project_path.resolve())
    except ValueError as exc:
        raise HeadlessError(
            "BUILD_SPEC_FILE_OUTSIDE_PROJECT: build spec file must be inside "
            "the approved project directory"
        ) from exc
    return resolved


def prepare_run(args: argparse.Namespace) -> dict[str, Any]:
    project_path = Path(args.project).resolve()
    parameters = json.loads(args.parameters or "{}")
    if not isinstance(parameters, dict):
        raise ValueError("--parameters must be a JSON object")
    build_spec = None
    build_file_arg = getattr(args, "build_spec_file", None)
    inline_build_arg = getattr(args, "build_spec", None)
    if build_file_arg and inline_build_arg:
        raise HeadlessError(
            "MUTUALLY_EXCLUSIVE_ARGUMENTS: --build-spec and --build-spec-file"
        )
    if build_file_arg:
        spec_path = _project_input_file(project_path, build_file_arg)
        try:
            build_spec = json.loads(spec_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HeadlessError(
                f"BUILD_SPEC_FILE_INVALID: cannot read {spec_path}: {exc}"
            ) from exc
        if not isinstance(build_spec, dict):
            raise HeadlessError(
                "BUILD_SPEC_FILE_INVALID: --build-spec-file must contain a JSON object"
            )
    elif inline_build_arg:
        raw_spec = str(inline_build_arg)
        candidate_path = Path(raw_spec)
        # Accept a path to a JSON file as well as inline JSON. File paths bypass
        # the Windows ~32,767 character command-line limit for ExecutionPlan.
        if raw_spec.lstrip()[:1] != "{" and candidate_path.is_file():
            spec_path = _project_input_file(project_path, raw_spec)
            try:
                build_spec = json.loads(spec_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise HeadlessError(
                    f"BUILD_SPEC_INVALID: cannot read {spec_path}: {exc}"
                ) from exc
        else:
            try:
                build_spec = json.loads(raw_spec)
            except json.JSONDecodeError as exc:
                raise HeadlessError(f"BUILD_SPEC_INVALID: {exc}") from exc
        if not isinstance(build_spec, dict):
            raise ValueError("--build-spec must be a JSON object or path to a JSON file")

    # Compile ONCE and check approval consistency BEFORE execution_dispatch.
    # execution_dispatch consumes the one-time nonce; doing validation before it
    # guarantees that a mismatched or invalid build_spec never burns a permit.
    require_plan = bool(getattr(args, "require_plan", False))
    build_arg = build_spec
    if build_spec is not None:
        if is_execution_plan(build_spec):
            plan = load_execution_plan(build_spec)
        elif isinstance(build_spec.get("execution_plan"), dict) and is_execution_plan(
            build_spec["execution_plan"]
        ):
            # Output of `compile` returned inline: unwrap and verify its plan_hash.
            plan = load_execution_plan(build_spec["execution_plan"])
        elif require_plan:
            raise HeadlessError(
                "HL_EXECUTION_PLAN_REQUIRED: require_plan is set; build_spec must "
                "be an ExecutionPlan (contract=pfc.hl.execution_plan/1.0)"
            )
        elif is_program_spec(build_spec):
            # Raw program_spec is transcribed ONCE into a bound ExecutionPlan.
            plan = build_execution_plan(
                build_spec,
                strict_parameters=bool(
                    build_spec.get("strict_parameters", False)
                    or parameters.get("strict_parameters", False)
                ),
            )
        else:
            compiled_once = compile_spec(build_spec)
            plan = plan_from_compiled(
                build_spec if isinstance(build_spec, dict) else None,
                compiled_once,
            )
        build_arg = plan
        compiled_plan = plan["compiled"]

        allow_freeform = bool(parameters.get("allow_freeform_model", False))
        model_manifest_arg = getattr(args, "model_manifest", None)
        model_path = (
            Path(model_manifest_arg).expanduser().resolve()
            if model_manifest_arg
            else (project_path / "artifacts" / "P3" / "model.json")
        )
        if model_path.is_file() and not allow_freeform:
            approved_model = json.loads(model_path.read_text(encoding="utf-8"))
            expected_cmd_sha = command_patch_sha256(approved_model.get("config_patch") or {})
            actual_cmd_sha = command_patch_sha256(compiled_plan.get("config_patch") or {})
            if expected_cmd_sha and actual_cmd_sha != expected_cmd_sha:
                raise HeadlessError(
                    "BUILD_SPEC_MODEL_MISMATCH: build_spec commands_sha256 (%s) does not "
                    "match approved model manifest %s (%s). Recompile model.json from the "
                    "same approved specification or pass the matching build_spec."
                    % (actual_cmd_sha, model_path, expected_cmd_sha)
                )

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
            build_spec=build_arg,
            allow_freeform_model=bool(parameters.get("allow_freeform_model", False)),
            require_plan=bool(getattr(args, "require_plan", False)),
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
        # A failed response may still mean submission. Keep the intent even on timeout.
        intent = existing_evidence.with_name("gateway_submit_intent.json")
        if intent.exists():
            raise HeadlessError("SUBMISSION_UNKNOWN: reconcile the original task before proceeding")
        prepared = prepare_planned_run(project, args.run_id)
        bound = project.get_run(args.run_id)
        if (bound["task_status"] != "PREPARED" or not bound.get("mcp_connection_id")
                or not bound.get("instance_identity_fingerprint")):
            raise HeadlessError("Submission requires a verified connection and instance")
        request = dict(prepared["mcp_operation"]["arguments"])
        intent.parent.mkdir(parents=True, exist_ok=True)
        try:
            with intent.open("x", encoding="utf-8") as handle:
                json.dump({"run_id": args.run_id, "instance_id": bound["instance_id"],
                           "connection_id": bound["mcp_connection_id"],
                           "identity_fingerprint": bound["instance_identity_fingerprint"],
                           "request": request, "at": datetime.now(timezone.utc).isoformat()}, handle)
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError as exc:
            raise HeadlessError("SUBMISSION_UNKNOWN: concurrent submission") from exc
        reply = _mcp_call(
            "itasca_execute_task",
            request,
            request_id=101,
            project=project_path,
            instance_id=str(bound.get("instance_id") or ""),
        )
        task_id = _find_key(reply, {"task_id", "taskId"})
        if not task_id:
            raise ConnectionError("itasca_execute_task response has no task_id")
        evidence = _evidence(
            tool="itasca_execute_task",
            run=bound,
            request=request,
            response=reply,
            task_id=str(task_id),
        )
        evidence_path = existing_evidence
        atomic_write_json(evidence_path, evidence)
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
        started_ns = time.time_ns()
        started_mono = time.monotonic_ns()
        instance_id = str(run.get("instance_id") or "")
        try:
            bridge = bridge_client_for_instance(project, instance_id, timeout_s=20.0)
        except Exception:
            bridge = None
        request = {"task_id": task_id}
        with _McpSession(project_path, instance_id) as mcp:
            reply, transport_used = call_execution_tool_with_fallback(
                "itasca_check_task_status",
                request,
                bridge_client=bridge,
                mcp_caller=mcp.call,
                prefer_bridge=True,
            )
            evidence = _evidence(
                tool="itasca_check_task_status",
                run=run,
                request=request,
                response=reply,
                task_id=task_id,
            )
            evidence["transport"] = transport_used
            evidence_path = project.run_root(args.run_id) / "metadata" / "gateway_task_status.json"
            atomic_write_json(evidence_path, evidence)
            recorded = record_status(project, args.run_id, evidence_path=evidence_path)
            result: dict[str, Any] = {"status": "PASS", **recorded}
            result["status_transport"] = transport_used
            if getattr(args, "live_probe", False):
                # Optional read-only live state probe + L0-L3 classification owned by HL.
                # Never brakes automatically; braking stays a separate authorized call.
                thresholds: dict[str, float] | None = None
                raw_th = getattr(args, "probe_thresholds", None)
                if raw_th:
                    thresholds = json.loads(raw_th) if isinstance(raw_th, str) else dict(raw_th)
                task_status = str((result.get("run") or {}).get("task_status") or "")
                probe_info = probe_and_classify_live(
                    project,
                    args.run_id,
                    task_status=task_status,
                    remote_status=str(result.get("remote_status") or ""),
                    instance_id=instance_id,
                    thresholds=thresholds,
                    bridge_client=bridge,
                    mcp_caller=mcp.call,
                )
                result["live_probe"] = {
                    k: v for k, v in probe_info.items() if k != "classification"
                }
                if probe_info.get("classification") is not None:
                    result["runtime_classification"] = probe_info["classification"]
                append_audit(
                    evidence_path.with_name("probe_history.jsonl"), "LIVE_PROBE",
                    run_id=args.run_id, task_id=task_id, instance_id=instance_id,
                    identity=run.get("instance_identity_fingerprint"),
                    request_ns=started_ns, elapsed_ns=time.monotonic_ns()-started_mono,
                    remote_status=result.get("remote_status"), probe=result["live_probe"],
                    classification=result.get("runtime_classification"),
                )
        return result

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
    instance_id = str(run.get("instance_id") or "")
    args.instance_id = instance_id

    def execute() -> dict[str, Any]:
        route = interrupt_operation(project, args.run_id)
        task_id = str(route["task_id"])
        if run.get("task_status") != "RUNNING" or task_id != run.get("mcp_task_id"):
            raise HeadlessError("INTERRUPT_REQUIRES_CURRENT_RUNNING_TASK")
        bridge = bridge_client_for_instance(project, instance_id)
        current = bridge.check_task_status(task_id)["data"]
        if (
            current.get("task_status") != "running"
            or not run.get("task_description")
            or current.get("description") != run["task_description"]
        ):
            raise HeadlessError("INTERRUPT_TASK_IDENTITY_MISMATCH")
        # A timeout can mean the signal already arrived. Never replay it.
        reply = bridge.interrupt_task(task_id)
        if not reply.get("ok") or not reply.get("data", {}).get("interrupt_requested"):
            raise HeadlessError("INTERRUPT_NOT_ACKNOWLEDGED")
        evidence = _evidence(
            tool="itasca_interrupt_task", run=run, request={"task_id": task_id},
            response=reply, task_id=task_id,
        )
        evidence["transport"] = "bridge_http"
        path = project.run_root(args.run_id) / "metadata" / "gateway_interrupt.json"
        atomic_write_json(path, evidence)
        return {"status": "PASS", **record_interrupt(project, args.run_id, evidence_path=path)}

    return execution_dispatch(args, execute)


def compile_model(args: argparse.Namespace) -> dict[str, Any]:
    """Compile a build spec once into an ExecutionPlan (also exposed under compiled keys)."""
    if args.spec_file:
        spec = json.loads(Path(args.spec_file).read_text(encoding="utf-8"))
    else:
        spec = json.loads(args.spec or "{}")
    if not isinstance(spec, dict):
        raise ValueError("--spec must be a JSON object")
    strict_manual = bool(getattr(args, "strict_manual", False))
    strict_parameters = bool(getattr(args, "strict_parameters", False))
    plan = compile_to_plan(
        spec,
        strict_manual=strict_manual,
        strict_parameters=strict_parameters,
    )
    # Keep top-level config_patch/manifest/bundle for existing callers, and expose the
    # immutable, plan_hash-bound ExecutionPlan for hl_prepare_run(build_spec=...).
    result: dict[str, Any] = {
        **plan["compiled"],
        "execution_plan": plan,
        "plan_hash": plan["plan_hash"],
    }
    if args.output:
        output = Path(args.output).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        payload = {**result, "output": str(output)}
        output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        result["output"] = str(output)
    return result


def _live_status() -> int:
    # Deliberately no command dispatch. Re-open the project and authorize every query.
    for line in sys.stdin:
        try:
            project, run_id, thresholds = json.loads(line)
            result = run_status(argparse.Namespace(
                project=project, run_id=run_id, live_probe=True, probe_thresholds=thresholds,
            ))
            reply = json.dumps(result, allow_nan=False)
        except Exception as exc:
            reply = json.dumps({
                "status": "FAIL", "error_type": type(exc).__name__, "error": str(exc),
                "outcome_unknown": isinstance(exc, (TimeoutError, ConnectionError)),
            })
        print(reply, flush=True)
    return 0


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
    prepare.add_argument("--build-spec-file")
    prepare.add_argument("--model-manifest")
    prepare.add_argument(
        "--require-plan",
        nargs="?",
        const=True,
        default=False,
        type=lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on"),
    )
    prepare.add_argument("--authorization-credential", required=True)

    compile_parser = commands.add_parser("compile")
    compile_parser.add_argument("--spec")
    compile_parser.add_argument("--spec-file")
    compile_parser.add_argument("--strict-manual", action="store_true")
    compile_parser.add_argument("--strict-parameters", action="store_true")
    compile_parser.add_argument("--output")

    execute = commands.add_parser("execute")
    execute.add_argument("--project", required=True)
    execute.add_argument("--run-id", required=True)
    execute.add_argument("--authorization-credential", required=True)

    commands.add_parser("live-status")
    status = commands.add_parser("status")
    status.add_argument("--project", required=True)
    status.add_argument("--run-id", required=True)
    status.add_argument("--live-probe", action="store_true")
    status.add_argument("--probe-thresholds")

    done = commands.add_parser("finalize")
    done.add_argument("--project", required=True)
    done.add_argument("--run-id", required=True)
    done.add_argument("--authorization-credential", required=True)

    stop = commands.add_parser("interrupt")
    stop.add_argument("--project", required=True)
    stop.add_argument("--run-id", required=True)
    stop.add_argument("--authorization-credential", required=True)

    args = parser.parse_args()
    if args.command == "live-status":
        return _live_status()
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
        payload: dict[str, Any] = {
            "status": "FAIL",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        # compile and prepare never submit tasks to an external PFC solver:
        # every failure here is deterministic with zero external side effects.
        if args.command in ("compile", "prepare"):
            payload["side_effects"] = "NONE"
            payload["outcome_unknown"] = False
        _json(payload)
        return 1
    _json(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
