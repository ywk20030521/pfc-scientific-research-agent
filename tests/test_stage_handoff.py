from __future__ import annotations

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
from pfc_plugin.decision_ledger import DecisionLedgerStore  # noqa: E402
from pfc_plugin.runtime import WorkflowStore  # noqa: E402
from pfc_plugin.workflow_integrity import sign_record  # noqa: E402


@contextmanager
def isolated_environment(temp: str):
    keys = {
        "PFC_WORKFLOW_INTEGRITY_KEY_FILE": str(Path(temp) / "workflow.key"),
        "PFC_WORKFLOW_DIR": "",
        "PFC_PROJECT_ROOTS": "",
    }
    with mock.patch.dict(os.environ, keys, clear=False):
        yield


class StageHandoffTests(unittest.TestCase):
    def test_status_and_formal_operation_return_the_next_stage(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            gateway = pfc_gateway.Gateway()
            gateway.workflow_create({
                "state_dir": temp,
                "project_id": "p1",
            })

            status = gateway.workflow_status({
                "state_dir": temp,
                "project_id": "p1",
            })
            handoff = status["stage_handoff"]
            self.assertEqual(handoff["state"], "PROJECT_READY")
            self.assertEqual(handoff["display_stage"], "P1")
            self.assertEqual(handoff["target_state"], "RESEARCH_PLANNING")
            self.assertTrue(handoff["next_tool_calls"])

            operated = gateway._run_formal_operation(
                {"state_dir": temp, "project_id": "p1"},
                operation="test.handoff",
                expected_states={"PROJECT_READY"},
                credential_required=False,
                action=lambda: {
                    "status": "PASS",
                    "output": str(Path(temp) / "artifact.json"),
                },
            )
            self.assertEqual(operated["status"], "PASS")
            self.assertIn("stage_handoff", operated)
            self.assertEqual(
                operated["stage_handoff"]["state"],
                "PROJECT_READY",
            )

    def test_recovery_requires_a_confirmed_recovery_permit(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            gateway = pfc_gateway.Gateway()
            gateway.workflow_create({
                "state_dir": temp,
                "project_id": "p1",
            })
            store = WorkflowStore(temp, project_id="p1")
            record = json.loads(
                store.record_path.read_text(encoding="utf-8")
            )
            record["state"] = "RECOVERY_REQUIRED"
            store.record_path.write_text(
                json.dumps(
                    sign_record(record),
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            base = {"state_dir": temp, "project_id": "p1"}

            denied = gateway.workflow_advance({
                **base,
                "target_state": "SIMULATION_READY",
            })
            self.assertEqual(denied["status"], "FAIL")
            self.assertEqual(
                denied["error"],
                "WORKFLOW_RECOVERY_PERMIT_REQUIRED",
            )
            self.assertEqual(
                denied["next_tool_calls"],
                ["workflow_decide"],
            )

            ledger = DecisionLedgerStore(temp, "p1")
            proposed = ledger.propose(
                topic="恢复条件与旧 Run 处置",
                question="是否允许在旧 Run 关闭后恢复？",
                decision_kind="RECOVERY_PERMIT",
            )
            ledger.answer(
                interaction_id=proposed["decision"]["interaction_id"],
                response="允许，旧 Run 关闭",
                decision_status="CONFIRMED",
                channel="test",
                source="USER_INPUT",
            )

            allowed_past_permit = gateway.workflow_advance({
                **base,
                "target_state": "SIMULATION_READY",
            })
            self.assertNotEqual(
                allowed_past_permit.get("error"),
                "WORKFLOW_RECOVERY_PERMIT_REQUIRED",
            )

    def test_pending_receipt_blocks_a_stage_advance(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            gateway = pfc_gateway.Gateway()
            gateway.workflow_create({
                "state_dir": temp,
                "project_id": "p1",
            })
            pfc_gateway.OperationReceiptStore(temp, "p1").begin(
                operation="run.execute",
                workflow_state="PROJECT_READY",
            )
            result = gateway.workflow_advance({
                "state_dir": temp,
                "project_id": "p1",
                "target_state": "RESEARCH_PLANNING",
            })
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(
                result["error"],
                "WORKFLOW_RECONCILIATION_REQUIRED",
            )


if __name__ == "__main__":
    unittest.main()
