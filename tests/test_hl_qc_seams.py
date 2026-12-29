"""Offline tests for HL gateway/compiler/feedback/runtime-monitor seam alignment."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HEADLESS_SCRIPTS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS_SCRIPTS))
sys.path.insert(0, str(ROOT / "scripts"))

import hl_gateway_adapter as adapter_mod  # noqa: E402
from pfc_headless.common import HeadlessError, utc_now  # noqa: E402
from pfc_headless.contracts import make_case, make_project  # noqa: E402
from pfc_headless.feedback import prepare_feedback_run  # noqa: E402
from pfc_headless.project import Project  # noqa: E402
from pfc_headless.runtime_monitor import classify, parse_probe_snapshot  # noqa: E402
from pfc_headless.script_compiler import build_triaxial_spec  # noqa: E402
from pfc_headless.script_compiler.compiler import compile_program_spec  # noqa: E402
from pfc_headless.script_compiler.planner import build_execution_plan  # noqa: E402
from pfc_headless.script_compiler.spec import ProgramCompileError  # noqa: E402
from pfc_headless.simulation import compile_spec, prepare_project_case  # noqa: E402


def _make_project(tmp: str) -> tuple[Project, Path]:
    root = Path(tmp) / "project"
    case_dir = root / "cases" / "case_0"
    case_dir.mkdir(parents=True)
    config = {
        "run_id": "placeholder", "case_id": 0, "setup": [], "solve": "",
        "sample_mode": "cycle", "sample_stride_cycles": 5000,
    }
    (case_dir / "case_config.json").write_text(json.dumps(config), encoding="utf-8")
    case = make_case(
        case_id=0, case_name="case0", engine_dimension=3,
        config_path="cases/case_0/case_config.json",
    )
    (case_dir / "case.json").write_text(json.dumps(case), encoding="utf-8")
    doc = make_project(project_id="p_hl_seams", project_name="hl_seams", project_root=str(root))
    doc["cases"] = [{"case_id": 0, "path": "cases/case_0/case.json"}]
    (root / "project.json").write_text(json.dumps(doc), encoding="utf-8")
    return Project.open(root), root


FAKE_INSTANCE = {
    "instance_id": "pfc3d_9001", "state": "READY",
    "engine_type": "PFC3D_CONSOLE",
}


def _prepare_run(project: Project, run_id: str, build_spec: dict, **kwargs) -> dict:
    with mock.patch("pfc_headless.simulation.load_instance", return_value=FAKE_INSTANCE), \
         mock.patch(
             "pfc_headless.simulation.prepare_planned_run",
             side_effect=lambda proj, rid: {"status": "PASS", "run": proj.get_run(rid)},
         ):
        return prepare_project_case(
            project, case_id=0, run_id=run_id,
            instance_id="pfc3d_9001", build_spec=build_spec, **kwargs,
        )


def _write_approved_feedback(root: Path, feedback_id: str, original_run_id: str, **extra) -> Path:
    fb_dir = root / "audit" / "feedback"
    fb_dir.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema_version": "1.0.0",
        "feedback_id": feedback_id,
        "run_id": original_run_id,
        "source": "pfc-scientific-visualization",
        "referenced_artifacts": [],
        "findings": [{"finding_id": "F1", "statement": "Adjust compaction duration"}],
        "missing_data": [],
        "recommended_sampling": {},
        "recommended_parameters": {},
        "recommended_actions": ["rerun_with_new_spec"],
        "status": "APPROVED",
        "review": {"status": "APPROVED"},
        "produced_utc": utc_now(),
        "attempts": [],
        "active_attempt_run_id": None,
    }
    doc.update(extra)
    path = fb_dir / f"{feedback_id}.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class StrictParametersGateTests(unittest.TestCase):
    def test_presets_pass_strict_parameters(self) -> None:
        plan = build_execution_plan(build_triaxial_spec(), strict_parameters=True)
        self.assertTrue(plan["plan_hash"])
        self.assertEqual(plan["compiled"]["manifest"]["unreferenced_numeric_parameters"], [])

    def test_unused_numeric_parameter_blocked_only_in_strict_mode(self) -> None:
        spec = build_triaxial_spec()
        spec["parameters"]["unused_density_probe_kg_m3"] = 4321.0
        loose = compile_program_spec(spec)
        self.assertIn(
            "parameters.unused_density_probe_kg_m3",
            loose["manifest"]["unreferenced_numeric_parameters"],
        )
        with self.assertRaises(ProgramCompileError) as ctx:
            compile_program_spec(spec, strict_parameters=True)
        self.assertEqual(ctx.exception.code, "SPEC_UNREFERENCED_PARAMETERS")


class ExecutionPlanGatewaySeamTests(unittest.TestCase):
    def test_adapter_compile_emits_plan_and_output_roundtrips_into_prepare(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "compiled_model.json"
            args = argparse.Namespace(
                spec=json.dumps(build_triaxial_spec(), ensure_ascii=False),
                spec_file=None, output=str(out_file),
                strict_manual=False, strict_parameters=True,
            )
            result = adapter_mod.compile_model(args)
            self.assertEqual(result["status"], "PASS")
            self.assertIn("config_patch", result)
            self.assertIn("bundle", result)
            plan = result["execution_plan"]
            self.assertEqual(plan["plan_hash"], result["plan_hash"])
            self.assertEqual(Path(result["output"]), out_file.resolve())

            saved = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "PASS")
            self.assertEqual(saved["execution_plan"]["plan_hash"], plan["plan_hash"])

            # Feeding the saved file content back as build_spec never recompiles.
            project, _ = _make_project(tmp)
            with mock.patch(
                "pfc_headless.simulation.compile_spec",
                side_effect=AssertionError("compile_spec must not run for ExecutionPlan"),
            ) as spy:
                _prepare_run(project, "roundtrip_run", saved)
                self.assertEqual(spy.call_count, 0)
            run_cfg = json.loads(
                (project.run_root("roundtrip_run") / "input" / "config.json").read_text(encoding="utf-8")
            )
            self.assertEqual(run_cfg["execution_plan_hash"], plan["plan_hash"])

    def test_raw_program_spec_prepare_binds_plan_hash_and_require_plan_rejects_it(self) -> None:
        spec = build_triaxial_spec()
        expected_hash = build_execution_plan(spec)["plan_hash"]
        with tempfile.TemporaryDirectory() as tmp:
            project, _ = _make_project(tmp)
            _prepare_run(project, "raw_spec_bound", spec)
            run_cfg = json.loads(
                (project.run_root("raw_spec_bound") / "input" / "config.json").read_text(encoding="utf-8")
            )
            self.assertEqual(run_cfg["execution_plan_hash"], expected_hash)

            runs_before = sorted(p.name for p in (project.root / "runs").iterdir())
            with self.assertRaises(HeadlessError) as ctx:
                _prepare_run(project, "must_reject", spec, require_plan=True)
            self.assertIn("HL_EXECUTION_PLAN_REQUIRED", str(ctx.exception))
            runs_after = sorted(p.name for p in (project.root / "runs").iterdir())
            self.assertEqual(runs_before, runs_after)


class FeedbackModelInheritanceTests(unittest.TestCase):
    def test_inherits_original_compiled_model_when_no_new_spec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project, root = _make_project(tmp)
            _prepare_run(project, "orig_run", build_triaxial_spec())
            _write_approved_feedback(root, "fb_inherit", "orig_run")
            created = prepare_feedback_run(project, "fb_inherit", run_id="fb_run_1")
            self.assertEqual(created["run"]["task_status"], "PREPARED")
            orig_cfg = json.loads((project.run_root("orig_run") / "input" / "config.json").read_text(encoding="utf-8"))
            new_cfg = json.loads(Path(created["config_path"]).read_text(encoding="utf-8"))
            self.assertEqual(new_cfg["setup"], orig_cfg["setup"])
            self.assertTrue(new_cfg["solve"])
            self.assertTrue(new_cfg.get("build_provenance"))
            self.assertTrue(project.get_run("fb_run_1").get("preflight"))

    def test_changed_feedback_rejected_before_credential_consumption(self):
        import headless
        with tempfile.TemporaryDirectory() as tmp:
            project, root = _make_project(tmp)
            spec = build_triaxial_spec()
            _prepare_run(project, "parent", spec)
            _write_approved_feedback(
                root, "changed", "parent", recommended_program_spec=spec,
                review={"status": "APPROVED", "validated_plan_hash": "0" * 64},
            )
            argv = ["headless.py", "--authorization-credential", "unused", "feedback",
                    "prepare-run", "--project", str(root), "--feedback-id", "changed",
                    "--run-id", "rejected", "--instance-id", "pfc3d_9001"]
            with mock.patch.object(sys, "argv", argv), mock.patch(
                "pfc_headless.policy_authorization.authorize"
            ), mock.patch("pfc_headless.execution_authorization.execution_dispatch") as dispatch:
                with self.assertRaisesRegex(HeadlessError, "FEEDBACK_PLAN_CHANGED_AFTER_APPROVAL"):
                    headless.main()
                dispatch.assert_not_called()
                self.assertFalse((root / "runs" / "rejected").exists())

    def test_feedback_preflight_compiles_once_and_detects_change_during_dispatch(self):
        from pfc_headless.feedback import plan_feedback_run
        with tempfile.TemporaryDirectory() as tmp:
            project, root = _make_project(tmp)
            spec = build_triaxial_spec()
            _prepare_run(project, "parent", spec)
            path = _write_approved_feedback(
                root, "pending", "parent", recommended_program_spec=spec,
                review={"status": "APPROVED", "validated_plan_hash": build_execution_plan(spec)["plan_hash"]},
            )
            with mock.patch("pfc_headless.feedback.build_execution_plan", wraps=build_execution_plan) as build:
                create = plan_feedback_run(project, "pending", run_id="ready")
                self.assertFalse((root / "runs" / "ready").exists())
                path.write_text("{}", encoding="utf-8")
                with self.assertRaisesRegex(HeadlessError, "FEEDBACK_PLAN_CHANGED_AFTER_APPROVAL"):
                    create()
                build.assert_called_once()
                self.assertFalse((root / "runs" / "ready").exists())

    def test_feedback_review_hash_survives_sorted_json_storage(self) -> None:
        from pfc_headless.common import atomic_write_json, read_json
        from pfc_headless.feedback import _validate_feedback_model_source

        with tempfile.TemporaryDirectory() as tmp:
            project, root = _make_project(tmp)
            spec = build_triaxial_spec()
            _prepare_run(project, "parent", spec)
            feedback = {"run_id": "parent", "recommended_program_spec": spec}
            _, approved = _validate_feedback_model_source(project, feedback)
            path = _write_approved_feedback(
                root, "sorted_fb", "parent", recommended_program_spec=spec,
                review={"status": "APPROVED", "validated_plan_hash": approved},
            )
            atomic_write_json(path, read_json(path))
            stored = read_json(path)["recommended_program_spec"]
            self.assertEqual(approved, build_execution_plan(stored)["plan_hash"])
            prepare_feedback_run(project, "sorted_fb", run_id="sorted_child")
            self.assertEqual(project.get_run("sorted_child")["run_id"], "sorted_child")

    def test_recommended_program_spec_retranscribes_and_checks_approved_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project, root = _make_project(tmp)
            _prepare_run(project, "orig_run_2", build_triaxial_spec())

            new_spec = build_triaxial_spec()
            # Change a numeric parameter that alters emitted PFC commands.
            param_key = next(iter(new_spec["parameters"]))
            orig_val = new_spec["parameters"][param_key]
            new_spec["parameters"][param_key] = orig_val * 2 if isinstance(orig_val, (int, float)) else orig_val

            new_plan = build_execution_plan(new_spec)
            self.assertNotEqual(new_plan["plan_hash"], build_execution_plan(build_triaxial_spec())["plan_hash"])

            # Approved hash mismatch: rejected BEFORE creating any Run directory.
            _write_approved_feedback(
                root, "fb_bad_hash", "orig_run_2",
                recommended_program_spec=new_spec,
                review={"status": "APPROVED", "validated_plan_hash": "0" * 64},
            )
            with self.assertRaises(HeadlessError) as ctx:
                prepare_feedback_run(project, "fb_bad_hash", run_id="bad_hash_run")
            self.assertIn("FEEDBACK_PLAN_CHANGED_AFTER_APPROVAL", str(ctx.exception))
            with self.assertRaises(HeadlessError):
                project.run_root("bad_hash_run")
            self.assertFalse((project.root / "runs" / "bad_hash_run").exists())

            # Matching approved hash: new ExecutionPlan is bound and model patch applied.
            _write_approved_feedback(
                root, "fb_good", "orig_run_2",
                recommended_program_spec=new_spec,
                review={"status": "APPROVED", "validated_plan_hash": new_plan["plan_hash"]},
            )
            created = prepare_feedback_run(project, "fb_good", run_id="good_fb_run")
            new_cfg = json.loads(Path(created["config_path"]).read_text(encoding="utf-8"))
            manifest = json.loads(
                (project.run_root("good_fb_run") / "input" / "build_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["plan_hash"], new_plan["plan_hash"])
            self.assertEqual(new_cfg["setup"], new_plan["compiled"]["config_patch"]["setup"])
            self.assertEqual(project.get_run("good_fb_run")["build_provenance"]["plan_hash"], new_plan["plan_hash"])


class InterruptGatewayTests(unittest.TestCase):
    def test_interrupt_requires_identity_and_never_replays_on_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(adapter_mod.Project, "open") as opened, \
             mock.patch.object(adapter_mod, "execution_dispatch", side_effect=lambda args, action: action()), \
             mock.patch.object(adapter_mod, "interrupt_operation", return_value={"task_id": "t1"}), \
             mock.patch.object(adapter_mod, "bridge_client_for_instance") as client, \
             mock.patch.object(adapter_mod, "record_interrupt", return_value={}) as record:
            args = argparse.Namespace(project=tmp, run_id="r1")
            root = Path(tmp)
            (root / "metadata").mkdir()
            project = opened.return_value
            project.run_root.return_value = root
            project.get_run.return_value = {
                "run_id": "r1", "instance_id": "pfc3d_9001", "task_status": "RUNNING",
                "mcp_task_id": "t1", "task_description": "owned", "mcp_connection_id": "conn",
                "instance_identity_fingerprint": "fingerprint",
            }
            bridge = client.return_value
            status = {"task_status": "running", "description": "other"}
            bridge.check_task_status.return_value = {"data": status}
            with self.assertRaisesRegex(HeadlessError, "IDENTITY_MISMATCH"):
                adapter_mod.interrupt(args)
            bridge.interrupt_task.assert_not_called()
            status["description"] = "owned"
            bridge.interrupt_task.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                adapter_mod.interrupt(args)
            bridge.interrupt_task.assert_called_once_with("t1")
            record.assert_not_called()
            bridge.interrupt_task.side_effect = None
            bridge.interrupt_task.return_value = {"ok": True, "data": {"interrupt_requested": True}}
            self.assertEqual(adapter_mod.interrupt(args)["status"], "PASS")
            record.assert_called_once()
            evidence = json.loads((root / "metadata/gateway_interrupt.json").read_text(encoding="utf8"))
            self.assertEqual(evidence["task_id"], "t1")


class RuntimeProbeClassificationTests(unittest.TestCase):
    def test_parse_probe_snapshot_and_classify_levels(self) -> None:
        payload = {"cycle": 1200, "max_unbalanced_force": 2.0e6, "mechanical_time": 0.01, "timestep": 1e-5}
        reply = {"content": [{"type": "text", "text": f"PFC_RUNTIME_SNAPSHOT {json.dumps(payload)}\n"}]}
        snap = parse_probe_snapshot(reply)
        self.assertEqual(snap["cycle"], 1200)
        snap["task_state"] = "RUNNING"
        verdict = classify(snap)
        self.assertEqual(verdict["level"], "L3")
        self.assertTrue(verdict["brake"])
        self.assertEqual(verdict["recommended_action"], "emergency_brake_preserve_evidence_notify_IT_RE")

        ok = classify({"cycle": 10, "max_unbalanced_force": 1e-4, "task_state": "RUNNING"})
        self.assertEqual(ok["level"], "L0")
        self.assertFalse(ok["brake"])

    def _run_status_with_mocks(
        self, *, live_probe: bool, task_status: str = "RUNNING",
        bridge_fails: bool = False, probe_raises_on_both: bool = False,
    ):
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        run_root = Path(tmp_dir.name) / "runs" / "r1"
        (run_root / "metadata").mkdir(parents=True)
        fake_project = mock.Mock()
        fake_project.run_root.side_effect = lambda rid: Path(tmp_dir.name) / "runs" / str(rid)
        fake_project.get_run.return_value = {
            "run_id": "r1", "instance_id": "pfc3d_9001", "mcp_task_id": "task-1",
        }
        bridge_calls: list[str] = []
        mcp_calls: list[str] = []
        snap = {"cycle": 500, "max_unbalanced_force": 2.5e6, "mechanical_time": 0.01, "timestep": 1e-5}
        probe_payload = {"ok": True, "data": {"output": f"PFC_RUNTIME_SNAPSHOT {json.dumps(snap)}"}}
        status_payload = {"ok": True, "data": {"task_id": "task-1", "task_status": "running", "output": ""}}

        fake_bridge = mock.Mock()
        def bridge_call_tool(tool: str, arguments: dict):
            bridge_calls.append(tool)
            if bridge_fails:
                raise ConnectionError("bridge unreachable")
            if tool == "itasca_check_task_status":
                return status_payload
            if tool == "itasca_execute_code":
                return probe_payload
            raise AssertionError(tool)
        fake_bridge.call_tool.side_effect = bridge_call_tool

        fake_session = mock.Mock()
        def mcp_call(tool: str, arguments: dict):
            mcp_calls.append(tool)
            if tool == "itasca_check_task_status":
                return status_payload
            if tool == "itasca_execute_code":
                if probe_raises_on_both:
                    raise ConnectionError("mcp probe also failed")
                return probe_payload
            raise AssertionError(tool)
        fake_session.call.side_effect = mcp_call
        fake_session.__enter__ = mock.Mock(return_value=fake_session)
        fake_session.__exit__ = mock.Mock(return_value=False)

        recorded = {
            "run": {"task_status": task_status},
            "remote_status": "running" if task_status == "RUNNING" else "completed",
            "mcp_evidence": {},
            "error_summary": None,
        }
        args = argparse.Namespace(
            project="/tmp/fake_project", run_id="r1",
            live_probe=live_probe, probe_thresholds=None,
        )
        with mock.patch.object(adapter_mod, "Project") as proj_cls, \
             mock.patch.object(adapter_mod, "_operation_args", return_value=argparse.Namespace()), \
             mock.patch.object(adapter_mod, "policy_dispatch", side_effect=lambda op, fn: fn()), \
             mock.patch.object(adapter_mod, "bridge_client_for_instance", return_value=fake_bridge), \
             mock.patch.object(adapter_mod, "_McpSession", return_value=fake_session), \
             mock.patch.object(adapter_mod, "_evidence", return_value={}), \
             mock.patch.object(adapter_mod, "record_status", return_value=recorded):
            proj_cls.open.return_value = fake_project
            result = adapter_mod.run_status(args)
        return result, bridge_calls, mcp_calls

    def test_status_uses_bridge_http_without_spawning_mcp(self) -> None:
        result, b_calls, m_calls = self._run_status_with_mocks(live_probe=False)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["status_transport"], "bridge_http")
        self.assertEqual(b_calls, ["itasca_check_task_status"])
        self.assertEqual(m_calls, [])
        self.assertNotIn("runtime_classification", result)

    def test_live_probe_via_bridge_classifies_l3_without_auto_braking(self) -> None:
        result, b_calls, m_calls = self._run_status_with_mocks(live_probe=True)
        self.assertEqual(result["status"], "PASS")
        self.assertTrue(result["live_probe"]["performed"])
        self.assertEqual(result["live_probe"]["transport"], "bridge_http")
        self.assertEqual(result["runtime_classification"]["level"], "L3")
        self.assertTrue(result["runtime_classification"]["requires_user_decision"])
        self.assertEqual(b_calls, ["itasca_check_task_status", "itasca_execute_code"])
        self.assertEqual(m_calls, [])

    def test_bridge_failure_falls_back_to_shared_mcp_session(self) -> None:
        result, b_calls, m_calls = self._run_status_with_mocks(live_probe=True, bridge_fails=True)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["status_transport"], "mcp_stdio")
        self.assertEqual(m_calls, ["itasca_check_task_status", "itasca_execute_code"])
        self.assertTrue(result["live_probe"]["performed"])

    def test_live_probe_skips_terminal_task_and_survives_double_failure(self) -> None:
        result, b_calls, m_calls = self._run_status_with_mocks(live_probe=True, task_status="COMPLETED")
        self.assertEqual(result["status"], "PASS")
        self.assertFalse(result["live_probe"]["performed"])
        self.assertEqual(b_calls, ["itasca_check_task_status"])

        result_err, _, m_calls_err = self._run_status_with_mocks(
            live_probe=True, bridge_fails=True, probe_raises_on_both=True
        )
        self.assertEqual(result_err["status"], "PASS")
        self.assertFalse(result_err["live_probe"]["performed"])
        self.assertIn("error", result_err["live_probe"])


class UnpinnedContractTests(unittest.TestCase):
    def test_default_command_is_unpinned_and_offline_works(self) -> None:
        from pfc_headless.runtime.itasca_mcp_execution import default_server_command
        self.assertEqual(default_server_command(), ["uvx", "itasca-mcp"])
        self.assertEqual(default_server_command(offline=True), ["uvx", "--offline", "itasca-mcp"])

    def _tool(self, name: str, required: list[str]) -> dict:
        return {"name": name, "inputSchema": {"type": "object", "required": required}}

    def test_unpinned_capability_mode_allows_new_extra_tool_but_blocks_calling_it(self) -> None:
        from pfc_headless.runtime.itasca_mcp_execution import (
            EXECUTION_TOOLS, ItascaMCPClient,
        )
        tools = [self._tool("itasca_browse_doc", ["software", "source"]),
                 self._tool("itasca_query_doc", ["software", "query"])]
        for name in sorted(EXECUTION_TOOLS):
            req = {"itasca_execute_task": ["entry_script", "description"],
                   "itasca_check_task_status": ["task_id"],
                   "itasca_interrupt_task": ["task_id"],
                   "itasca_execute_code": ["code"]}.get(name, [])
            tools.append(self._tool(name, req))
        tools.append(self._tool("itasca_future_tool", ["x"]))

        class StubTransport:
            command = ["uvx", "itasca-mcp"]
            def request(self, rid, method, params):
                if method == "tools/list":
                    return {"result": {"tools": tools}}
                raise AssertionError("tools/call must never reach unvalidated unknown tool")

        client = ItascaMCPClient(transport=StubTransport())
        discovery = client.validate_contract()
        self.assertTrue(discovery["validation"]["pass"])
        self.assertEqual(discovery["validation"]["contract_mode"], "capability_unpinned")
        self.assertIn("itasca_future_tool", discovery["validation"]["unknown_tools"])
        with self.assertRaises(ValueError):
            client._call_tool("itasca_future_tool", {"x": 1})

    def test_explicit_known_pin_still_enforces_frozen_fingerprint(self) -> None:
        from pfc_headless.runtime.itasca_mcp_execution import ItascaMCPClient

        class PinnedStubTransport:
            command = ["uvx", "itasca-mcp@0.11.8"]
            def request(self, rid, method, params):
                return {"result": {"tools": [{"name": "itasca_browse_doc", "inputSchema": {"required": ["software", "source"]}}]}}

        client = ItascaMCPClient(transport=PinnedStubTransport())
        with self.assertRaisesRegex(RuntimeError, "UPSTREAM_TOOL_CONTRACT_REJECTED"):
            client.validate_contract()


class BridgeHttpClientProtocolTests(unittest.TestCase):
    def test_real_http_roundtrip_and_evidence_compatibility(self) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from pfc_headless.mcp_evidence import extract_task_state
        from pfc_headless.runtime.bridge_http_client import (
            BridgeHttpClient, call_execution_tool_with_fallback, supports_client_task_id,
        )

        received: list[tuple[str, dict]] = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                if self.path == "/health":
                    body = {"status": "success", "version": "0.6.20", "runtime_mode": "console"}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(body).encode("utf-8"))
                else:
                    self.send_response(404); self.end_headers()
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                received.append((self.path, data))
                if self.path == "/execute_task":
                    resp = {"type": "result", "status": "pending", "message": "queued", "data": {"task_id": data.get("task_id") or "abc123"}}
                elif self.path == "/check_task_status":
                    resp = {"type": "result", "status": "completed", "message": "done", "data": {"output": "finished", "elapsed_time": 1.5}}
                elif self.path == "/execute_code":
                    resp = {"type": "execute_code_result", "status": "success", "message": "", "data": {"output": "PFC_RUNTIME_SNAPSHOT {\"cycle\": 3}\n"}}
                elif self.path == "/interrupt_task":
                    resp = {"status": "success", "message": "signal sent"}
                elif self.path == "/list_tasks":
                    resp = {"status": "success", "data": [{"task_id": "abc123"}], "pagination": {"total_count": 1}}
                else:
                    self.send_response(404); self.end_headers(); return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(resp).encode("utf-8"))

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = BridgeHttpClient(f"http://127.0.0.1:{server.server_address[1]}")

        h = client.health()
        self.assertEqual(h["version"], "0.6.20")
        self.assertTrue(supports_client_task_id(h["version"]))
        self.assertFalse(supports_client_task_id("0.6.19"))

        sub = client.execute_task("D:/run/entry.py", "desc", task_id="hl_det_1")
        self.assertEqual(sub["data"]["task_id"], "hl_det_1")
        task_body = [b for p, b in received if p == "/execute_task"][0]
        self.assertEqual(task_body["script_path"], "D:/run/entry.py")
        self.assertNotIn("entry_script", task_body)

        payload, transport = call_execution_tool_with_fallback(
            "itasca_check_task_status", {"task_id": "hl_det_1"}, bridge_client=client
        )
        self.assertEqual(transport, "bridge_http")
        self.assertTrue(payload["ok"])
        self.assertEqual(extract_task_state({"response": payload}), "completed")

        code_res = client.execute_code("print(1)")
        self.assertIn("PFC_RUNTIME_SNAPSHOT", code_res["data"]["output"])
        self.assertTrue(client.interrupt_task("hl_det_1")["data"]["interrupt_requested"])
        self.assertEqual(client.list_tasks()["data"]["total_count"], 1)


class ManualUpstreamCompatTests(unittest.TestCase):
    def test_real_0_12_browse_entries_normalize_without_category_duplication(self) -> None:
        from pfc_headless.script_compiler.manual import ingest_manual_docs
        payload = {
            "ok": True,
            "data": {
                "source": "commands", "action": "browse",
                "entries": [
                    {"category": "wall", "command": "wall servo", "version": "9.0",
                     "doc": {"syntax": "wall servo keyword ...", "keywords": [{"name": "force", "syntax": "force"}]}},
                    {"category": "ball", "command": "ball generate", "version": "9.0",
                     "doc": {"syntax": "ball generate ..."}},
                ],
                "summary": {"version": "9.0"},
            },
        }
        idx = ingest_manual_docs(payload)
        self.assertIn("wall servo", idx)
        self.assertIn("ball generate", idx)
        self.assertNotIn("wall wall servo", idx)
        self.assertIn("9.0", idx["wall servo"]["versions"])

        from pfc_headless.script_compiler.manual import _verify_manual
        rep = _verify_manual(["wall servo force 1"], [], payload, None, False)
        self.assertEqual(rep["checked"], ["wall servo"])
        self.assertEqual(rep["unverified"], [])

    def test_plan_manual_queries_from_config_patch_never_recompiles(self) -> None:
        from pfc_headless.script_compiler.manual import plan_manual_queries
        with mock.patch(
            "pfc_headless.script_compiler.compiler.compile_program_spec",
            side_effect=AssertionError("must not compile when config_patch is already available"),
        ):
            qs = plan_manual_queries({"config_patch": {"setup": ["wall servo force 1", "ball generate number 10"], "solve": ["model solve time 1"]}})
        paths = [q["arguments"]["path"] for q in qs]
        self.assertIn("wall servo", paths)
        self.assertIn("ball generate", paths)
        self.assertIn("model solve", paths)


class FeedbackExecutionPlanSourceTests(unittest.TestCase):
    def test_recommended_execution_plan_is_third_source_and_blocks_approval_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project, root = _make_project(tmp)
            _prepare_run(project, "orig_plan_run", build_triaxial_spec())

            new_spec = build_triaxial_spec()
            param_key = next(iter(new_spec["parameters"]))
            orig_val = new_spec["parameters"][param_key]
            new_spec["parameters"][param_key] = (
                orig_val * 2 if isinstance(orig_val, (int, float)) else orig_val
            )
            new_plan = build_execution_plan(new_spec)
            self.assertNotEqual(
                new_plan["plan_hash"], build_execution_plan(build_triaxial_spec())["plan_hash"]
            )

            _write_approved_feedback(
                root, "fb_plan_bad", "orig_plan_run",
                recommended_execution_plan=new_plan,
                review={"status": "APPROVED", "validated_plan_hash": "0" * 64},
            )
            with self.assertRaises(HeadlessError) as ctx:
                prepare_feedback_run(project, "fb_plan_bad", run_id="bad_plan_run")
            self.assertIn("FEEDBACK_PLAN_CHANGED_AFTER_APPROVAL", str(ctx.exception))
            self.assertFalse((project.root / "runs" / "bad_plan_run").exists())

            _write_approved_feedback(
                root, "fb_plan_good", "orig_plan_run",
                recommended_execution_plan=new_plan,
                review={"status": "APPROVED", "validated_plan_hash": new_plan["plan_hash"]},
            )
            with mock.patch(
                "pfc_headless.feedback.build_execution_plan",
                side_effect=AssertionError("execution plan source must not recompile"),
            ) as compile_spy:
                created = prepare_feedback_run(
                    project, "fb_plan_good", run_id="good_plan_run"
                )
            self.assertEqual(compile_spy.call_count, 0)
            manifest = json.loads(
                (project.run_root("good_plan_run") / "input" / "build_manifest.json")
                .read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["plan_hash"], new_plan["plan_hash"])
            cfg = json.loads(Path(created["config_path"]).read_text(encoding="utf-8"))
            self.assertEqual(cfg["setup"], new_plan["compiled"]["config_patch"]["setup"])
            self.assertEqual(
                project.get_run("good_plan_run")["build_provenance"]["plan_hash"],
                new_plan["plan_hash"],
            )


class ExecutionFallbackTests(unittest.TestCase):
    def test_connection_failure_falls_back_to_mcp_once(self) -> None:
        from pfc_headless.runtime.bridge_http_client import call_execution_tool_with_fallback

        bridge = mock.Mock()
        bridge.call_tool.side_effect = ConnectionError("bridge down")
        mcp = mock.Mock(return_value={"ok": True, "data": {"task_status": "running"}})
        payload, transport = call_execution_tool_with_fallback(
            "itasca_check_task_status",
            {"task_id": "t1"},
            bridge_client=bridge,
            mcp_caller=mcp,
        )
        self.assertEqual(transport, "mcp_stdio")
        self.assertEqual(bridge.call_tool.call_count, 1)
        self.assertEqual(mcp.call_count, 1)
        self.assertTrue(payload["ok"])

    def test_business_error_is_not_replayed_on_mcp(self) -> None:
        from pfc_headless.runtime.bridge_http_client import call_execution_tool_with_fallback
        from pfc_headless.runtime.itasca_mcp_execution import UpstreamToolError

        bridge = mock.Mock()
        bridge.call_tool.side_effect = UpstreamToolError(
            "itasca_check_task_status", "TASK_NOT_FOUND", "unknown task"
        )
        mcp = mock.Mock()
        with self.assertRaises(UpstreamToolError):
            call_execution_tool_with_fallback(
                "itasca_check_task_status",
                {"task_id": "t1"},
                bridge_client=bridge,
                mcp_caller=mcp,
            )
        self.assertEqual(bridge.call_tool.call_count, 1)
        self.assertEqual(mcp.call_count, 0)
class PublicGatewayPrepareEntryTests(unittest.TestCase):
    """Public gateway tools/call entry for hl_prepare_run build_spec_file."""

    BASE_ARGS = {
        "task_id": "t-seam-entry",
        "state_dir": "state",
        "project_id": "p1",
        "project": "proj",
        "case_id": 0,
        "run_id": "r1",
        "instance_id": "pfc3d_9001",
        "authorization_credential": "cred.json",
    }

    def test_public_entry_rejects_conflicting_and_oversize_spec_before_action(self) -> None:
        import pfc_gateway

        gateway = pfc_gateway.Gateway()
        with mock.patch.object(gateway, "_run_formal_operation") as formal:
            conflict = gateway.call_tool("hl_prepare_run", {
                **self.BASE_ARGS,
                "build_spec": {"plan_id": "x"},
                "build_spec_file": "plan.json",
            })
            self.assertEqual(conflict["status"], "FAIL")
            self.assertEqual(
                conflict["result"]["error"],
                "MUTUALLY_EXCLUSIVE_ARGUMENTS:build_spec,build_spec_file",
            )
            oversized = gateway.call_tool("hl_prepare_run", {
                **self.BASE_ARGS,
                "build_spec": {"payload": "x" * pfc_gateway.MAX_INLINE_BUILD_SPEC_CHARS},
            })
            self.assertEqual(oversized["status"], "FAIL")
            self.assertIn("BUILD_SPEC_INLINE_TOO_LARGE", oversized["result"]["error"])
            formal.assert_not_called()

    def test_public_entry_rejects_spec_file_outside_project_before_action(self) -> None:
        import pfc_gateway

        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "project"
            project.mkdir()
            outside = Path(td) / "outside.json"
            outside.write_text("{}", encoding="utf-8")
            gateway = pfc_gateway.Gateway()
            with mock.patch.object(gateway, "_run_formal_operation") as formal:
                for candidate in (str(outside), "../outside.json"):
                    result = gateway.call_tool("hl_prepare_run", {
                        **self.BASE_ARGS,
                        "project": str(project),
                        "build_spec_file": candidate,
                    })
                    self.assertEqual(result["status"], "FAIL")
                    self.assertIn("BUILD_SPEC_FILE_OUTSIDE_PROJECT", result["result"]["error"])
                formal.assert_not_called()

    def test_public_entry_passes_in_project_plan_file_to_formal_action(self) -> None:
        import pfc_gateway

        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "project"
            project.mkdir()
            plan_file = project / "plan.json"
            plan = build_execution_plan(build_triaxial_spec())
            plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

            gateway = pfc_gateway.Gateway()
            captured: dict[str, object] = {}

            def fake_hl(command, args, mapping):
                captured["command"] = command
                captured["args"] = dict(args)
                captured["mapping"] = dict(mapping)
                return {"status": "PASS"}

            with mock.patch.object(
                gateway, "_run_formal_operation",
                side_effect=lambda args, **kw: kw["action"](),
            ), mock.patch.object(gateway, "_hl", side_effect=fake_hl):
                result = gateway.call_tool("hl_prepare_run", {
                    **self.BASE_ARGS,
                    "project": str(project),
                    "build_spec_file": str(plan_file),
                })
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(captured["command"], "prepare")
            self.assertEqual(captured["args"]["build_spec_file"], str(plan_file))
            self.assertIsNone(captured["args"].get("build_spec"))
            self.assertEqual(captured["mapping"]["build_spec_file"], "--build-spec-file")


if __name__ == "__main__":
    unittest.main()
