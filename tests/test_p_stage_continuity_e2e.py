from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

import pfc_gateway  # noqa: E402
import prompt_gate  # noqa: E402
import session_start  # noqa: E402
from pfc_plugin.decision_ledger import DecisionLedgerStore  # noqa: E402
from pfc_plugin.verification_service import VerificationService  # noqa: E402


P1_TOPICS = (
    "材料对象",
    "科学问题",
    "验证基准",
    "实验类型",
    "仿真维度",
    "观测通道",
    "对照与反证",
    "几何量级",
)
P2_TOPICS = (
    "强度目标",
    "几何尺寸",
    "粘结模型",
    "标定参数",
    "参数方案",
    "成模工艺",
    "接触",
    "颗粒尺度",
    "稳定性判据",
)


class PStageContinuityE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        self.previous_key = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
            Path(self.key_temp.name) / "workflow-state.key"
        )
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "workflow"
        self.project = self.root / "project"
        self.delivery = self.project / "deliveries" / "run1"
        self.delivery.mkdir(parents=True)
        self._write_run_fixture()
        self.gateway = pfc_gateway.Gateway()
        self.base = {
            "task_id": "p-stage-e2e",
            "state_dir": str(self.state_dir),
            "project_id": "p1",
            "experiment_id": "exp1",
        }
        self.gateway.workflow_create(self.base)

    def tearDown(self) -> None:
        if self.previous_key is None:
            os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
        else:
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = self.previous_key
        self.temp.cleanup()
        self.key_temp.cleanup()

    def _write_run_fixture(self) -> None:
        metadata = self.project / "runs" / "run1" / "metadata"
        metadata.mkdir(parents=True)
        (metadata / "run.json").write_text(
            json.dumps({
                "run_id": "run1",
                "mcp_task_id": "task1",
                "execution_nonce": "exec1",
                "task_status": "COMPLETED",
                "output_path": "deliveries/run1",
                "finalization": {"status": "VALIDATED"},
            }),
            encoding="utf-8",
        )
        (self.project / "project.json").write_text(
            json.dumps({"project_id": "p1"}),
            encoding="utf-8",
        )
        (self.delivery / "metadata.json").write_text(
            json.dumps({"run_id": "run1", "validation_status": "PASS"}),
            encoding="utf-8",
        )
        (self.delivery / "delivery_manifest.json").write_text(
            json.dumps({"status": "PASS"}),
            encoding="utf-8",
        )
        audit = self.project / "audit"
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

    def _bind_all(self, object_types: tuple[str, ...]) -> None:
        object_path = self.root / "bound-object.json"
        object_path.write_text('{"bound": true}\n', encoding="utf-8")
        for object_type in object_types:
            result = self.gateway.workflow_bind({
                **self.base,
                "object_type": object_type,
                "object_ref": str(object_path),
            })
            self.assertEqual(result["status"], "PASS")

    def _bind_review(self, stage: str, topics: tuple[str, ...]) -> None:
        review = self.root / ("re_design_review_%s.json" % stage.lower())
        review.write_text(
            json.dumps(
                {
                    "schema": "pfc.re.design_review/1.0",
                    "stage": stage,
                    "capability_baseline": {"M1_M6": "NOT_IMPLEMENTED"},
                    "slots": [
                        {"topic": topic, "verdict": "PASS"} for topic in topics
                    ],
                }
            ),
            encoding="utf-8",
        )
        result = self.gateway.workflow_bind({
            **self.base,
            "object_type": "re_design_review",
            "object_ref": str(review),
        })
        self.assertEqual(result["status"], "PASS")

    def _bind_execution_bundle(self) -> None:
        models = self.project / "models"
        parameters = self.project / "parameters"
        configs = self.project / "configs"
        for path in (models, parameters, configs):
            path.mkdir(parents=True, exist_ok=True)
        model = models / "model.json"
        parameter_set = parameters / "parameter_set.json"
        run_config = configs / "run_config.json"
        model.write_text('{"model": "brazilian_disc"}\n', encoding="utf-8")
        parameter_set.write_text('{"version": "v1"}\n', encoding="utf-8")
        run_config.write_text(
            json.dumps(
                {
                    "project_path": str(self.project),
                    "experiment_id": "exp1",
                    "run_id": "run1",
                    "case_id": 0,
                }
            ),
            encoding="utf-8",
        )
        for object_type, path in (
            ("model", model),
            ("parameter_set", parameter_set),
            ("run_config", run_config),
        ):
            result = self.gateway.workflow_bind({
                **self.base,
                "object_type": object_type,
                "object_ref": str(path),
                "project_path": str(self.project),
            })
            self.assertEqual(result["status"], "PASS")

    def _confirm(self, topics: tuple[str, ...], kind: str) -> None:
        ledger = DecisionLedgerStore(self.state_dir, "p1")
        for topic in topics:
            interaction_id = "%s-%s" % (kind.lower(), topic)
            ledger.propose(
                topic=topic,
                question="确认%s" % topic,
                interaction_id=interaction_id,
                decision_kind=kind,
            )
            ledger.answer(
                interaction_id=interaction_id,
                response="已确认",
                source="USER_INPUT",
            )

    def _write_analysis(self) -> Path:
        analysis = self.project / "analysis_sv" / "run1"
        (analysis / "03_analysis").mkdir(parents=True)
        (analysis / "07_metadata").mkdir(parents=True)
        analysis_path = analysis / "03_analysis" / "analysis.json"
        analysis_path.write_text(
            json.dumps({
                "status": "GENERATED",
                "data_boundary": "REAL_PFC",
                "cases": [],
            }),
            encoding="utf-8",
        )
        manifest_hash = "sha256:" + hashlib.sha256(
            (self.delivery / "delivery_manifest.json").read_bytes()
        ).hexdigest()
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
        digest = hashlib.sha256(analysis_path.read_bytes()).hexdigest()
        (analysis / "07_metadata" / "output_index.json").write_text(
            json.dumps({
                "data_boundary": "REAL_PFC",
                "files": [{
                    "path": "03_analysis/analysis.json",
                    "size_bytes": analysis_path.stat().st_size,
                    "sha256": digest,
                    "required_for_scientific_package": True,
                }],
            }),
            encoding="utf-8",
        )
        return analysis

    def test_p1_to_p4_uses_plans_and_atomic_receipts(self) -> None:
        self._bind_all((
            "research_question",
            "hypothesis",
            "evidence_requirements",
        ))
        blocked = self.gateway.workflow_status(self.base)
        self.assertEqual(blocked["stage_entry_plan"]["status"], "NEEDS_USER")

        self._confirm(P1_TOPICS, "SCIENTIFIC_APPROVAL")
        self._bind_review("P1", P1_TOPICS)
        p1 = self.gateway.workflow_advance({
            **self.base,
            "target_state": "RESEARCH_PLANNING",
        })
        self.assertEqual(p1["status"], "PASS", p1)
        self.assertEqual(
            p1["workflow"]["transition_receipt"]["to_state"],
            "RESEARCH_PLANNING",
        )

        self._bind_all(("calibration_plan",))
        self._confirm(P2_TOPICS, "SCIENTIFIC_APPROVAL")
        self._bind_review("P2", P2_TOPICS)
        p2 = self.gateway.workflow_advance({
            **self.base,
            "target_state": "CALIBRATION_READY",
        })
        self.assertEqual(p2["status"], "PASS", p2)
        self.assertEqual(
            p2["workflow"]["transition_receipt"]["to_state"],
            "CALIBRATION_READY",
        )

        self._bind_execution_bundle()
        self._confirm(("P3.HL启动路径",), "STAGE_CONTINUATION")
        p3 = self.gateway.workflow_advance({
            **self.base,
            "target_state": "SIMULATION_READY",
        })
        self.assertEqual(p3["status"], "PASS", p3)
        self.assertFalse(
            any(
                "执行授权" in item
                for item in p3["stage_entry_plan"]["required_user_decisions"]
            )
        )

        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {"contract": True}},
        ):
            data = VerificationService(
                self.state_dir,
                "p1",
            ).verify_run_data(
                project=self.project,
                run_id="run1",
                delivery=self.delivery,
            )
        self.assertEqual(data["state"], "DATA_READY")
        self.assertEqual(
            data["transition_receipt"]["from_state"],
            "SIMULATION_READY",
        )

        analysis = self._write_analysis()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {"contract": True}},
        ):
            sv = VerificationService(self.state_dir, "p1").verify_analysis(
                delivery=self.delivery,
                analysis=analysis,
            )
        self.assertEqual(sv["state"], "ANALYSIS_READY")
        self.assertEqual(
            sv["transition_receipt"]["from_state"],
            "DATA_READY",
        )
        receipts = self.gateway.workflow_status(self.base)["workflow"][
            "transition_receipts"
        ]
        self.assertEqual(
            {item["to_state"] for item in receipts.values()},
            {
                "RESEARCH_PLANNING",
                "CALIBRATION_READY",
                "SIMULATION_READY",
                "DATA_READY",
                "ANALYSIS_READY",
            },
        )

    def test_new_session_at_p3_uses_resume_packet_without_reopening_p1(self) -> None:
        self._bind_all((
            "research_question",
            "hypothesis",
            "evidence_requirements",
        ))
        self._confirm(P1_TOPICS, "SCIENTIFIC_APPROVAL")
        self._bind_review("P1", P1_TOPICS)
        self.assertEqual(
            self.gateway.workflow_advance({
                **self.base,
                "target_state": "RESEARCH_PLANNING",
            })["status"],
            "PASS",
        )
        self._bind_all(("calibration_plan",))
        self._confirm(P2_TOPICS, "SCIENTIFIC_APPROVAL")
        self._bind_review("P2", P2_TOPICS)
        self.assertEqual(
            self.gateway.workflow_advance({
                **self.base,
                "target_state": "CALIBRATION_READY",
            })["status"],
            "PASS",
        )
        self._bind_execution_bundle()
        self._confirm(("P3.HL启动路径",), "STAGE_CONTINUATION")
        self.assertEqual(
            self.gateway.workflow_advance({
                **self.base,
                "target_state": "SIMULATION_READY",
            })["status"],
            "PASS",
        )

        # A new process/session owns only the signed state directory. It must
        # recover P3 from disk instead of relying on the prior Gateway object.
        restored = pfc_gateway.Gateway().workflow_status(self.base)
        packet = restored["resume_packet"]
        self.assertEqual(restored["workflow"]["state"], "SIMULATION_READY")
        self.assertEqual(packet["completed_stage"], "P3")
        self.assertEqual(packet["status"], "READY_FOR_P3_OPERATION")
        self.assertEqual(packet["next_action"], "prepare_operation_permit")
        self.assertTrue(packet["operation_permit_required"])

        injected = session_start.build_context(self.state_dir)
        self.assertIn("SIMULATION_READY", injected)
        self.assertIn("prepare_operation_permit", injected)

        prompt = prompt_gate.build_gate_message(
            "PFC 仿真继续执行",
            workflow_directory=self.state_dir,
        )
        self.assertIn("P3.HL启动路径", prompt)
        self.assertIn("OPERATION_PERMIT", prompt)
        self.assertNotIn("研究对象", prompt)
        self.assertNotIn("材料对象", prompt)

        hook_env = os.environ.copy()
        hook_env["PFC_WORKFLOW_DIR"] = str(self.state_dir)
        started = subprocess.run(
            [sys.executable, str(ROOT / "hooks" / "session_start.py")],
            env=hook_env,
            capture_output=True,
            text=True,
            check=True,
        )
        start_payload = json.loads(started.stdout)
        start_context = start_payload["hookSpecificOutput"]["additionalContext"]
        self.assertIn("prepare_operation_permit", start_context)

        gated = subprocess.run(
            [sys.executable, str(ROOT / "hooks" / "prompt_gate.py")],
            env=hook_env,
            input=json.dumps({"user_prompt": "PFC 仿真继续执行"}),
            capture_output=True,
            text=True,
            check=True,
        )
        gated_context = json.loads(gated.stdout)["systemMessage"]
        self.assertIn("P3.HL启动路径", gated_context)
        self.assertNotIn("研究对象", gated_context)


if __name__ == "__main__":
    unittest.main()
