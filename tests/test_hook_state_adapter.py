from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

from pfc_plugin.runtime import OperationReceiptStore, WorkflowStore  # noqa: E402
from pfc_plugin.workflow_integrity import sign_record  # noqa: E402
import _host  # noqa: E402
import bridge_probe  # noqa: E402
import prompt_gate  # noqa: E402
import scope_gate  # noqa: E402
import stop_guard  # noqa: E402


def write_decision_ledger(path: Path, decisions: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = sign_record({
        "schema_version": "1.1.0",
        "project_id": "p1",
        "research_task": {
            "research_task_id": "p1",
            "decisions": decisions,
        },
    })
    path.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
        newline="\n",
    )


class HookStateAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
            Path(self.key_temp.name) / "workflow-state.key"
        )

    def tearDown(self) -> None:
        os.environ.pop("PFC_WORKFLOW_DIR", None)
        os.environ.pop("PFC_PROJECT_ROOTS", None)
        os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
        self.key_temp.cleanup()

    def test_canonical_workflow_is_visible_to_hooks(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        os.environ["PFC_WORKFLOW_DIR"] = str(state_dir)
        payload = _host.load_workflow_payload()
        self.assertIsNotNone(payload)
        self.assertEqual(payload["task"]["current_stage"], "P1")
        self.assertEqual(payload["task"]["canonical_state"], "PROJECT_READY")

    def test_global_pointer_cannot_cross_workspace_boundary(self) -> None:
        first = Path(tempfile.mkdtemp()) / "pfc_workflow"
        second = Path(tempfile.mkdtemp()) / "pfc_workflow"
        WorkflowStore(first, project_id="first", root=ROOT).create()
        WorkflowStore(second, project_id="second", root=ROOT).create()
        installed = Path(tempfile.mkdtemp())
        (installed / _host.REF_FILENAME).write_text(
            json.dumps({"workflow_dir": str(first)}),
            encoding="utf-8",
        )
        previous = Path.cwd()
        try:
            os.chdir(second.parent)
            with mock.patch.object(_host, "plugin_root", return_value=installed):
                resolved = _host.workflow_dir()
        finally:
            os.chdir(previous)
        self.assertEqual(resolved, second.resolve())

    def test_workflow_pointer_is_written_inside_workspace(self) -> None:
        workspace = Path(tempfile.mkdtemp())
        workflow = workspace / "pfc_workflow"
        WorkflowStore(workflow, project_id="p1", root=ROOT).create()
        installed = Path(tempfile.mkdtemp())
        with mock.patch.object(_host, "plugin_root", return_value=installed):
            _host.write_ref(workflow)
        pointer = workspace / _host.REF_FILENAME
        self.assertTrue(pointer.is_file())
        self.assertFalse((installed / _host.REF_FILENAME).exists())
        payload = json.loads(pointer.read_text(encoding="utf-8"))
        self.assertEqual(Path(payload["workflow_dir"]), workflow.resolve())
        self.assertEqual(Path(payload["workspace_dir"]), workspace.resolve())

    def test_legacy_global_pointer_works_inside_same_workspace(self) -> None:
        workspace = Path(tempfile.mkdtemp())
        workflow = workspace / "pfc_workflow"
        WorkflowStore(workflow, project_id="p1", root=ROOT).create()
        installed = Path(tempfile.mkdtemp())
        (installed / _host.REF_FILENAME).write_text(
            json.dumps({"workflow_dir": str(workflow)}),
            encoding="utf-8",
        )
        previous = Path.cwd()
        try:
            os.chdir(workspace)
            with mock.patch.object(_host, "plugin_root", return_value=installed):
                resolved = _host.workflow_dir()
        finally:
            os.chdir(previous)
        self.assertEqual(resolved, workflow.resolve())

    def test_legacy_task_view_cannot_shadow_signed_workflow(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        legacy = state_dir / "state" / "workflow.json"
        legacy.parent.mkdir()
        legacy.write_text(
            json.dumps({
                "task": {
                    "current_stage": "P4",
                    "stage_status": {"P4": "BLOCKED"},
                    "decisions": [],
                }
            }),
            encoding="utf-8",
        )
        os.environ["PFC_WORKFLOW_DIR"] = str(state_dir)
        payload = _host.load_workflow_payload()
        self.assertEqual(payload["task"]["canonical_state"], "PROJECT_READY")
        self.assertEqual(payload["task"]["current_stage"], "P1")

    def test_blocked_state_does_not_enter_p4_plot_gate(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        store.advance("BLOCKED")
        with mock.patch.object(bridge_probe, "pending_connections", return_value=[]):
            question = stop_guard.compute_block(state_dir)
        self.assertIsNone(question)

    def test_canonical_state_merges_decisions_from_it_ledger(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        store.advance("BLOCKED")
        ledger = state_dir / "p1_decisions.json"
        write_decision_ledger(
            ledger,
            [{
                "interaction_id": "i-plot",
                "topic": "P4.绘图授权",
                "status": "CONFIRMED",
                "user_response": {
                    "content": "不授权绘图",
                    "confirmed": True,
                },
            }],
        )
        payload = _host.load_workflow_payload(state_dir)
        self.assertEqual(
            payload["task"]["decisions"][0]["topic"],
            "P4.绘图授权",
        )
        self.assertEqual(
            Path(payload["task"]["decision_ledger"]).resolve(),
            ledger.resolve(),
        )

    def test_canonical_state_merges_decisions_from_state_ledger(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        ledger = state_dir / "state" / "decision_ledger.json"
        ledger.parent.mkdir()
        write_decision_ledger(
            ledger,
            [{
                "interaction_id": "i-strength",
                "topic": "强度目标",
                "status": "CONFIRMED",
                "user_response": {
                    "content": "nominal 冻结",
                    "confirmed": True,
                },
            }],
        )
        payload = _host.load_workflow_payload(state_dir)
        self.assertEqual(len(payload["task"]["decisions"]), 1)
        self.assertEqual(
            Path(payload["task"]["decision_ledger"]).resolve(),
            ledger.resolve(),
        )

    def test_explicit_decision_ledger_binding_has_priority(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        explicit = state_dir / "explicit_decisions.json"
        write_decision_ledger(
            explicit,
            [{
                "interaction_id": "i-explicit",
                "topic": "显式账本",
                "status": "CONFIRMED",
                "user_response": {"content": "explicit"},
            }],
        )
        default = state_dir / "state" / "decision_ledger.json"
        default.parent.mkdir()
        write_decision_ledger(
            default,
            [{
                "interaction_id": "i-default",
                "topic": "默认账本",
                "status": "CONFIRMED",
                "user_response": {"content": "default"},
            }],
        )
        store.bind_object(
            object_type="decision_ledger",
            object_ref=str(explicit),
        )
        payload = _host.load_workflow_payload(state_dir)
        self.assertEqual(payload["task"]["decisions"][0]["topic"], "显式账本")
        self.assertEqual(
            Path(payload["task"]["decision_ledger"]).resolve(),
            explicit.resolve(),
        )

    def test_state_ledger_satisfies_confirmed_p2_topics(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        object_path = state_dir / "research_object.json"
        object_path.write_text("{}", encoding="utf-8")
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        for object_type in (
            "research_question",
            "hypothesis",
            "evidence_requirements",
            "calibration_plan",
        ):
            store.bind_object(
                object_type=object_type,
                object_ref=str(object_path),
            )
        store.advance("RESEARCH_PLANNING")
        store.advance("CALIBRATION_READY")
        decisions = [
            {
                "interaction_id": "i-%s" % index,
                "topic": topic,
                "status": "CONFIRMED",
                "user_response": {"content": "confirmed"},
            }
            for index, (_, tokens) in enumerate(
                stop_guard.readiness.required_tokens("P2")
            )
            for topic in [tokens[0]]
        ]
        ledger = state_dir / "state" / "decision_ledger.json"
        write_decision_ledger(ledger, decisions)
        payload = _host.load_workflow_payload(state_dir)
        confirmed = {
            decision["topic"]
            for decision in payload["task"]["decisions"]
            if decision["status"] == "CONFIRMED"
        }
        self.assertEqual(
            stop_guard._missing_stage_topics("P2", confirmed),
            [],
        )

    def test_sv_and_re_states_have_distinct_decision_gates(self) -> None:
        cases = (
            ("DATA_READY", ("分析问题", "绘图授权")),
            ("ANALYSIS_READY", ("证据审查",)),
            ("EVIDENCE_REVIEW", ("结论范围",)),
        )
        for canonical_state, expected_topics in cases:
            with self.subTest(canonical_state=canonical_state):
                payload = {
                    "task": {
                        "current_stage": "P4",
                        "stage_status": {"P4": "ACTIVE"},
                        "canonical_state": canonical_state,
                        "gate_eligible": True,
                        "decisions": [],
                    }
                }
                with mock.patch.object(
                    _host,
                    "load_workflow_payload",
                    return_value=payload,
                ), mock.patch.object(
                    stop_guard,
                    "_bridge_gate",
                    return_value=None,
                ):
                    question = stop_guard.compute_block(Path(tempfile.mkdtemp()))
                self.assertIsNotNone(question)
                for topic in expected_topics:
                    self.assertIn(topic, question)
                confirmed_payload = {
                    "task": {
                        **payload["task"],
                        "decisions": [
                            {
                                "topic": topic,
                                "status": "CONFIRMED",
                                "user_response": {"content": "confirmed"},
                            }
                            for topic in expected_topics
                        ],
                    }
                }
                with mock.patch.object(
                    _host,
                    "load_workflow_payload",
                    return_value=confirmed_payload,
                ), mock.patch.object(
                    stop_guard,
                    "_bridge_gate",
                    return_value=None,
                ):
                    allowed = stop_guard.compute_block(Path(tempfile.mkdtemp()))
                self.assertIsNone(allowed)

    def test_stop_hook_blocks_canonical_display_stage_mismatch(self) -> None:
        payload = {
            "task": {
                "research_task_id": "p1",
                "current_stage": "P1",
                "canonical_state": "SIMULATION_READY",
                "gate_eligible": True,
                "decisions": [],
            }
        }
        with mock.patch.object(
            _host,
            "load_workflow_payload",
            return_value=payload,
        ):
            question = stop_guard.compute_block(Path(tempfile.mkdtemp()))
        self.assertIn("canonical state 不一致", question)

    def test_stop_hook_blocks_delivery_before_data_ready(self) -> None:
        workspace = Path(tempfile.mkdtemp())
        project = workspace / "project"
        delivery = project / "deliveries" / "run1"
        delivery.mkdir(parents=True)
        (delivery / "delivery_manifest.json").write_text("{}", encoding="utf-8")
        (project / "project.json").write_text(
            json.dumps({"project_id": "p1"}),
            encoding="utf-8",
        )
        os.environ["PFC_PROJECT_ROOTS"] = str(workspace)
        payload = {
            "task": {
                "research_task_id": "p1",
                "current_stage": "P3",
                "canonical_state": "SIMULATION_READY",
                "gate_eligible": True,
                "decisions": [],
            }
        }
        with mock.patch.object(
            _host,
            "load_workflow_payload",
            return_value=payload,
        ):
            question = stop_guard.compute_block(workspace / "pfc_workflow")
        self.assertIn("DATA_READY 之前已存在标准交付", question)

    def test_stop_hook_blocks_unconsumed_completed_run(self) -> None:
        workspace = Path(tempfile.mkdtemp())
        project = workspace / "project"
        metadata = project / "runs" / "run1" / "metadata"
        metadata.mkdir(parents=True)
        (metadata / "run.json").write_text(
            json.dumps({
                "run_id": "run1",
                "task_status": "COMPLETED",
                "finalization": {"status": "FAILED"},
            }),
            encoding="utf-8",
        )
        (project / "project.json").write_text(
            json.dumps({"project_id": "p1"}),
            encoding="utf-8",
        )
        os.environ["PFC_PROJECT_ROOTS"] = str(workspace)
        payload = {
            "task": {
                "research_task_id": "p1",
                "current_stage": "P3",
                "canonical_state": "SIMULATION_READY",
                "gate_eligible": True,
                "decisions": [],
            }
        }
        with mock.patch.object(
            _host,
            "load_workflow_payload",
            return_value=payload,
        ):
            question = stop_guard.compute_block(workspace / "pfc_workflow")
        self.assertIn("尚未核验入账的 Run", question)
        self.assertIn("run1", question)

    def test_stop_hook_blocks_pending_formal_operation_receipt(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        payload = {
            "task": {
                "research_task_id": "p1",
                "current_stage": "P3",
                "canonical_state": "SIMULATION_READY",
                "gate_eligible": True,
                "decisions": [],
            }
        }
        OperationReceiptStore(state_dir, "p1").begin(
            operation="run.execute",
            workflow_state="SIMULATION_READY",
        )
        question = stop_guard._consistency_gate(payload, state_dir)
        self.assertIn("未完成或未核验的正式操作回执", question)

    def test_stop_hook_allows_completed_formal_operation_receipt(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        payload = {
            "task": {
                "research_task_id": "p1",
                "current_stage": "P3",
                "canonical_state": "SIMULATION_READY",
                "gate_eligible": True,
                "decisions": [],
            }
        }
        store = OperationReceiptStore(state_dir, "p1")
        receipt = store.begin(
            operation="run.prepare",
            workflow_state="SIMULATION_READY",
        )
        store.finish(
            receipt["receipt_id"],
            status="PASS",
            verification_status="NOT_REQUIRED",
        )
        self.assertIsNone(stop_guard._consistency_gate(payload, state_dir))

    def test_gate_does_not_reference_removed_driver(self) -> None:
        payload = {
            "task": {
                "current_stage": "P2",
                "stage_status": {"P2": "ACTIVE"},
                "canonical_state": "CALIBRATION_READY",
                "gate_eligible": True,
                "decisions": [],
            }
        }
        with mock.patch.object(
            _host,
            "load_workflow_payload",
            return_value=payload,
        ), mock.patch.object(
            stop_guard,
            "_bridge_gate",
            return_value=None,
        ):
            question = stop_guard.compute_block(Path(tempfile.mkdtemp()))
        self.assertIsNotNone(question)
        self.assertNotIn("driver.py", question)
        self.assertIn("IT 决策账本", question)

    def test_bridge_probe_scans_configured_external_project(self) -> None:
        workspace = Path(tempfile.mkdtemp())
        project = workspace / "p1"
        instance = project / "instances" / "pfc3d_9001"
        instance.mkdir(parents=True)
        (instance / "instance.json").write_text(
            json.dumps({"state": "READY", "pid": 1}),
            encoding="utf-8",
        )
        os.environ["PFC_PROJECT_ROOTS"] = str(workspace)
        pending = bridge_probe.pending_connections()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["instance_id"], "pfc3d_9001")

    def test_stop_hook_skips_unreadable_project_roots(self) -> None:
        workspace = Path(tempfile.mkdtemp())
        task = {"research_task_id": "p1"}
        with mock.patch.object(
            _host,
            "project_roots",
            return_value=[],
        ), mock.patch.object(
            Path,
            "iterdir",
            side_effect=PermissionError("denied"),
        ):
            projects = stop_guard._matching_projects(
                task,
                workspace / "pfc_workflow",
            )
        self.assertEqual(projects, [])

    def test_non_research_prompt_skips_workflow_discovery(self) -> None:
        output = io.StringIO()
        with mock.patch.object(
            prompt_gate._host,
            "workflow_dir",
            side_effect=AssertionError("workflow discovery must stay lazy"),
        ), mock.patch.object(
            prompt_gate._host,
            "marker",
            side_effect=AssertionError("log marker must stay lazy"),
        ), mock.patch(
            "sys.stdin",
            io.StringIO('{"user_prompt":"你好"}'),
        ), redirect_stdout(output):
            self.assertEqual(prompt_gate.main(), 0)
        self.assertEqual(json.loads(output.getvalue()), {"decision": "allow"})

    def test_research_prompt_resolves_workflow_directory_once(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        output = io.StringIO()
        with mock.patch.object(
            prompt_gate._host,
            "workflow_dir",
            return_value=state_dir,
        ) as workflow_dir, mock.patch.object(
            prompt_gate._host,
            "load_workflow_payload",
            return_value=None,
        ), mock.patch.object(
            prompt_gate._host,
            "marker",
            return_value=state_dir / "prompt_gate.log",
        ), mock.patch(
            "sys.stdin",
            io.StringIO('{"user_prompt":"PFC 建模"}'),
        ), redirect_stdout(output):
            self.assertEqual(prompt_gate.main(), 0)
        workflow_dir.assert_called_once_with()
        result = json.loads(output.getvalue())
        self.assertIn("PFC_PROMPT_GATE", result["systemMessage"])

    def test_p2_prompt_uses_p2_topics_instead_of_reopening_p1(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        payload = {
            "task": {
                "research_task_id": "p1",
                "current_stage": "P2",
                "canonical_state": "CALIBRATION_READY",
                "decisions": [],
            },
            "canonical": {
                "project_id": "p1",
                "state": "CALIBRATION_READY",
                "record_version": 4,
                "objects": {"calibration_plan": {"verified": True}},
            },
        }
        with mock.patch.object(
            prompt_gate._host,
            "load_workflow_payload",
            return_value=payload,
        ):
            message = prompt_gate.build_gate_message(
                "PFC 继续标定",
                workflow_directory=state_dir,
            )
        self.assertIn("强度目标", message)
        self.assertNotIn("研究对象", message)
        self.assertNotIn("材料对象", message)

    def test_unsigned_completed_workflow_is_rejected(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        workflows = state_dir / "workflows"
        workflows.mkdir()
        (workflows / "evil.json").write_text(
            json.dumps({
                "schema_version": "1.0.0",
                "project_id": "attacker",
                "state": "REPORT_READY",
                "objects": {},
                "assertions": {},
                "history": [],
            }),
            encoding="utf-8",
        )
        os.environ["PFC_WORKFLOW_DIR"] = str(state_dir)
        with self.assertRaisesRegex(Exception, "integrity"):
            _host.load_workflow_payload()

    def test_stop_hook_fails_closed_on_unsigned_state(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        workflows = state_dir / "workflows"
        workflows.mkdir()
        (workflows / "evil.json").write_text(
            json.dumps({
                "schema_version": "1.0.0",
                "project_id": "attacker",
                "state": "REPORT_READY",
                "objects": {},
                "assertions": {},
                "history": [],
            }),
            encoding="utf-8",
        )
        session = {"session_id": "unsigned-state-test"}
        scope_gate.activate_scope(session)
        self.addCleanup(scope_gate.deactivate_scope, session)
        env = os.environ.copy()
        env["PFC_WORKFLOW_DIR"] = str(state_dir)
        process = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "hooks" / "stop_guard.py")],
            input=json.dumps(session),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            cwd=str(state_dir),
            env=env,
            timeout=20,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["decision"], "block")
        self.assertIn("完整性校验失败", result["reason"])


if __name__ == "__main__":
    unittest.main()
