from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pfc_gateway  # noqa: E402
from pfc_plugin.runtime import OperationReceiptStore  # noqa: E402
from pfc_plugin.workflow_integrity import verify_record  # noqa: E402


@contextmanager
def isolated_environment(temp: str):
    keys = {
        "PFC_WORKFLOW_INTEGRITY_KEY_FILE": str(Path(temp) / "workflow.key"),
        "PFC_WORKFLOW_DIR": "",
        "PFC_PROJECT_ROOTS": "",
    }
    with mock.patch.dict(os.environ, keys, clear=False):
        yield


class WorkflowReconcileTests(unittest.TestCase):
    def _pending_receipt(self, temp: str) -> dict:
        return OperationReceiptStore(temp, "p1").begin(
            operation="run.execute",
            workflow_state="PROJECT_READY",
            arguments={"project": temp, "run_id": "run-1"},
        )

    def test_resume_and_inspect_expose_the_interrupted_operation(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            gateway = pfc_gateway.Gateway()
            gateway.workflow_create({
                "state_dir": temp,
                "project_id": "p1",
            })
            receipt = self._pending_receipt(temp)

            status = gateway.workflow_status({
                "state_dir": temp,
                "project_id": "p1",
            })
            packet = status["resume_packet"]
            self.assertEqual(packet["status"], "PENDING_OPERATION")
            self.assertEqual(
                packet["next_action"],
                "reconcile_operation",
            )
            self.assertEqual(
                packet["next_tool_calls"],
                ["hl_run_status", "workflow_reconcile"],
            )
            self.assertEqual(
                packet["pending_operation_receipts"][0]["receipt_id"],
                receipt["receipt_id"],
            )
            self.assertIn(
                "resubmit_an_unreconciled_operation",
                packet["must_not"],
            )

            inspected = gateway.workflow_reconcile({
                "state_dir": temp,
                "project_id": "p1",
            })
            self.assertEqual(inspected["status"], "PASS")
            self.assertEqual(inspected["pending_count"], 1)
            item = inspected["receipts"][0]
            self.assertEqual(item["receipt_id"], receipt["receipt_id"])
            self.assertEqual(
                item["classification"],
                "RUN_STATUS_QUERY_REQUIRED",
            )
            self.assertIn("hl_run_status", inspected["next_tool_calls"])

    def test_partial_receipt_stays_pending_until_reconciled(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            store = OperationReceiptStore(temp, "p1")
            receipt_id = self._pending_receipt(temp)["receipt_id"]
            store.finish(receipt_id, status="PARTIAL", verification_status="FAILED")
            self.assertEqual(
                [(r["receipt_id"], r["status"]) for r in store.pending()],
                [(receipt_id, "PARTIAL")],
            )
            result = store.reconcile(receipt_id, disposition="MARK_FAILED", note="incomplete")
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(store.pending(), [])

    def test_record_closes_the_receipt_and_allows_the_next_operation(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            gateway = pfc_gateway.Gateway()
            gateway.workflow_create({
                "state_dir": temp,
                "project_id": "p1",
            })
            receipt = self._pending_receipt(temp)

            reconciled = gateway.workflow_reconcile({
                "state_dir": temp,
                "project_id": "p1",
                "action": "record",
                "receipt_id": receipt["receipt_id"],
                "disposition": "ABANDON",
                "note": "operator confirmed the run never started",
                "evidence": str(Path(temp) / "interrupt.log"),
            })
            self.assertEqual(reconciled["status"], "PASS")
            stored = json.loads(
                Path(reconciled["receipt"]["record_path"]).read_text(
                    encoding="utf-8"
                )
            )
            verify_record(stored)
            self.assertEqual(stored["status"], "FAIL")
            self.assertEqual(
                stored["verification_status"],
                "RECONCILED_ABANDON",
            )
            self.assertEqual(
                stored["reconciliation"]["disposition"],
                "ABANDON",
            )
            self.assertEqual(
                stored["reconciliation"]["evidence_refs"],
                [str(Path(temp) / "interrupt.log")],
            )
            self.assertEqual(
                OperationReceiptStore(temp, "p1").pending(),
                [],
            )

            status = gateway.workflow_status({
                "state_dir": temp,
                "project_id": "p1",
            })
            self.assertNotEqual(
                status["resume_packet"]["status"],
                "PENDING_OPERATION",
            )

    def test_record_requires_note_and_a_pending_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            gateway = pfc_gateway.Gateway()
            gateway.workflow_create({
                "state_dir": temp,
                "project_id": "p1",
            })
            receipt = self._pending_receipt(temp)

            missing_note = gateway.workflow_reconcile({
                "state_dir": temp,
                "project_id": "p1",
                "action": "record",
                "receipt_id": receipt["receipt_id"],
                "disposition": "ABANDON",
            })
            self.assertEqual(
                missing_note["error"],
                "RECONCILIATION_NOTE_REQUIRED",
            )

            first = gateway.workflow_reconcile({
                "state_dir": temp,
                "project_id": "p1",
                "action": "record",
                "receipt_id": receipt["receipt_id"],
                "disposition": "MARK_FAILED",
                "note": "run status could not be resolved",
            })
            self.assertEqual(first["status"], "PASS")

            second = gateway.workflow_reconcile({
                "state_dir": temp,
                "project_id": "p1",
                "action": "record",
                "receipt_id": receipt["receipt_id"],
                "disposition": "ABANDON",
                "note": "second attempt",
            })
            self.assertEqual(second["status"], "FAIL")
            self.assertIn(
                "OPERATION_RECEIPT_NOT_PENDING",
                second["error"],
            )

    def test_concurrent_gateways_cannot_both_start_a_formal_operation(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            base = {"state_dir": temp, "project_id": "p1"}
            pfc_gateway.Gateway().workflow_create(base)
            barrier = threading.Barrier(2, timeout=10)

            def start(_):
                gateway = pfc_gateway.Gateway()
                barrier.wait()
                return gateway._guarded_formal_operation(
                    base, operation="run.prepare", expected_states={"PROJECT_READY"},
                    credential_required=False,
                )

            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(start, range(2)))
            self.assertCountEqual(
                [item.get("error", item["status"]) for item in results],
                ["PASS", "WORKFLOW_RECONCILIATION_REQUIRED"],
            )
            self.assertEqual(len(OperationReceiptStore(temp, "p1").pending()), 1)

    def test_formal_operation_and_verification_are_blocked_while_pending(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            gateway = pfc_gateway.Gateway()
            gateway.workflow_create({
                "state_dir": temp,
                "project_id": "p1",
            })
            self._pending_receipt(temp)
            base = {"state_dir": temp, "project_id": "p1"}

            blocked = gateway._run_formal_operation(
                base,
                operation="run.prepare",
                expected_states={"PROJECT_READY"},
                credential_required=False,
                action=lambda: {"status": "PASS"},
            )
            self.assertEqual(blocked["status"], "FAIL")
            self.assertEqual(
                blocked["error"],
                "WORKFLOW_RECONCILIATION_REQUIRED",
            )
            self.assertEqual(
                blocked["next_tool_calls"],
                ["workflow_reconcile"],
            )

            verify_blocked = gateway.workflow_verify({
                **base,
                "kind": "run_data",
                "project": temp,
                "run_id": "run-1",
                "package": temp,
            })
            self.assertEqual(
                verify_blocked["error"],
                "WORKFLOW_RECONCILIATION_REQUIRED",
            )


if __name__ == "__main__":
    unittest.main()
