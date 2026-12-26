from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pfc_gateway  # noqa: E402
from pfc_plugin import stage_policy  # noqa: E402
from pfc_plugin.decision_ledger import DecisionLedgerStore  # noqa: E402
from pfc_plugin.runtime import OperationReceiptStore, WorkflowStore, file_sha256  # noqa: E402
from pfc_plugin.verification_service import VerificationService  # noqa: E402


def _confirm_decision(state_dir: Path, topic: str) -> None:
    ledger = DecisionLedgerStore(state_dir, "p1")
    proposed = ledger.propose(topic=topic, question="test question", options=["ok"])
    ledger.answer(
        interaction_id=proposed["decision"]["interaction_id"],
        response="ok",
        decision_status="CONFIRMED",
    )


@contextmanager
def isolated_environment(temp: str, key_name: str = "workflow.key"):
    keys = {
        "PFC_WORKFLOW_INTEGRITY_KEY_FILE": str(Path(temp) / key_name),
        "PFC_WORKFLOW_DIR": "",
        "PFC_PROJECT_ROOTS": str(Path(temp) / "project_roots"),
        "CODEBUDDY_PROJECT_DIR": "",
        "CLAUDE_PROJECT_DIR": "",
        "CODEX_PROJECT_DIR": "",
        "WORKSPACE": "",
        "CD": str(Path(temp) / "cwd"),
    }
    with mock.patch.dict(os.environ, keys, clear=False):
        yield


def _bind_all(store: WorkflowStore, path: Path, names: tuple[str, ...]) -> None:
    for name in names:
        store.bind_object(object_type=name, object_ref=str(path))


def _workflow_to_simulation_ready(state_dir: Path, project_id: str, root: Path) -> Path:
    sample = root / "sample_input.json"
    sample.write_text('{"ok": true}\n', encoding="utf-8")
    store = WorkflowStore(state_dir, project_id=project_id, root=ROOT)
    store.create()
    _bind_all(store, sample, ("research_question", "hypothesis", "evidence_requirements"))
    store.advance("RESEARCH_PLANNING")
    _bind_all(store, sample, ("calibration_plan",))
    store.advance("CALIBRATION_READY")
    for name in ("model", "parameter_set", "run_config"):
        store.bind_object(
            object_type=name,
            object_ref=str(sample),
            project_path=str(root),
        )
    store.advance("SIMULATION_READY")
    return sample


def _reach_data_ready(state_dir: Path, project_id: str, root: Path) -> Path:
    """Create a real signed DATA_READY workflow from a minimal formal run."""
    project = root / "project"
    delivery = project / "deliveries" / "run1"
    delivery.mkdir(parents=True, exist_ok=True)
    (delivery / "metadata.json").write_text(
        json.dumps({"run_id": "run1", "validation_status": "PASS"}),
        encoding="utf-8",
    )
    (delivery / "delivery_manifest.json").write_text(
        json.dumps({"status": "PASS"}),
        encoding="utf-8",
    )
    run_metadata = project / "runs" / "run1" / "metadata"
    run_metadata.mkdir(parents=True)
    run_record = run_metadata / "run.json"
    run_record.write_text(json.dumps({
        "run_id": "run1",
        "mcp_task_id": "task1",
        "execution_nonce": "exec1",
        "task_status": "COMPLETED",
        "output_path": "deliveries/run1",
        "finalization": {"status": "VALIDATED"},
    }), encoding="utf-8")
    audit = project / "audit"
    audit.mkdir(parents=True)
    (audit / "execution_authorization.jsonl").write_text(
        json.dumps({
            "event": "EXECUTION_AUTHORIZATION_CONSUMED",
            "nonce": "exec1",
            "authorization_id": "auth1",
            "operation": "run.execute",
        }) + "\n" + json.dumps({
            "event": "EXECUTION_OPERATION_COMPLETED",
            "credential_nonce": "exec1",
            "authorization_id": "auth1",
            "run_id": "run1",
            "operation": "run.execute",
        }) + "\n",
        encoding="utf-8",
    )
    store = WorkflowStore(state_dir, project_id=project_id, root=ROOT)
    store.create()
    _bind_all(store, run_record, ("research_question", "hypothesis", "evidence_requirements"))
    store.advance("RESEARCH_PLANNING")
    _bind_all(store, run_record, ("calibration_plan",))
    store.advance("CALIBRATION_READY")
    for name in ("model", "parameter_set", "run_config"):
        store.bind_object(
            object_type=name,
            object_ref=str(run_record),
            project_path=str(project),
        )
    store.advance("SIMULATION_READY")
    with mock.patch(
        "pfc_plugin.verification_service._verify_delivery",
        return_value={"status": "PASS", "checks": {"contract": True}},
    ):
        result = VerificationService(state_dir, project_id).verify_run_data(
            project=project,
            run_id="run1",
            delivery=delivery,
        )
    assert result["state"] == "DATA_READY"
    return project


