"""Acceptance-matrix regression tests for PR-E2E-02.

Each test exercises one row of the shared execution/recovery matrix using
isolated fixtures only; no real solver is started and no real experiment data
is modified.
"""

from __future__ import annotations

import hashlib
import json
import os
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
from pfc_plugin.verification_service import VerificationError, VerificationService  # noqa: E402


@contextmanager
def isolated_environment(temp: str):
    keys = {
        "PFC_WORKFLOW_INTEGRITY_KEY_FILE": str(Path(temp) / "workflow.key"),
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


def _write_run_record(project: Path, run_id: str, **fields) -> Path:
    run_dir = project / "runs" / run_id
    (run_dir / "metadata").mkdir(parents=True, exist_ok=True)
    record = {
        "run_id": run_id,
        "task_status": fields.pop("task_status", "RUNNING"),
        "mcp_task_id": fields.pop("mcp_task_id", "task-1"),
        "instance_id": fields.pop("instance_id", "pfc3d_9001"),
    }
    record.update(fields)
    (run_dir / "metadata" / "run.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    return run_dir


def _pending_run_receipt(state_dir: Path, project: Path, run_id: str) -> dict:
    return OperationReceiptStore(state_dir, "p1").begin(
        operation="run.execute",
        workflow_state="SIMULATION_READY",
        arguments={"project": str(project), "run_id": run_id},
    )


class SubmissionBoundaryTests(unittest.TestCase):
    """求解提交边界：未对账不重提，运行中不启动第二份，已完成不重算。"""

    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        self.env_key = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
        self.previous_key = os.environ.get(self.env_key)
        os.environ[self.env_key] = str(Path(self.key_temp.name) / "state.key")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "state"
        self.project = self.root / "project"
        self.project.mkdir(parents=True)
        pfc_gateway.Gateway().workflow_create({
            "state_dir": str(self.state_dir),
            "project_id": "p1",
        })

    def tearDown(self) -> None:
        if self.previous_key is None:
            os.environ.pop(self.env_key, None)
        else:
            os.environ[self.env_key] = self.previous_key
        self.temp.cleanup()
        self.key_temp.cleanup()

    def _inspect(self, run_id: str = "run-1") -> tuple[dict, dict]:
        receipt = _pending_run_receipt(self.state_dir, self.project, run_id)
        gateway = pfc_gateway.Gateway()
        inspected = gateway.workflow_reconcile({
            "state_dir": str(self.state_dir),
            "project_id": "p1",
        })
        packet = gateway.workflow_status({
            "state_dir": str(self.state_dir),
            "project_id": "p1",
        })["resume_packet"]
        self.assertEqual(inspected["pending_count"], 1)
        self.assertEqual(inspected["receipts"][0]["receipt_id"], receipt["receipt_id"])
        return inspected["receipts"][0], packet

    def test_pre_submit_prepared_run_is_not_resubmitted_before_reconcile(self) -> None:
        _write_run_record(self.project, "run-1", task_status="PREPARED")
        item, packet = self._inspect()
        self.assertEqual(item["classification"], "SUBMISSION_NOT_RECORDED")
        self.assertIn("hl_run_status", item["recommended_tool_calls"])
        self.assertIn("submit_duplicate_before_reconcile", item["must_not"])
        self.assertNotIn("hl_execute_run", packet["next_tool_calls"])
        self.assertIn("resubmit_an_unreconciled_operation", packet["must_not"])

    def test_lost_receipt_queries_original_task_and_never_resubmits(self) -> None:
        item, packet = self._inspect()
        self.assertEqual(item["classification"], "RUN_STATUS_QUERY_REQUIRED")
        self.assertIn("hl_run_status", item["recommended_tool_calls"])
        self.assertIn("hl_run_status", packet["next_tool_calls"])
        self.assertNotIn("hl_execute_run", packet["next_tool_calls"])
        self.assertIn("submit_a_duplicate_operation", packet["must_not"])

    def test_running_original_task_reattaches_monitor_without_second_run(self) -> None:
        _write_run_record(self.project, "run-1", task_status="RUNNING")
        item, packet = self._inspect()
        self.assertEqual(item["classification"], "ORIGINAL_TASK_RUNNING")
        self.assertIn("bridge_session", item["recommended_tool_calls"])
        self.assertIn("start_a_second_run", item["must_not"])
        self.assertIn("bridge_session", packet["next_tool_calls"])
        self.assertIn("submit_a_duplicate_operation", packet["must_not"])

    def test_completed_original_task_is_retrieved_not_recomputed(self) -> None:
        _write_run_record(self.project, "run-1", task_status="COMPLETED")
        item, packet = self._inspect()
        self.assertEqual(item["classification"], "ORIGINAL_TASK_COMPLETED")
        self.assertIn("hl_finalize_run", item["recommended_tool_calls"])
        self.assertIn("resubmit_run_after_completion", item["must_not"])
        self.assertIn("hl_finalize_run", packet["next_tool_calls"])
        self.assertNotIn("hl_execute_run", packet["next_tool_calls"])

    def test_interrupted_solver_without_save_reports_loss_not_resume(self) -> None:
        _write_run_record(
            self.project,
            "run-1",
            task_status="INTERRUPTED",
            error={"type": "Interrupted", "message": "console exited"},
        )
        item, packet = self._inspect()
        self.assertEqual(item["classification"], "SOLVER_INTERRUPTED_NO_TRUSTED_SAVE")
        self.assertIsNone(item["restart_point"])
        self.assertIn("call_recompute_resume", item["must_not"])
        self.assertIn("report_recompute_as_resume", item["must_not"])
        self.assertIn("workflow_decide", item["recommended_tool_calls"])
        self.assertIn("workflow_decide", packet["next_tool_calls"])

    def test_interrupted_solver_with_recorded_save_requires_recovery_permit(self) -> None:
        run_dir = _write_run_record(
            self.project,
            "run-1",
            task_status="INTERRUPTED",
            saved_model="save/final.sav",
        )
        (run_dir / "save").mkdir(parents=True)
        (run_dir / "save" / "final.sav").write_bytes(b"fake-save")
        item, _ = self._inspect()
        self.assertEqual(item["classification"], "SOLVER_INTERRUPTED_WITH_SAVE_CANDIDATE")
        self.assertEqual(item["restart_point"]["source"], "run_record:saved_model")
        self.assertIn("resume_without_recovery_permit", item["must_not"])
        self.assertIn("call_recompute_resume", item["must_not"])


class PostProcessingGatewayRecoveryTests(unittest.TestCase):
    """已有可信数据时，新会话可经正式工具继续后处理而不再求解。"""

    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        self.env_key = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
        self.previous_key = os.environ.get(self.env_key)
        os.environ[self.env_key] = str(Path(self.key_temp.name) / "state.key")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "state"
        from tests.test_experiment_resume_e2e import _reach_data_ready

        self.project = _reach_data_ready(self.state_dir, "p1", self.root)
        self.delivery = self.project / "deliveries" / "run1"
        ledger = DecisionLedgerStore(self.state_dir, "p1")
        for topic in ("分析问题", "绘图授权"):
            proposed = ledger.propose(
                topic=topic, question="p4 topic", options=["ok"]
            )
            ledger.answer(
                interaction_id=proposed["decision"]["interaction_id"],
                response="ok",
            )
        WorkflowStore(self.state_dir, project_id="p1", root=ROOT).advance(
            "RECOVERY_REQUIRED"
        )

    def tearDown(self) -> None:
        if self.previous_key is None:
            os.environ.pop(self.env_key, None)
        else:
            os.environ[self.env_key] = self.previous_key
        self.temp.cleanup()
        self.key_temp.cleanup()

    def _write_analysis(self) -> Path:
        analysis = self.project / "analysis_sv" / "run1"
        (analysis / "03_analysis").mkdir(parents=True)
        (analysis / "07_metadata").mkdir(parents=True)
        analysis_json = analysis / "03_analysis" / "analysis.json"
        analysis_json.write_text(
            json.dumps({"status": "GENERATED", "data_boundary": "REAL_PFC"}),
            encoding="utf-8",
        )
        (analysis / "03_analysis" / "chart_specs.json").write_text(
            json.dumps({"charts": []}), encoding="utf-8"
        )
        manifest_hash = file_sha256(self.delivery / "delivery_manifest.json")
        (analysis / "07_metadata" / "source_contract.json").write_text(
            json.dumps({
                "status": "VERIFIED_READ_ONLY",
                "root": str(self.delivery),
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
        return analysis

    def test_sv_analyze_continues_from_recovery_state_without_solve(self) -> None:
        analysis = self._write_analysis()
        gateway = pfc_gateway.Gateway()
        status = gateway.workflow_status({
            "state_dir": str(self.state_dir), "project_id": "p1",
        })["resume_packet"]
        self.assertEqual(status["next_action"], "sv_analyze")
        self.assertEqual(status["next_tool_calls"], ["sv_analyze"])
        self.assertIn("resubmit_solve_when_trusted_data_exists", status["must_not"])

        with mock.patch(
            "pfc_gateway._run_script",
            return_value={"status": "GENERATED", "verification": "NOT_VERIFIED"},
        ) as runner, mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {"contract": True}},
        ):
            result = gateway.sv_analyze({
                "state_dir": str(self.state_dir),
                "project_id": "p1",
                "input": str(self.delivery),
                "output": str(analysis),
            })
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["workflow_verification"]["state"], "ANALYSIS_READY")
        command = runner.call_args[0][1]
        self.assertIn("--resume-existing", command)
        operations = [
            item["operation"]
            for item in OperationReceiptStore(self.state_dir, "p1").history()
        ]
        self.assertNotIn("run.execute", operations)
        self.assertIn("analysis.run", operations)
        self.assertEqual(
            WorkflowStore(
                self.state_dir, project_id="p1", root=ROOT,
            ).status()["state"],
            "ANALYSIS_READY",
        )

    def test_solve_operations_stay_blocked_in_recovery_state(self) -> None:
        gateway = pfc_gateway.Gateway()
        denied = gateway.hl_execute_run({
            "state_dir": str(self.state_dir),
            "project_id": "p1",
            "project": str(self.project),
            "run_id": "run1",
        })
        self.assertEqual(denied["status"], "FAIL")
        self.assertIn("WORKFLOW_STAGE_INVALID", denied["error"])


class FigureReportRecoveryTests(unittest.TestCase):
    """制图/报告中断：只补缺失、损坏、错来源的成果，有效成果保持不变。"""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        skill_scripts = ROOT / "skills" / "pfc-scientific-visualization" / "scripts"
        if str(skill_scripts) not in sys.path:
            sys.path.insert(0, str(skill_scripts))
        from tests.test_postprocessing_recovery import _seed_output

        self.input = self.root / "project" / "deliveries" / "run-1"
        self.input.mkdir(parents=True)
        (self.input / "raw_marker.txt").write_text("immutable raw capture", encoding="utf-8")
        self.output = _seed_output(self.root)
        self.source_contract = {
            "contract": {"name": "pfc.standardized-experiment", "version": "1.0.0"},
            "manifest_sha256": "sha256:" + "a" * 64,
        }
        self.experiment = {"title": "Recovery Drill", "data_boundary": "REAL_PFC"}

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _resume(self, **kwargs):
        from run_pipeline import resume_pipeline

        return resume_pipeline(
            self.input,
            self.output,
            source_contract=self.source_contract,
            experiment=self.experiment,
            title=self.experiment["title"],
            **kwargs,
        )

    @staticmethod
    def _sha(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_wrong_source_chart_is_regenerated_and_valid_others_reused(self) -> None:
        self._resume()
        rendered = self.output / "06_publication_figures" / "rendered"
        chart_a = rendered / "case_0_line_a.svg"
        chart_b = rendered / "case_0_line_b.svg"
        hash_a = self._sha(chart_a)
        # Simulate a figure copied from another source and a refreshed index so
        # only provenance can tell it came from the wrong data.
        chart_b.write_text(chart_a.read_text(encoding="utf-8"), encoding="utf-8")
        index_path = self.output / "07_metadata" / "output_index.json"
        index = json.loads(index_path.read_text(encoding="utf-8"))
        for entry in index["files"]:
            if entry["path"] == "06_publication_figures/rendered/case_0_line_b.svg":
                entry["sha256"] = self._sha(chart_b)
                entry["size_bytes"] = chart_b.stat().st_size
        index_path.write_text(json.dumps(index), encoding="utf-8")
        result = self._resume()
        self.assertEqual(result["regenerated_charts"], ["case_0:line_b"])
        self.assertIn("case_0:line_a", result["reused_charts"])
        self.assertEqual(self._sha(chart_a), hash_a)
        self.assertNotEqual(self._sha(chart_b), hash_a)
        self.assertEqual(result["solve_submissions"], 0)

    def test_broken_report_figure_reference_is_repaired_without_touching_charts(self) -> None:
        self._resume()
        report = self.output / "report" / "experiment_report.md"
        render = list(
            (self.output / "06_publication_figures" / "rendered").glob("*.svg")
        )
        hashes = {path.name: self._sha(path) for path in render}
        text = report.read_text(encoding="utf-8")
        report.write_text(
            text.replace("case_0_line_b.svg", "missing_chart.svg"),
            encoding="utf-8",
        )
        result = self._resume()
        self.assertTrue(result["report_regenerated"])
        self.assertEqual(result["regenerated_charts"], [])
        repaired = report.read_text(encoding="utf-8")
        self.assertNotIn("missing_chart.svg", repaired)
        self.assertIn("case_0_line_b.svg", repaired)
        self.assertEqual(
            hashes,
            {
                path.name: self._sha(path)
                for path in (self.output / "06_publication_figures" / "rendered").glob("*.svg")
            },
        )

    def test_layout_only_rerender_does_not_recompute_or_solve(self) -> None:
        self._resume()
        analysis_json = self.output / "03_analysis" / "analysis.json"
        analysis_hash = self._sha(analysis_json)
        raw_hash = self._sha(self.input / "raw_marker.txt")
        result = self._resume(rerender_figures=True)
        self.assertEqual(len(result["regenerated_charts"]), 3)
        self.assertEqual(result["solve_submissions"], 0)
        self.assertEqual(self._sha(analysis_json), analysis_hash)
        self.assertEqual(self._sha(self.input / "raw_marker.txt"), raw_hash)
        self.assertFalse(result["report_regenerated"])


class ModelInputInvalidationTests(unittest.TestCase):
    """立项/建模中断：已确认决策不重问；影响模型的输入变化使旧结果失效。"""

    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        self.env_key = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
        self.previous_key = os.environ.get(self.env_key)
        os.environ[self.env_key] = str(Path(self.key_temp.name) / "state.key")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "state"
        from tests.test_experiment_resume_e2e import _reach_data_ready

        self.project = _reach_data_ready(self.state_dir, "p1", self.root)

    def tearDown(self) -> None:
        if self.previous_key is None:
            os.environ.pop(self.env_key, None)
        else:
            os.environ[self.env_key] = self.previous_key
        self.temp.cleanup()
        self.key_temp.cleanup()

    def test_confirmed_decisions_survive_reopen_and_are_not_reasked(self) -> None:
        from tests.test_experiment_resume_e2e import _confirm_decision

        for topic in ("分析问题", "绘图授权"):
            _confirm_decision(self.state_dir, topic)
        # A new session reloads the signed ledger instead of asking again.
        reopened = DecisionLedgerStore(self.state_dir, "p1").load()
        decisions = list(reopened["research_task"].get("decisions") or [])
        workflow = WorkflowStore(self.state_dir, project_id="p1", root=ROOT).load()
        plan = stage_policy.build_stage_entry_plan(
            "DATA_READY", "ANALYSIS_READY", workflow, decisions, root=ROOT,
        )
        self.assertEqual(plan["status"], "READY")
        self.assertEqual(plan["required_user_decisions"], [])
        self.assertEqual(plan["next_question_group"], [])
        self.assertEqual(plan["next_tool_calls"], ["sv_analyze"])

    def test_model_input_change_invalidates_downstream_results(self) -> None:
        from tests.test_experiment_resume_e2e import _confirm_decision

        for topic in ("分析问题", "绘图授权"):
            _confirm_decision(self.state_dir, topic)
        store = WorkflowStore(self.state_dir, project_id="p1", root=ROOT)
        before = store.load()
        self.assertIn("data_verification", before["assertions"])
        changed_parameter = self.project / "parameter_set_v2.json"
        changed_parameter.write_text(
            json.dumps({"modified_parameter": 0.42}), encoding="utf-8"
        )
        store.bind_object(
            object_type="parameter_set",
            object_ref=str(changed_parameter),
            project_path=str(self.project),
        )
        after = store.load()
        for name in (
            "simulation_run", "dataset", "artifact_manifest",
            "analysis_result", "report_scope",
        ):
            if name in after["objects"]:
                self.assertIs(after["objects"][name].get("stale"), True, name)
        self.assertEqual(
            after["assertion_bindings"]["data_verification"]["status"], "STALE"
        )
        self.assertNotIn("data_verification", after["assertions"])
        # Trusted verification refuses stale objects as if they were current.
        service = VerificationService(self.state_dir, "p1")
        dataset_path = Path(
            after["objects"]["dataset"].get("resolved_path") or ""
        )
        with self.assertRaises(VerificationError) as raised:
            service._require_bound(after, "dataset", dataset_path)
        self.assertIn("VERIFICATION_SOURCE_MISMATCH", str(raised.exception))
        # Resume packet must not present the old results as current/complete.
        decisions = list(
            DecisionLedgerStore(self.state_dir, "p1")
            .load()["research_task"].get("decisions") or []
        )
        packet = stage_policy.build_resume_packet(
            "DATA_READY", after, decisions, root=ROOT,
        )
        self.assertIn("dataset", packet["stale_objects"])
        self.assertIn("data_verification", packet["stale_assertions"])
        self.assertIn("treat_stale_results_as_current", packet["must_not"])
        self.assertNotEqual(packet["status"], "COMPLETE")
        self.assertNotEqual(packet["status"], "POST_PROCESSING_READY")


if __name__ == "__main__":
    unittest.main()
