from __future__ import annotations

import contextlib
import io
import json
import os
import queue
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pfc_gateway  # noqa: E402
from pfc_plugin import workflow_integrity  # noqa: E402
from pfc_plugin.runtime import OperationReceiptStore  # noqa: E402


class LiveStatusTests(unittest.TestCase):
    def setUp(self):
        self.gateway = pfc_gateway.Gateway()
        self.worker = self.gateway.live_status
        self.addCleanup(self.worker.close)

    def test_probe_reuses_adapter_and_reopens_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("one", "two", "three"):
                path = str(Path(tmp) / name)
                response = self.gateway.call_tool("hl_run_status", {
                    "project": path, "run_id": "r", "live_probe": True,
                })["result"]
                self.assertEqual(response["status"], "FAIL")
                self.assertIn(name, response["error"])
                if name == "one":
                    process = self.worker._process
                self.assertIs(process, self.worker._process)
            with mock.patch.dict(os.environ, PFC_EXECUTION_BOUNDARY="different"):
                self.worker.query(tmp, "r", None)
                self.assertIsNot(process, self.worker._process)
                self.assertIsNotNone(process.poll())

    def test_timeout_discards_worker_without_replay(self):
        with mock.patch.object(self.worker, "_start", wraps=self.worker._start) as start:
            with mock.patch("queue.Queue.get", side_effect=queue.Empty):
                failed = self.worker.query("missing", "r", None, timeout=0.01)
            self.assertTrue(failed["outcome_unknown"])
            self.assertIsNone(self.worker._process)
            start.assert_called_once()

    def test_default_does_not_start_a_worker(self):
        with mock.patch("pfc_gateway._run_script", return_value={"status": "FAIL"}) as run:
            self.gateway.hl_run_status({"project": "p", "run_id": "r"})
            self.assertNotIn("--live-probe", run.call_args.args[1])
            self.assertIsNone(self.worker._process)


