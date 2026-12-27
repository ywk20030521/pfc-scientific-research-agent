from __future__ import annotations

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

import pfc_gateway  # noqa: E402


class GatewaySecurityTests(unittest.TestCase):
    def test_research_route_constructs_workflow_store_once(self) -> None:
        gateway = pfc_gateway.Gateway()
        store = mock.Mock()
        store.status.return_value = {
            "state": "PROJECT_READY",
            "stage_owner": "research.interaction",
            "record_path": "workflow.json",
        }
        store.definition = {"transitions": {}}
        with mock.patch.object(
            gateway,
            "_store",
            return_value=store,
        ) as factory:
            result = gateway.research_route({
                "state_dir": tempfile.gettempdir(),
                "project_id": "p1",
            })
        factory.assert_called_once()
        self.assertEqual(result["stage"], "PROJECT_READY")

    def test_generic_assertion_tool_rejects_caller_evidence(self) -> None:
        error = pfc_gateway.validate_tool_arguments(
            "workflow_assert",
            {
                "task_id": "test",
                "state_dir": tempfile.gettempdir(),
                "project_id": "p1",
                "name": "run_status",
                "value": "completed",
                "evidence": {"report_ref": "fake.json"},
                "issued_by": "attacker",
            },
        )
        self.assertIn("UNKNOWN_ARGUMENT", str(error))
        self.assertIn("evidence", str(error))
        self.assertIn("issued_by", str(error))

    def test_generic_assertion_tool_rejects_trusted_claim_name(self) -> None:
        result = pfc_gateway.Gateway().workflow_assert({
            "state_dir": str(Path(tempfile.mkdtemp())),
            "project_id": "p1",
            "name": "run_status",
            "value": "completed",
        })
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(
            result["error"],
            "TRUSTED_ASSERTION_REQUIRES_VERIFICATION_SERVICE",
        )

    def test_workflow_verify_rejects_caller_supplied_pass_evidence(self) -> None:
        error = pfc_gateway.validate_tool_arguments(
            "workflow_verify",
            {
                "task_id": "test",
                "state_dir": tempfile.gettempdir(),
                "project_id": "p1",
                "kind": "run_data",
                "project": tempfile.gettempdir(),
                "run_id": "r1",
                "package": "delivery",
                "status": "PASS",
                "evidence": {"report_ref": "forged.json"},
            },
        )
        self.assertIn("UNKNOWN_ARGUMENT", str(error))
        self.assertIn("evidence", str(error))
        self.assertIn("status", str(error))

    def test_workflow_verify_schema_requires_kind_specific_artifacts(self) -> None:
        base = {
            "task_id": "test",
            "state_dir": tempfile.gettempdir(),
            "project_id": "p1",
            "kind": "evidence",
        }
        self.assertEqual(
            pfc_gateway.validate_tool_arguments("workflow_verify", base),
            "MISSING_REQUIRED_ARGUMENT:analysis,cv_result,package,re_ledger,re_summary",
        )

    def test_bridge_session_schema_requires_action_specific_arguments(self) -> None:
        base = {
            "task_id": "test",
            "action": "connect",
            "project": tempfile.gettempdir(),
        }
        self.assertEqual(
            pfc_gateway.validate_tool_arguments("bridge_session", base),
            "MISSING_REQUIRED_ARGUMENT:evidence,output",
        )
        self.assertEqual(
            pfc_gateway.validate_tool_arguments(
                "bridge_session",
                {**base, "evidence": "e.json", "output": "o.json"},
            ),
            None,
        )

    def test_formal_hl_tools_require_authorization_credential(self) -> None:
        base = {
            "task_id": "test",
            "state_dir": tempfile.gettempdir(),
            "project_id": "p1",
            "project": tempfile.gettempdir(),
            "run_id": "r1",
        }
        self.assertEqual(
            pfc_gateway.validate_tool_arguments("hl_execute_run", base),
            "MISSING_REQUIRED_ARGUMENT:authorization_credential",
        )
        self.assertEqual(
            pfc_gateway.validate_tool_arguments(
                "hl_execute_run",
                {**base, "authorization_credential": "credential.json"},
            ),
            None,
        )
        self.assertEqual(
            pfc_gateway.validate_tool_arguments(
                "hl_run_status",
                {
                    "task_id": "test",
                    "project": tempfile.gettempdir(),
                    "run_id": "r1",
                },
            ),
            None,
        )

    def test_workflow_cli_cannot_write_trusted_assertion(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            env = os.environ.copy()
            env["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
                Path(temp) / "workflow-state.key"
            )
            base = [
                sys.executable,
                str(ROOT / "scripts" / "plugin_workflow.py"),
                "--state-dir", temp,
                "--project-id", "p1",
            ]
            created = subprocess.run(
                [*base, "create"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="strict",
                env=env,
                timeout=20,
            )
            self.assertEqual(created.returncode, 0, created.stderr)
            rejected = subprocess.run(
                [*base, "assert", "--name", "run_status", "--value", "completed"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="strict",
                env=env,
                timeout=20,
            )
            self.assertEqual(rejected.returncode, 1)
            report = json.loads(rejected.stdout)
            self.assertIn("TRUSTED_ASSERTION_REQUIRES", report["error"])

    def test_workflow_decide_schema_requires_action_specific_fields(self) -> None:
        base = {
            "task_id": "test",
            "state_dir": tempfile.gettempdir(),
            "project_id": "p1",
            "action": "propose",
        }
        self.assertEqual(
            pfc_gateway.validate_tool_arguments("workflow_decide", base),
            "MISSING_REQUIRED_ARGUMENT:question,topic",
        )
        self.assertEqual(
            pfc_gateway.validate_tool_arguments(
                "workflow_decide",
                {
                    **base,
                    "topic": "P1.研究对象",
                    "question": "选择研究载体",
                },
            ),
            None,
        )

    def test_task_id_is_optional_because_the_gateway_supplies_it(self) -> None:
        self.assertIsNone(
            pfc_gateway.validate_tool_arguments(
                "workflow_status",
                {"state_dir": "state", "project_id": "p1"},
            )
        )

    def test_every_declared_gateway_tool_is_supported_by_all_adapters(self) -> None:
        declared = {tool["name"] for tool in pfc_gateway.TOOLS}
        for adapter_name in ("codex", "generic-mcp", "workbuddy"):
            adapter = json.loads(
                (
                    ROOT
                    / "host_adapters"
                    / adapter_name
                    / "adapter.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(set(adapter["supports_tools"]), declared)

    def test_workflow_decide_records_signed_user_answer(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
                Path(temp) / "workflow-state.key"
            )
            try:
                gateway = pfc_gateway.Gateway()
                base = {
                    "task_id": "decision-test",
                    "state_dir": temp,
                    "project_id": "p1",
                }
                gateway.workflow_create(base)
                proposed = gateway.workflow_decide({
                    **base,
                    "action": "propose",
                    "interaction_id": "i1",
                    "topic": "P1.研究对象",
                    "question": "选择载体",
                    "options": ["PFC3D"],
                })
                self.assertEqual(proposed["status"], "PASS")
                answered = gateway.workflow_decide({
                    **base,
                    "action": "answer",
                    "interaction_id": "i1",
                    "response": "PFC3D",
                })
                self.assertEqual(answered["status"], "PASS")
                self.assertEqual(
                    answered["result"]["decision"]["status"],
                    "CONFIRMED",
                )
            finally:
                if previous is None:
                    os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
                else:
                    os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = previous

    def test_generic_advance_requires_signed_stage_decisions(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
                Path(temp) / "workflow-state.key"
            )
            try:
                gateway = pfc_gateway.Gateway()
                base = {
                    "task_id": "advance-test",
                    "state_dir": temp,
                    "project_id": "p1",
                }
                gateway.workflow_create(base)
                object_path = Path(temp) / "object.json"
                object_path.write_text("{}", encoding="utf-8")
                for object_type in (
                    "research_question",
                    "hypothesis",
                    "evidence_requirements",
                ):
                    gateway.workflow_bind({
                        **base,
                        "object_type": object_type,
                        "object_ref": str(object_path),
                    })
                denied = gateway.workflow_advance({
                    **base,
                    "target_state": "RESEARCH_PLANNING",
                })
                self.assertEqual(denied["status"], "FAIL")
                self.assertIn("WORKFLOW_DECISIONS_INCOMPLETE", denied["error"])

                topics = (
                    "材料对象",
                    "科学问题",
                    "验证基准",
                    "实验类型",
                    "仿真维度",
                    "观测通道",
                    "对照与反证",
                    "几何量级",
                )
                for index, topic in enumerate(topics):
                    interaction_id = "p1-%d" % index
                    gateway.workflow_decide({
                        **base,
                        "action": "propose",
                        "interaction_id": interaction_id,
                        "topic": topic,
                        "question": topic,
                    })
                    gateway.workflow_decide({
                        **base,
                        "action": "answer",
                        "interaction_id": interaction_id,
                        "response": "已确认",
                    })
                review = Path(temp) / "re_design_review_p1.json"
                review.write_text(
                    json.dumps(
                        {
                            "schema": "pfc.re.design_review/1.0",
                            "stage": "P1",
                            "capability_baseline": {"M1_M6": "NOT_IMPLEMENTED"},
                            "slots": [
                                {"topic": topic, "verdict": "PASS"}
                                for topic in topics
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                bound = gateway.workflow_bind({
                    **base,
                    "object_type": "re_design_review",
                    "object_ref": str(review),
                })
                self.assertEqual(bound["status"], "PASS", bound)
                advanced = gateway.workflow_advance({
                    **base,
                    "target_state": "RESEARCH_PLANNING",
                })
                self.assertEqual(advanced["status"], "PASS", advanced)
                self.assertEqual(advanced["workflow"]["state"], "RESEARCH_PLANNING")
                self.assertEqual(
                    advanced["workflow"]["transition_receipt"]["to_state"],
                    "RESEARCH_PLANNING",
                )
            finally:
                if previous is None:
                    os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
                else:
                    os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = previous

    def test_workflow_status_returns_deterministic_stage_entry_plan(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
                Path(temp) / "workflow-state.key"
            )
            try:
                gateway = pfc_gateway.Gateway()
                base = {
                    "task_id": "status-plan-test",
                    "state_dir": temp,
                    "project_id": "p1",
                }
                gateway.workflow_create(base)
                result = gateway.workflow_status(base)
                plan = result["stage_entry_plan"]
                self.assertEqual(plan["from_state"], "PROJECT_READY")
                self.assertEqual(plan["target_state"], "RESEARCH_PLANNING")
                self.assertEqual(plan["status"], "BLOCKED")
                self.assertEqual(
                    plan["missing_objects"],
                    [
                        "research_question",
                        "hypothesis",
                        "evidence_requirements",
                    ],
                )
            finally:
                if previous is None:
                    os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
                else:
                    os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = previous

    def test_generic_advance_cannot_write_technical_states(self) -> None:
        result = pfc_gateway.Gateway().workflow_advance({
            "state_dir": tempfile.gettempdir(),
            "project_id": "p1",
            "target_state": "DATA_READY",
        })
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(
            result["error"],
            "WORKFLOW_ADVANCE_REQUIRES_VERIFICATION_SERVICE",
        )

    def test_finalize_auto_invokes_run_data_verification(self) -> None:
        gateway = pfc_gateway.Gateway()
        with mock.patch.object(
            gateway,
            "_guarded_formal_operation",
            return_value={
                "status": "PASS",
                "operation_receipt": {"receipt_id": "op-test"},
            },
        ), mock.patch.object(
            gateway,
            "_hl",
            return_value={"status": "PASS", "delivery": "delivery"},
        ), mock.patch(
            "pfc_gateway.OperationReceiptStore",
        ) as receipt_store, mock.patch(
            "pfc_gateway.VerificationService",
        ) as service:
            receipt_store.return_value.finish.return_value = {
                "receipt_id": "op-test",
                "status": "SUCCEEDED",
            }
            service.return_value.verify_run_data.return_value = {
                "status": "PASS",
                "state": "DATA_READY",
            }
            result = gateway.hl_finalize_run({
                "state_dir": "state",
                "project_id": "p1",
                "project": "project",
                "run_id": "run1",
                "authorization_credential": "credential",
            })
        self.assertEqual(result["status"], "PASS")
        service.return_value.verify_run_data.assert_called_once_with(
            project="project",
            run_id="run1",
            delivery="delivery",
            trigger_receipts=["op-test"],
        )

    def test_formal_operation_receipt_records_start_and_success(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
                Path(temp) / "workflow-state.key"
            )
            try:
                gateway = pfc_gateway.Gateway()
                base = {
                    "task_id": "receipt-test",
                    "state_dir": temp,
                    "project_id": "p1",
                }
                gateway.workflow_create(base)
                result = gateway._run_formal_operation(
                    base,
                    operation="test.operation",
                    expected_states={"PROJECT_READY"},
                    credential_required=False,
                    action=lambda: {
                        "status": "PASS",
                        "output": str(Path(temp) / "artifact.json"),
                    },
                )
                self.assertEqual(result["status"], "PASS")
                receipt_path = Path(result["operation_receipt"]["record_path"])
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                pfc_gateway.verify_record(receipt)
                self.assertEqual(receipt["status"], "SUCCEEDED")
                self.assertEqual(receipt["verification_status"], "NOT_REQUIRED")
                self.assertEqual(
                    receipt["output_refs"],
                    [str(Path(temp) / "artifact.json")],
                )
            finally:
                if previous is None:
                    os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
                else:
                    os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = previous

    def test_prepared_run_allows_next_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
                Path(temp) / "workflow-state.key"
            )
            try:
                gateway = pfc_gateway.Gateway()
                base = {
                    "task_id": "prepare-receipt-test",
                    "state_dir": temp,
                    "project_id": "p1",
                }
                gateway.workflow_create(base)
                result = gateway._run_formal_operation(
                    base,
                    operation="run.prepare",
                    expected_states={"PROJECT_READY"},
                    credential_required=False,
                    success_statuses={"PASS", "AGENT_ACTION_REQUIRED"},
                    action=lambda: {
                        "status": "AGENT_ACTION_REQUIRED",
                        "error": None,
                    },
                )
                self.assertEqual(result["status"], "AGENT_ACTION_REQUIRED")
                receipt = result["operation_receipt"]
                self.assertEqual(receipt["status"], "SUCCEEDED")
                self.assertEqual(receipt["verification_status"], "NOT_REQUIRED")
                self.assertIsNone(receipt["error"])
                executed = gateway._run_formal_operation(
                    base,
                    operation="run.execute",
                    expected_states={"PROJECT_READY"},
                    credential_required=False,
                    action=lambda: {"status": "PASS"},
                )
                self.assertEqual(executed["status"], "PASS")
            finally:
                if previous is None:
                    os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
                else:
                    os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = previous

    def test_post_action_verification_failure_records_partial_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
                Path(temp) / "workflow-state.key"
            )
            try:
                gateway = pfc_gateway.Gateway()
                base = {
                    "task_id": "partial-test",
                    "state_dir": temp,
                    "project_id": "p1",
                }
                gateway.workflow_create(base)

                def fail_verification(
                    _: dict,
                    __: list[str],
                ) -> dict:
                    raise ValueError("artifact hash mismatch")

                result = gateway._run_formal_operation(
                    base,
                    operation="test.verified_operation",
                    expected_states={"PROJECT_READY"},
                    credential_required=False,
                    action=lambda: {
                        "status": "PASS",
                        "output": str(Path(temp) / "artifact.json"),
                    },
                    verifier=fail_verification,
                )
                self.assertEqual(result["status"], "FAIL")
                self.assertTrue(result["executed_unrecorded"])
                receipt = result["operation_receipt"]
                self.assertEqual(receipt["status"], "PARTIAL")
                self.assertEqual(receipt["verification_status"], "FAILED")
            finally:
                if previous is None:
                    os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
                else:
                    os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = previous

    def test_formal_hl_wrong_stage_is_rejected_before_action(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get("PFC_WORKFLOW_INTEGRITY_KEY_FILE")
            os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
                Path(temp) / "workflow-state.key"
            )
            try:
                gateway = pfc_gateway.Gateway()
                base = {
                    "task_id": "guard-test",
                    "state_dir": temp,
                    "project_id": "p1",
                    "project": temp,
                    "run_id": "r1",
                    "authorization_credential": str(
                        Path(temp) / "credential.json"
                    ),
                }
                gateway.workflow_create(base)
                with mock.patch.object(gateway, "_hl") as action:
                    result = gateway.hl_prepare_run({
                        **base,
                        "case_id": 0,
                        "instance_id": "pfc3d_9001",
                    })
                self.assertEqual(result["status"], "FAIL")
                self.assertIn("WORKFLOW_STAGE_INVALID", result["error"])
                action.assert_not_called()
            finally:
                if previous is None:
                    os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
                else:
                    os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = previous

    def test_sv_analyze_auto_invokes_analysis_verification(self) -> None:
        gateway = pfc_gateway.Gateway()
        with mock.patch.object(
            gateway,
            "_guarded_formal_operation",
            return_value={
                "status": "PASS",
                "operation_receipt": {"receipt_id": "op-test"},
            },
        ), mock.patch(
            "pfc_gateway._run_script",
            return_value={"status": "GENERATED"},
        ), mock.patch(
            "pfc_gateway.OperationReceiptStore",
        ) as receipt_store, mock.patch(
            "pfc_gateway.VerificationService",
        ) as service:
            receipt_store.return_value.finish.return_value = {
                "receipt_id": "op-test",
                "status": "SUCCEEDED",
            }
            service.return_value.verify_analysis.return_value = {
                "status": "PASS",
                "state": "ANALYSIS_READY",
            }
            result = gateway.sv_analyze({
                "state_dir": "state",
                "project_id": "p1",
                "input": "delivery",
                "output": "analysis",
            })
        self.assertEqual(result["status"], "PASS")
        service.return_value.verify_analysis.assert_called_once_with(
            delivery="delivery",
            analysis="analysis",
            trigger_receipts=["op-test"],
        )

    def test_re_register_auto_invokes_evidence_verification(self) -> None:
        gateway = pfc_gateway.Gateway()
        with mock.patch.object(
            gateway,
            "_guarded_formal_operation",
            return_value={
                "status": "PASS",
                "operation_receipt": {"receipt_id": "op-test"},
            },
        ), mock.patch(
            "pfc_gateway._run_script",
            return_value={"status": "PASS"},
        ), mock.patch(
            "pfc_gateway.OperationReceiptStore",
        ) as receipt_store, mock.patch(
            "pfc_gateway.VerificationService",
        ) as service:
            receipt_store.return_value.finish.return_value = {
                "receipt_id": "op-test",
                "status": "SUCCEEDED",
            }
            service.return_value.verify_evidence.return_value = {
                "status": "PASS",
                "state": "EVIDENCE_REVIEW",
            }
            result = gateway.re_register({
                "state_dir": "state",
                "project_id": "p1",
                "delivery": "delivery",
                "analysis": "analysis",
                "cv_result": "cv.json",
                "ledger": "re.json",
                "summary": "summary.json",
                "mcp_task_id": "task1",
            })
        self.assertEqual(result["status"], "PASS")
        service.return_value.verify_evidence.assert_called_once_with(
            delivery="delivery",
            analysis="analysis",
            cv_result="cv.json",
            re_ledger="re.json",
            re_summary="summary.json",
            trigger_receipts=["op-test"],
        )


if __name__ == "__main__":
    unittest.main()
