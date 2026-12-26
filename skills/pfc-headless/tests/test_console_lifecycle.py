import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from console_runtime import ConsoleRuntime, ConsoleRuntimeError
from pfc_headless.common import HeadlessError, atomic_write_json, read_json
from pfc_headless.connection_cleanup import inspect_connection
from pfc_headless.contracts import make_instance
from pfc_headless.controlled_execution import policy_execution_scope
from pfc_headless.instance import identity_fingerprint, instance_dir, list_instances, stop_instance
from pfc_headless.project import init_project


class ConsoleLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = init_project(Path(tmp.name) / "project", name="test", project_id="p1")
        self.name = "pfc3d_9001"
        root = instance_dir(self.project, self.name)
        self.registry = root / "instance.json"
        self.runtime = root / ".pfc-console/runtime.json"
        engine = root / "console.exe"
        record = make_instance(instance_id=self.name, engine_type="PFC3D_CONSOLE",
                               executable_path=str(engine), pid=123, bridge_port=9001,
                               bootstrap_path=str(root / ".pfc-console/bridge_bootstrap.py"),
                               state="READY")
        atomic_write_json(self.registry, dict(record, workdir=str(root)))
        atomic_write_json(self.runtime, {"pid": 123, "port": 9001, "instance_id": self.name,
                                         "engine": str(engine), "process_create_time": 10})
        self.enterContext(patch("console_runtime.find_console_engine", return_value=engine))
        self.enterContext(patch("console_runtime.classify_console_executable", return_value={"dimension": 3}))
        self.process = self.enterContext(patch("psutil.Process", side_effect=psutil.NoSuchProcess(123)))
        self.listener = self.enterContext(patch("console_runtime._port_has_listener", return_value=False))
        self.interrupt = self.enterContext(patch.object(ConsoleRuntime, "_interrupt_active_tasks"))

    def test_status_is_read_only_and_stop_reconciles_missing_process(self):
        status = inspect_connection(self.project, self.name)
        self.assertEqual(status["state"], "STALE")
        self.assertEqual(list_instances(self.project)[0]["state"], "STALE")
        self.assertFalse(status["has_live_process"])
        self.assertEqual(read_json(self.registry)["state"], "READY")
        with policy_execution_scope("instance.stop"):
            result = stop_instance(self.project, self.name)
        self.assertEqual(result["method"], "already_exited")
        self.assertTrue(result["port_released"])
        self.assertIsNone(result["saved_model"])
        self.assertEqual(read_json(self.runtime)["status"], "STOPPED")
        self.assertEqual(read_json(self.registry)["state"], "STOPPED")
        self.interrupt.assert_not_called()

    def test_occupied_port_blocks_reconciliation(self):
        self.listener.return_value = True
        with policy_execution_scope("instance.stop"), self.assertRaisesRegex(ConsoleRuntimeError, "port"):
            stop_instance(self.project, self.name)
        self.assertEqual(read_json(self.registry)["state"], "READY")
        self.interrupt.assert_not_called()

    def test_mismatched_records_block_reconciliation(self):
        atomic_write_json(self.runtime, dict(read_json(self.runtime), pid=999))
        with policy_execution_scope("instance.stop"), self.assertRaisesRegex(
            HeadlessError, "INSTANCE_IDENTITY_MISMATCH"
        ):
            stop_instance(self.project, self.name)
        self.process.assert_not_called()
        self.assertEqual(read_json(self.registry)["state"], "READY")

    def test_live_pid_and_reused_pid_are_distinguished(self):
        record = read_json(self.registry)
        details = {"pid": 123, "executable": record["executable_path"], "create_time": 10,
                   "command_line": ["console.exe", "--run", record["bootstrap_path"]]}
        record["identity_fingerprint"] = identity_fingerprint(
            details, instance_id=self.name, engine_type=record["engine_type"], bridge_port=9001,
        )
        atomic_write_json(self.registry, record)
        with patch.object(ConsoleRuntime, "_process_details", return_value=details):
            self.assertTrue(inspect_connection(self.project, self.name)["has_live_process"])
            details["create_time"] = 11
            self.assertEqual(inspect_connection(self.project, self.name)["state"], "UNKNOWN")
            with policy_execution_scope("instance.stop"), self.assertRaisesRegex(
                ConsoleRuntimeError, "creation time mismatch"
            ):
                stop_instance(self.project, self.name)
        self.interrupt.assert_not_called()

    def test_access_denied_is_not_process_exit(self):
        self.process.side_effect = psutil.AccessDenied(123)
        status = inspect_connection(self.project, self.name)
        self.assertEqual(status["state"], "UNKNOWN")
        self.assertIsNone(status["has_live_process"])
        with policy_execution_scope("instance.stop"), self.assertRaises(ConsoleRuntimeError):
            stop_instance(self.project, self.name)
        self.assertEqual(read_json(self.registry)["state"], "READY")
        self.interrupt.assert_not_called()

    def test_graceful_exit_keeps_save_receipt(self):
        details = {"pid": 123, "create_time": 10}
        receipt = {"saved_model": "test.sav", "saved_model_bytes": 42}
        with (
            patch.object(ConsoleRuntime, "process_identity", return_value=details),
            patch.object(ConsoleRuntime, "_save_model", return_value=receipt),
            patch("console_runtime.BridgeClient.execute_code"),
            policy_execution_scope("instance.stop"),
        ):
            self.interrupt.return_value = []
            result = stop_instance(self.project, self.name)
        self.assertTrue(result["native_graceful_exit_claimed"])
        self.assertEqual(read_json(self.registry)["stop_result"]["saved_model_bytes"], 42)