class IntegrityKeyCacheTests(unittest.TestCase):
    def test_repeated_loads_reuse_the_key(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get(workflow_integrity.KEY_FILE_ENV)
            key_path = Path(temp) / "workflow-state.key"
            os.environ[workflow_integrity.KEY_FILE_ENV] = str(key_path)
            try:
                first = workflow_integrity._load_key()
                second = workflow_integrity._load_key()
                self.assertEqual(first, second)
                self.assertGreaterEqual(len(first), 32)
            finally:
                if previous is None:
                    os.environ.pop(workflow_integrity.KEY_FILE_ENV, None)
                else:
                    os.environ[workflow_integrity.KEY_FILE_ENV] = previous

    def test_replaced_key_is_detected_and_invalidates_old_records(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get(workflow_integrity.KEY_FILE_ENV)
            key_path = Path(temp) / "workflow-state.key"
            os.environ[workflow_integrity.KEY_FILE_ENV] = str(key_path)
            try:
                original = workflow_integrity._load_key()
                record = workflow_integrity.sign_record({"project_id": "p1"})
                key_path.write_bytes(os.urandom(40))
                replacement = workflow_integrity._load_key()
                self.assertNotEqual(original, replacement)
                with self.assertRaises(workflow_integrity.WorkflowIntegrityError):
                    workflow_integrity.verify_record(record)
            finally:
                if previous is None:
                    os.environ.pop(workflow_integrity.KEY_FILE_ENV, None)
                else:
                    os.environ[workflow_integrity.KEY_FILE_ENV] = previous


class ResponseTrimTests(unittest.TestCase):
    def test_history_is_capped_in_responses_without_mutating_the_record(self) -> None:
        workflow = {
            "state": "SIMULATION_READY",
            "history": [{"event": str(index)} for index in range(30)],
        }
        trimmed = pfc_gateway._trim_workflow_history({
            "status": "PASS",
            "workflow": workflow,
            "assertions": [{"workflow": workflow}],
        })
        embedded = trimmed["workflow"]
        self.assertEqual(len(embedded["history"]), pfc_gateway.HISTORY_TAIL)
        self.assertEqual(embedded["history_total"], 30)
        self.assertTrue(embedded["history_truncated"])
        self.assertEqual(embedded["history"][-1]["event"], "29")
        self.assertEqual(len(trimmed["assertions"][0]["workflow"]["history"]), pfc_gateway.HISTORY_TAIL)
        self.assertEqual(len(workflow["history"]), 30)

    def test_short_history_is_returned_without_markers(self) -> None:
        workflow = {"state": "PROJECT_READY", "history": [{"event": "CREATE"}]}
        trimmed = pfc_gateway._trim_workflow_history({"workflow": workflow})
        self.assertEqual(trimmed["workflow"], workflow)
        self.assertNotIn("history_truncated", trimmed["workflow"])


class GatewayWireFormatTests(unittest.TestCase):
    def test_tools_call_text_is_utf8_and_compact(self) -> None:
        class StubGateway:
            def call_tool(self, name: str, args: dict) -> dict:
                return {"status": "PASS", "message": "材料对象与验证基准"}

        response = pfc_gateway._handle(
            StubGateway(),
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "workflow_status", "arguments": {}},
            },
        )
        text = response["result"]["content"][0]["text"]
        self.assertIn("材料对象与验证基准", text)
        self.assertNotIn("\\u", text)
        self.assertNotIn("\n", text)
        self.assertEqual(json.loads(text)["status"], "PASS")

    def test_write_message_keeps_non_ascii_characters(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            pfc_gateway._write_message({"status": "PASS", "message": "通过"})
        rendered = buffer.getvalue()
        self.assertIn("通过", rendered)
        self.assertNotIn("\\u", rendered)


class ReceiptArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp.name) / "state"
        self.previous = os.environ.get(workflow_integrity.KEY_FILE_ENV)
        os.environ[workflow_integrity.KEY_FILE_ENV] = str(
            Path(self.temp.name) / "workflow-state.key"
        )
        self.store = OperationReceiptStore(self.state_dir, "p1")

    def tearDown(self) -> None:
        if self.previous is None:
            os.environ.pop(workflow_integrity.KEY_FILE_ENV, None)
        else:
            os.environ[workflow_integrity.KEY_FILE_ENV] = self.previous
        self.temp.cleanup()

    def test_returned_receipt_matches_signed_record(self) -> None:
        for status in ("PASS", "FAIL", "PARTIAL"):
            with self.subTest(status=status):
                started = self.store.begin(operation="run.interrupt", workflow_state="SIMULATION_READY")
                result = self.store.finish(started["receipt_id"], status=status)
                stored = json.loads(Path(result.pop("record_path")).read_text(encoding="utf-8"))
                workflow_integrity.verify_record(stored)
                workflow_integrity.verify_record(result)
                self.assertEqual(result, stored)

    def test_reconciliation_returns_signed_failure(self) -> None:
        started = self.store.begin(operation="run.execute", workflow_state="SIMULATION_READY")
        result = self.store.reconcile(started["receipt_id"], disposition="MARK_FAILED", note="failed")
        stored = json.loads(Path(result.pop("record_path")).read_text(encoding="utf-8"))
        workflow_integrity.verify_record(result)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result, stored)

    def test_finished_receipts_leave_the_open_scan_path(self) -> None:
        receipt = self.store.begin(
            operation="analysis.run",
            workflow_state="DATA_READY",
        )
        closed = self.store.finish(receipt["receipt_id"], status="PASS")
        closed_path = Path(closed["record_path"])
        self.assertEqual(closed_path.parent, self.store.closed_directory)
        self.assertTrue(closed_path.is_file())
        self.assertFalse(Path(receipt["record_path"]).exists())
        self.assertEqual(self.store.pending(), [])

    def test_partial_receipts_stay_pending(self) -> None:
        receipt = self.store.begin(
            operation="analysis.run",
            workflow_state="DATA_READY",
        )
        partial = self.store.finish(receipt["receipt_id"], status="PARTIAL")
        self.assertEqual(Path(partial["record_path"]).parent, self.store.directory)
        self.assertEqual(len(self.store.pending()), 1)

    def test_legacy_closed_receipts_are_archived_on_scan(self) -> None:
        legacy = workflow_integrity.sign_record({
            "schema_version": "1.0.0",
            "receipt_id": "op-legacy",
            "project_id": "p1",
            "operation": "analysis.run",
            "status": "SUCCEEDED",
            "workflow_state": "ANALYSIS_READY",
            "output_refs": [],
            "verification_status": "NOT_REQUIRED",
            "error": None,
        })
        self.store.directory.mkdir(parents=True, exist_ok=True)
        legacy_path = self.store.directory / "op-legacy.json"
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")

        self.assertEqual(self.store.pending(), [])
        self.assertFalse(legacy_path.exists())
        self.assertTrue((self.store.closed_directory / "op-legacy.json").is_file())


if __name__ == "__main__":
    unittest.main()
