from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin import stage_policy  # noqa: E402
from pfc_plugin.layout import resource  # noqa: E402


def _workflow(state: str, *, objects: dict[str, dict] | None = None) -> dict:
    return {
        "state": state,
        "record_version": 4,
        "objects": objects or {},
    }


def _confirmed(topic: str, kind: str = "SCIENTIFIC_APPROVAL") -> dict:
    return {
        "topic": topic,
        "status": "CONFIRMED",
        "decision_kind": kind,
        "user_response": {"source": "USER_INPUT", "confirmed": True},
    }


class StageContinuityTests(unittest.TestCase):
    def test_stage_order_follows_normal_transitions_only(self) -> None:
        machine = json.loads(
            (resource(ROOT, "workflow") / "state_machine.json").read_text(encoding="utf-8")
        )
        current = machine["initial_state"]
        for index in range(8):
            self.assertEqual(stage_policy.state_index(current), index)
            targets = [
                name for name, rule in machine["transitions"][current].items()
                if rule.get("validators")
            ]
            self.assertEqual(len(targets), int(index < 7))
            self.assertEqual(stage_policy.next_state(current), next(iter(targets), None))
            if targets:
                current = targets[0]
        self.assertEqual(current, "REPORT_READY")
        self.assertIsNone(stage_policy.next_state("RECOVERY_REQUIRED"))
        self.assertIsNone(stage_policy.state_index("CANCELLED"))

    def test_p1_plan_names_only_missing_scientific_decisions(self) -> None:
        plan = stage_policy.build_stage_entry_plan(
            current_state="RESEARCH_PLANNING",
            target_state="CALIBRATION_READY",
            workflow=_workflow(
                "RESEARCH_PLANNING",
                objects={"calibration_plan": {"verified": True}},
            ),
            decisions=[],
            root=ROOT,
        )
        self.assertEqual(plan["status"], "NEEDS_USER")
        self.assertEqual(plan["display_stage"], "P2")
        self.assertTrue(plan["required_user_decisions"])
        self.assertIn(
            "强度目标",
            plan["required_user_decisions"],
        )
        self.assertEqual(plan["next_tool_calls"], ["workflow_decide"])
        self.assertFalse(
            any("是否进入" in str(item) for item in plan["required_user_decisions"])
        )

    def test_p1_plan_is_ready_without_a_generic_continue_question(self) -> None:
        required = [
            "强度目标",
            "几何尺寸",
            "粘结模型",
            "标定参数",
            "参数方案",
            "成模工艺",
            "接触",
            "颗粒尺度",
            "稳定性判据",
        ]
        plan = stage_policy.build_stage_entry_plan(
            current_state="RESEARCH_PLANNING",
            target_state="CALIBRATION_READY",
            workflow=_workflow(
                "RESEARCH_PLANNING",
                objects={"calibration_plan": {"verified": True}},
            ),
            decisions=[_confirmed(topic) for topic in required],
            root=ROOT,
        )
        self.assertEqual(plan["status"], "READY")
        self.assertEqual(plan["required_user_decisions"], [])
        self.assertEqual(plan["next_tool_calls"], ["cv_calibrate"])
        self.assertEqual(plan["authorization_required"], False)
        self.assertTrue(plan["idempotency_key"].startswith("RESEARCH_PLANNING->CALIBRATION_READY:"))

    def test_plan_exposes_one_related_question_group(self) -> None:
        plan = stage_policy.build_stage_entry_plan(
            current_state="RESEARCH_PLANNING",
            target_state="CALIBRATION_READY",
            workflow=_workflow(
                "RESEARCH_PLANNING",
                objects={"calibration_plan": {"verified": True}},
            ),
            decisions=[],
            root=ROOT,
        )
        self.assertEqual(
            plan["next_question_group"],
            ["强度目标", "几何尺寸"],
        )
        self.assertEqual(len(plan["next_question_group"]), 2)
        self.assertIn("标定参数", plan["skipped_conditional"])
        self.assertTrue(plan["mandatory_missing"])

    def test_plan_blocks_when_a_required_object_is_missing(self) -> None:
        plan = stage_policy.build_stage_entry_plan(
            current_state="CALIBRATION_READY",
            target_state="SIMULATION_READY",
            workflow=_workflow("CALIBRATION_READY"),
            decisions=[],
            root=ROOT,
        )
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(
            plan["missing_objects"],
            ["model", "parameter_set", "run_config"],
        )
        self.assertEqual(plan["next_tool_calls"], ["workflow_bind"])

    def test_p3_resume_requires_permit_and_queries_pending_operation(self) -> None:
        workflow = _workflow(
            "SIMULATION_READY",
            objects={
                "model": {"verified": True},
                "parameter_set": {"verified": True},
                "run_config": {"verified": True},
            },
        )
        ready = stage_policy.build_resume_packet(
            "SIMULATION_READY",
            workflow,
            [],
            root=ROOT,
        )
        self.assertEqual(ready["status"], "READY_FOR_P3_OPERATION")
        self.assertEqual(ready["next_action"], "prepare_operation_permit")
        self.assertTrue(ready["operation_permit_required"])

        pending = stage_policy.build_resume_packet(
            "SIMULATION_READY",
            workflow,
            [],
            pending_operations=[{
                "receipt_id": "op-1",
                "operation": "run.execute",
                "status": "STARTED",
            }],
            root=ROOT,
        )
        self.assertEqual(pending["status"], "PENDING_OPERATION")
        self.assertEqual(pending["next_action"], "reconcile_operation")
        self.assertEqual(pending["next_tool_calls"], ["workflow_reconcile"])
        self.assertIn("submit_a_duplicate_operation", pending["must_not"])
        self.assertIn(
            "resubmit_an_unreconciled_operation",
            pending["must_not"],
        )

    def test_pending_operation_is_reported_in_every_stage(self) -> None:
        pending = stage_policy.build_resume_packet(
            "DATA_READY",
            _workflow(
                "DATA_READY",
                objects={"dataset": {"verified": True}},
            ),
            [],
            pending_operations=[{
                "receipt_id": "op-analysis",
                "operation": "analysis.run",
                "status": "STARTED",
            }],
            root=ROOT,
        )
        self.assertEqual(pending["status"], "PENDING_OPERATION")
        self.assertEqual(pending["next_action"], "reconcile_operation")
        self.assertEqual(pending["next_tool_calls"], ["workflow_reconcile"])
        self.assertIsNone(pending["stage_entry_plan"])
        self.assertFalse(pending["operation_permit_required"])

    def test_resume_packet_only_names_real_gateway_tools(self) -> None:
        ready = stage_policy.build_resume_packet(
            "SIMULATION_READY",
            _workflow(
                "SIMULATION_READY",
                objects={
                    "model": {"verified": True},
                    "parameter_set": {"verified": True},
                    "run_config": {"verified": True},
                },
            ),
            [],
            root=ROOT,
        )
        self.assertEqual(
            ready["next_tool_calls"],
            ["workflow_decide", "execution_credential_issue"],
        )

        safety_stopped = stage_policy.build_resume_packet(
            "SAFETY_STOPPED",
            _workflow("SAFETY_STOPPED"),
            [],
            root=ROOT,
        )
        self.assertEqual(
            safety_stopped["status"],
            "TERMINAL_CANCELLATION_REQUIRED",
        )
        self.assertEqual(safety_stopped["target_state"], "CANCELLED")
        self.assertEqual(
            safety_stopped["next_tool_calls"],
            ["workflow_advance"],
        )
        self.assertNotIn(
            "ask_recovery_condition",
            safety_stopped["next_tool_calls"],
        )

        recovery = stage_policy.build_resume_packet(
            "RECOVERY_REQUIRED",
            _workflow("RECOVERY_REQUIRED"),
            [],
            root=ROOT,
        )
        self.assertEqual(
            recovery["next_tool_calls"],
            ["workflow_decide", "workflow_advance"],
        )
        self.assertEqual(recovery["target_state"], "SIMULATION_READY")

        blocked = stage_policy.build_resume_packet(
            "BLOCKED",
            _workflow("BLOCKED"),
            [],
            root=ROOT,
        )
        self.assertEqual(blocked["target_state"], "RECOVERY_REQUIRED")
        self.assertEqual(
            blocked["next_tool_calls"],
            ["workflow_advance"],
        )


if __name__ == "__main__":
    unittest.main()