class ExperimentResumeTests(unittest.TestCase):
    def _base(self) -> dict:
        return {"state_dir": str(self.state_dir), "project_id": "p1"}

    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        self.env_key = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
        self.previous_key = os.environ.get(self.env_key)
        os.environ[self.env_key] = str(Path(self.key_temp.name) / "state.key")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "workflow"

    def tearDown(self) -> None:
        if self.previous_key is None:
            os.environ.pop(self.env_key, None)
        else:
            os.environ[self.env_key] = self.previous_key
        self.temp.cleanup()
        self.key_temp.cleanup()

    def test_resume_after_pre_submit_failure_keeps_reason_and_valid_result(self) -> None:
        _workflow_to_simulation_ready(self.state_dir, "p1", self.root)
        receipts = OperationReceiptStore(self.state_dir, "p1")
        run_dir = self.root / "runs" / "run-r1"
        run_dir.mkdir(parents=True)
        prepare = receipts.begin(
            operation="run.prepare",
            workflow_state="SIMULATION_READY",
            arguments={"project": str(self.root), "run_id": "run-r1"},
        )
        receipts.finish(
            prepare["receipt_id"],
            status="PASS",
            output_refs=[str(run_dir)],
            verification_status="NOT_REQUIRED",
        )
        execute = receipts.begin(
            operation="run.execute",
            workflow_state="SIMULATION_READY",
            arguments={"project": str(self.root), "run_id": "run-r1"},
        )
        receipts.finish(
            execute["receipt_id"],
            status="FAIL",
            verification_status="FAILED",
            error="MCP server closed stdout",
        )

        gateway = pfc_gateway.Gateway()
        status = gateway.workflow_status({**self._base(), "view": "full"})
        packet = status["resume_packet"]
        self.assertEqual(packet["project_id"], "p1")
        self.assertEqual(packet["status"], "READY_FOR_P3_OPERATION")
        self.assertEqual(packet["last_attempt"]["operation"], "run.execute")
        self.assertEqual(packet["last_attempt"]["status"], "FAIL")
        self.assertIn("MCP server closed stdout", packet["failure_reason"])
        self.assertEqual(packet["last_valid_result"]["operation"], "run.prepare")
        self.assertEqual(packet["last_valid_result"]["status"], "SUCCEEDED")
        self.assertEqual(packet["last_valid_result"]["output_refs"], [str(run_dir)])
        self.assertEqual(packet["next_action"], "prepare_operation_permit")
        self.assertEqual(
            packet["next_tool_calls"],
            ["workflow_decide", "execution_credential_issue"],
        )
        self.assertIn("本实验", packet["next_action_detail"])
        self.assertIn("MCP server closed stdout", packet["next_action_detail"])
        self.assertIn(
            "resubmit_the_failed_operation_without_new_authorization",
            packet["must_not"],
        )
        self.assertIn("reuse_consumed_operation_permit", packet["must_not"])
        self.assertEqual(packet["scientific_status"], "NOT_VERIFIED")
        self.assertNotEqual(packet["status"], "COMPLETE")

        # Reopen in a fresh process: only signed disk state is read.
        env = os.environ.copy()
        script = (
            "import json,sys; sys.path.insert(0, %r); import pfc_gateway; "
            "print(json.dumps(pfc_gateway.Gateway().workflow_status(%r), ensure_ascii=False))"
            % (str(ROOT / "scripts"), self._base())
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"workflow_status subprocess failed:\n{completed.stderr}",
        )
        reopened = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(
            reopened["resume_packet"]["failure_reason"],
            packet["failure_reason"],
        )
        self.assertEqual(
            reopened["resume_packet"]["last_valid_result"]["receipt_id"],
            packet["last_valid_result"]["receipt_id"],
        )

    def test_old_failure_does_not_override_later_success(self) -> None:
        _workflow_to_simulation_ready(self.state_dir, "p1", self.root)
        receipts = OperationReceiptStore(self.state_dir, "p1")
        failed = receipts.begin(
            operation="run.execute",
            workflow_state="SIMULATION_READY",
            arguments={"project": str(self.root), "run_id": "run-1"},
        )
        receipts.finish(
            failed["receipt_id"],
            status="FAIL",
            verification_status="FAILED",
            error="OLD_TRANSPORT_FAILURE",
        )
        succeeded = receipts.begin(
            operation="run.execute",
            workflow_state="SIMULATION_READY",
            arguments={"project": str(self.root), "run_id": "run-1"},
        )
        receipts.finish(
            succeeded["receipt_id"],
            status="PASS",
            output_refs=[str(self.root / "deliveries" / "run-1")],
        )
        packet = pfc_gateway.Gateway().workflow_status(self._base())[
            "resume_packet"
        ]
        self.assertEqual(packet["last_attempt"]["status"], "SUCCEEDED")
        self.assertIsNone(packet["failure_reason"])
        self.assertNotIn("OLD_TRANSPORT_FAILURE", json.dumps(packet))
        self.assertNotIn(
            "resubmit_the_failed_operation_without_new_authorization",
            packet["must_not"],
        )
        self.assertEqual(
            packet["last_valid_result"]["receipt_id"],
            succeeded["receipt_id"],
        )

    def test_unknown_or_pending_operation_prefers_reconcile(self) -> None:
        _workflow_to_simulation_ready(self.state_dir, "p1", self.root)
        receipts = OperationReceiptStore(self.state_dir, "p1")
        pending = receipts.begin(
            operation="run.execute",
            workflow_state="SIMULATION_READY",
            arguments={"project": str(self.root), "run_id": "run-1"},
        )
        receipts.finish(
            pending["receipt_id"],
            status="PARTIAL",
            verification_status="UNKNOWN_OUTCOME",
            error="connection lost after submit",
        )
        packet = pfc_gateway.Gateway().workflow_status(self._base())[
            "resume_packet"
        ]
        self.assertEqual(packet["status"], "PENDING_OPERATION")
        self.assertEqual(packet["next_action"], "reconcile_operation")
        self.assertEqual(
            packet["next_tool_calls"],
            ["hl_run_status", "workflow_reconcile"],
        )
        self.assertIn("resubmit_an_unreconciled_operation", packet["must_not"])
        self.assertIn("submit_a_duplicate_operation", packet["must_not"])
        self.assertFalse(packet["operation_permit_required"])

    def test_postprocessing_interruption_resumes_without_resolving(self) -> None:
        _reach_data_ready(self.state_dir, "p1", self.root)
        for topic in ("分析问题", "绘图授权"):
            _confirm_decision(self.state_dir, topic)
        WorkflowStore(self.state_dir, project_id="p1", root=ROOT).advance(
            "RECOVERY_REQUIRED"
        )
        env = os.environ.copy()
        script = (
            "import json,sys; sys.path.insert(0, %r); import pfc_gateway; "
            "print(json.dumps(pfc_gateway.Gateway().workflow_status(%r), ensure_ascii=False))"
            % (str(ROOT / "scripts"), self._base())
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"workflow_status subprocess failed:\n{completed.stderr}",
        )
        status = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(status["workflow"]["state"], "RECOVERY_REQUIRED")
        packet = status["resume_packet"]
        self.assertEqual(packet["status"], "POST_PROCESSING_READY")
        self.assertEqual(packet["target_state"], "ANALYSIS_READY")
        self.assertEqual(packet["next_action"], "sv_analyze")
        self.assertEqual(packet["next_tool_calls"], ["sv_analyze"])
        self.assertFalse(packet["operation_permit_required"])
        self.assertIn("resubmit_solve_when_trusted_data_exists", packet["must_not"])
        self.assertNotIn("hl_execute_run", packet["next_tool_calls"])
        self.assertIn("不重新求解", packet["next_action_detail"])

    def test_recovery_state_continues_postprocessing_without_solve(self) -> None:
        project = _reach_data_ready(self.state_dir, "p1", self.root)
        store = WorkflowStore(self.state_dir, project_id="p1", root=ROOT)
        store.advance("RECOVERY_REQUIRED")
        self.assertEqual(store.status()["state"], "RECOVERY_REQUIRED")
        analysis = project / "analysis_sv" / "run1"
        (analysis / "03_analysis").mkdir(parents=True)
        (analysis / "07_metadata").mkdir(parents=True)
        analysis_json = analysis / "03_analysis" / "analysis.json"
        analysis_json.write_text(
            json.dumps({"status": "GENERATED", "data_boundary": "REAL_PFC"}),
            encoding="utf-8",
        )
        delivery = project / "deliveries" / "run1"
        manifest_hash = file_sha256(delivery / "delivery_manifest.json")
        (analysis / "07_metadata" / "source_contract.json").write_text(
            json.dumps({
                "status": "VERIFIED_READ_ONLY",
                "root": str(delivery),
                "manifest_sha256": manifest_hash,
            }),
            encoding="utf-8",
        )
        (analysis / "07_metadata" / "pipeline_manifest.json").write_text(
            json.dumps({"source_manifest_sha256": manifest_hash}),
            encoding="utf-8",
        )
        (analysis / "07_metadata" / "output_index.json").write_text(
            json.dumps({
                "data_boundary": "REAL_PFC",
                "files": [{
                    "path": "03_analysis/analysis.json",
                    "size_bytes": analysis_json.stat().st_size,
                    "sha256": hashlib.sha256(analysis_json.read_bytes()).hexdigest(),
                    "required_for_scientific_package": True,
                }],
            }),
            encoding="utf-8",
        )
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {"contract": True}},
        ):
            result = VerificationService(self.state_dir, "p1").verify_analysis(
                delivery=delivery,
                analysis=analysis,
            )
        self.assertEqual(result["state"], "ANALYSIS_READY")
        self.assertEqual(
            OperationReceiptStore(self.state_dir, "p1").history(),
            [],
        )
        # No solving operation receipt exists anywhere in the interrupted project.
        self.assertEqual(OperationReceiptStore(self.state_dir, "p1").pending(), [])

    def test_postprocessing_stage_inference_for_analysis_and_evidence(self) -> None:
        def confirmed(topic: str) -> dict:
            return {
                "topic": topic,
                "status": "CONFIRMED",
                "user_response": {"source": "USER_INPUT", "confirmed": True, "content": "ok"},
            }

        def workflow(state: str, objects: dict, assertions: dict) -> dict:
            return {
                "project_id": "p1",
                "state": state,
                "record_version": 3,
                "objects": objects,
                "assertions": assertions,
                "assertion_bindings": {
                    name: {"trusted": True, "status": "FRESH"}
                    for name in assertions
                },
            }

        analysis = stage_policy.build_resume_packet(
            "INTERRUPTED",
            workflow(
                "INTERRUPTED",
                {
                    "dataset": {"verified": True},
                    "analysis_result": {"verified": True},
                },
                {"data_verification": "PASS", "source_integrity": "PASS"},
            ),
            [confirmed("证据审查")],
            root=ROOT,
        )
        self.assertEqual(analysis["target_state"], "EVIDENCE_REVIEW")
        self.assertEqual(analysis["next_action"], "re_register")
        self.assertEqual(analysis["next_tool_calls"], ["re_register"])
        self.assertIn("resubmit_solve_when_trusted_data_exists", analysis["must_not"])
        self.assertFalse(analysis["operation_permit_required"])

        evidence = stage_policy.build_resume_packet(
            "RECOVERY_REQUIRED",
            workflow(
                "RECOVERY_REQUIRED",
                {
                    "dataset": {"verified": True},
                    "analysis_result": {"verified": True},
                    "evidence": {"verified": True},
                },
                {
                    "data_verification": "PASS",
                    "source_integrity": "PASS",
                    "evidence_integrity": "PASS",
                },
            ),
            [confirmed("结论范围")],
            root=ROOT,
        )
        self.assertEqual(evidence["target_state"], "REPORT_READY")
        self.assertIn("resubmit_solve_when_trusted_data_exists", evidence["must_not"])
        self.assertNotEqual(evidence["target_state"], "SIMULATION_READY")

    def test_stale_binding_is_not_treated_as_trusted_data(self) -> None:
        workflow = {
            "project_id": "p1",
            "state": "RECOVERY_REQUIRED",
            "record_version": 4,
            "objects": {"dataset": {"verified": True}},
            "assertions": {"data_verification": "PASS"},
            "assertion_bindings": {
                "data_verification": {"trusted": True, "status": "STALE"}
            },
        }
        packet = stage_policy.build_resume_packet(
            "RECOVERY_REQUIRED", workflow, [], root=ROOT,
        )
        self.assertEqual(packet["target_state"], "SIMULATION_READY")
        self.assertEqual(packet["status"], "RECOVERY_DECISION_REQUIRED")

    def test_cancelled_and_failed_never_report_complete(self) -> None:
        cancelled = stage_policy.build_resume_packet(
            "CANCELLED", {"project_id": "p1", "state": "CANCELLED", "record_version": 1}, [],
            root=ROOT,
        )
        self.assertEqual(cancelled["status"], "CANCELLED")
        self.assertNotEqual(cancelled["status"], "COMPLETE")
        failed = stage_policy.build_resume_packet(
            "FAILED", {"project_id": "p1", "state": "FAILED", "record_version": 1}, [],
            root=ROOT,
        )
        self.assertNotEqual(failed["status"], "COMPLETE")
        self.assertEqual(failed["target_state"], "RECOVERY_REQUIRED")


class ProjectIsolationTests(unittest.TestCase):
    def test_interrupted_project_a_does_not_leak_into_project_b(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            base = Path(temp)
            workspace_a = base / "workspace_a"
            workspace_b = base / "workspace_b"
            workspace_a.mkdir()
            workspace_b.mkdir()
            state_a = workspace_a / "state_a"
            state_b = workspace_b / "state_b"
            gateway = pfc_gateway.Gateway()
            created_a = gateway.workflow_create({
                "state_dir": str(state_a),
                "project_id": "project-a",
                "workspace_dir": str(workspace_a),
            })
            self.assertEqual(created_a["status"], "PASS")
            _workflow_to_simulation_ready(state_a, "project-a", workspace_a)
            receipts_a = OperationReceiptStore(state_a, "project-a")
            failed = receipts_a.begin(
                operation="run.execute",
                workflow_state="SIMULATION_READY",
                arguments={"project": str(workspace_a / "project"), "run_id": "run-a"},
            )
            receipts_a.finish(
                failed["receipt_id"],
                status="FAIL",
                verification_status="FAILED",
                error="A_ONLY_FAILURE",
            )

            created_b = gateway.workflow_create({
                "state_dir": str(state_b),
                "project_id": "project-b",
                "workspace_dir": str(workspace_b),
            })
            self.assertEqual(created_b["status"], "PASS")
            resumed_b = pfc_gateway.Gateway().workflow_resume({
                "workspace_dir": str(workspace_b),
            })
            self.assertEqual(resumed_b["status"], "PASS")
            self.assertEqual(resumed_b["discovery"]["project_id"], "project-b")
            self.assertEqual(
                Path(resumed_b["discovery"]["state_dir"]),
                state_b.resolve(),
            )
            self.assertNotEqual(
                Path(resumed_b["discovery"]["state_dir"]).resolve(),
                state_a.resolve(),
            )
            packet_b = resumed_b["resume_packet"]
            self.assertEqual(packet_b["project_id"], "project-b")
            self.assertEqual(packet_b["state"], "PROJECT_READY")
            self.assertIsNone(packet_b["last_attempt"])
            self.assertEqual(packet_b["pending_operation_receipts"], [])
            self.assertNotIn("A_ONLY_FAILURE", json.dumps(resumed_b))
            self.assertEqual(OperationReceiptStore(state_b, "project-b").pending(), [])
            self.assertEqual(OperationReceiptStore(state_b, "project-b").history(), [])
            self.assertEqual(WorkflowStore(state_b, project_id="project-b", root=ROOT).status()["objects"], {})

            # Each workspace pointer is separate and A is untouched.
            pointer_a = json.loads((workspace_a / ".pfc_workflow_ref.json").read_text(encoding="utf-8"))
            pointer_b = json.loads((workspace_b / ".pfc_workflow_ref.json").read_text(encoding="utf-8"))
            self.assertNotEqual(pointer_a["workflow_dir"], pointer_b["workflow_dir"])
            self.assertIn("workspace_a", pointer_a["workflow_dir"])
            self.assertIn("workspace_b", pointer_b["workflow_dir"])

            resumed_a = pfc_gateway.Gateway().workflow_resume({
                "workspace_dir": str(workspace_a),
            })
            self.assertEqual(resumed_a["status"], "PASS")
            self.assertEqual(resumed_a["discovery"]["project_id"], "project-a")
            self.assertEqual(resumed_a["workflow"]["state"], "SIMULATION_READY")
            self.assertIn("A_ONLY_FAILURE", resumed_a["resume_packet"]["failure_reason"])
            self.assertEqual(
                [r["receipt_id"] for r in OperationReceiptStore(state_a, "project-a").history()],
                [failed["receipt_id"]],
            )
            self.assertEqual(OperationReceiptStore(state_a, "project-a").pending(), [])

    def test_failed_run_task_state_surfaces_in_resume_packet(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "project"
            (project / "runs" / "run-failed" / "metadata").mkdir(parents=True)
            config = root / "run_config.json"
            config.write_text(json.dumps({
                "project_path": str(project),
                "new_run_id": "run-failed",
            }), encoding="utf-8")
            (project / "runs" / "run-failed" / "metadata" / "run.json").write_text(
                json.dumps({
                    "run_id": "run-failed",
                    "task_status": "FAILED",
                    "mcp_task_id": "task-1",
                    "error": {"type": "MCPTaskError", "message": "capture failed"},
                }), encoding="utf-8")
            workflow = {
                "project_id": "project-a",
                "state": "SIMULATION_READY",
                "record_version": 5,
                "objects": {
                    "model": {"verified": True},
                    "parameter_set": {"verified": True},
                    "run_config": {
                        "verified": True,
                        "resolved_path": str(config),
                        "object_ref": str(config),
                    },
                },
                "assertions": {},
                "assertion_bindings": {},
            }
            packet = stage_policy.build_resume_packet(
                "SIMULATION_READY", workflow, [], root=ROOT,
            )
            self.assertEqual(packet["status"], "RUN_FAILED")
            self.assertIn("capture failed", packet["failure_reason"])
            self.assertEqual(packet["last_attempt"]["task_status"], "FAILED")
            self.assertEqual(packet["last_attempt"]["task_id"], "task-1")
            self.assertEqual(packet["run_state"]["run_id"], "run-failed")
            self.assertIn(
                "resubmit_the_failed_run_without_new_authorization",
                packet["must_not"],
            )
            self.assertIn("reuse_consumed_operation_permit", packet["must_not"])
            self.assertIn("FAILED", packet["next_action_detail"])

    def test_shared_state_dir_keeps_project_histories_separate(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            state_dir = Path(temp) / "shared_state"
            gateway = pfc_gateway.Gateway()
            for project_id in ("p-a", "p-b"):
                gateway.workflow_create({
                    "state_dir": str(state_dir),
                    "project_id": project_id,
                })
            receipt = OperationReceiptStore(state_dir, "p-a").begin(
                operation="analysis.run",
                workflow_state="DATA_READY",
                arguments={"project": str(Path(temp) / "a"), "run_id": "run-a"},
            )
            OperationReceiptStore(state_dir, "p-a").finish(
                receipt["receipt_id"],
                status="FAIL",
                verification_status="FAILED",
                error="A_ANALYSIS_FAILED",
            )
            status_a = gateway.workflow_status({
                "state_dir": str(state_dir), "project_id": "p-a",
            })["resume_packet"]
            status_b = gateway.workflow_status({
                "state_dir": str(state_dir), "project_id": "p-b",
            })["resume_packet"]
            self.assertIsNotNone(status_a["last_attempt"])
            self.assertIn("A_ANALYSIS_FAILED", status_a["failure_reason"])
            self.assertIsNone(status_b["last_attempt"])
            self.assertIsNone(status_b["failure_reason"])
            self.assertEqual(status_b["pending_operation_receipts"], [])


if __name__ == "__main__":
    unittest.main()
