import csv
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import hl_gateway_adapter as gateway


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.receipt = self.base / "metadata" / "gateway_execute_task.json"
        self.receipt.parent.mkdir()
        self.args = types.SimpleNamespace(project=self.base, run_id="r1")
        self.project = Mock()
        self.project.run_root.return_value = self.base
        self.before = dict(run_id="r1", task_status="PREPARED", instance_id="pfc2d_9001",
                           mcp_connection_id=None, instance_identity_fingerprint=None)
        self.bound = dict(self.before, mcp_connection_id="bound", instance_identity_fingerprint="fp")
        self.project.get_run.side_effect = [self.before, self.bound]
        for obj, name, value in [
            (gateway.Project, "open", Mock(return_value=self.project)),
            (gateway, "execution_dispatch", lambda args, execute: execute()),
            (gateway, "prepare_planned_run", Mock(return_value={"mcp_operation":{"arguments":{}}})),
            (gateway, "_mcp_call", Mock(return_value={"task_id":"t1"})),
            (gateway, "attach_task", Mock(return_value={"run":{"mcp_task_id":"t1"},"mcp_evidence":{}})),
        ]:
            manager = patch.object(obj, name, value)
            manager.start()
            self.addCleanup(manager.stop)

    def test_receipt_uses_verified_identity_after_preparation(self):
        gateway.execute_run(self.args)
        data = json.loads(self.receipt.read_text(encoding="utf8"))
        self.assertEqual((data["connection_id"],data["identity_fingerprint"]), ("bound","fp"))
        gateway._mcp_call.assert_called_once()

    def test_failed_attachment_does_not_rewrite_or_replay(self):
        original = b'{"connection_id":"old","task_id":"t0"}'
        self.receipt.write_bytes(original)
        gateway.attach_task.side_effect = gateway.HeadlessError("stale")
        with self.assertRaises(gateway.HeadlessError):
            gateway.execute_run(self.args)
        gateway._mcp_call.assert_not_called()
        self.assertEqual(self.receipt.read_bytes(),original)

    def test_unknown_submission_is_never_dispatched_twice(self):
        gateway._mcp_call.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            gateway.execute_run(self.args)
        self.project.get_run.side_effect = None
        self.project.get_run.return_value = self.bound
        with self.assertRaisesRegex(gateway.HeadlessError, "UNKNOWN"):
            gateway.execute_run(self.args)
        gateway._mcp_call.assert_called_once()

    def load_capture(self,engine):
        with patch.dict(sys.modules, itasca=engine):
            spec = importlib.util.spec_from_file_location(
                "capture_under_test", gateway.HEADLESS_SCRIPTS / "capture_case.py")
            capture = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(capture)
            return capture

    def test_cycle_summary_opt_in_and_nonfinite(self):
        fish = Mock()
        capture = self.load_capture(types.SimpleNamespace(fish=fish))
        fish.has.return_value = False
        self.assertEqual(capture.cycle_quality(), {})
        fish.has.return_value = True
        fish.get.return_value = float("nan")
        with self.assertRaisesRegex(RuntimeError,"Invalid cycle observer"):
            capture.cycle_quality()
        fish.get.return_value = 0
        self.assertIn("max_high",capture.cycle_quality())

    def test_stream_native_history_without_tolist(self):
        class Values:
            shape = (2,2)
            def __iter__(self):
                yield 11,2.5
                yield 10,1.0
        engine = types.SimpleNamespace(history=types.SimpleNamespace(get=lambda name: Values()))
        capture = self.load_capture(engine)
        data = capture.read_histories({"history_names":["HL_y"]})
        self.assertEqual(capture.publish_native_histories(self.base,data),2)
        f = self.base / "native_histories.csv"
        with f.open(encoding="utf8") as handle:
            self.assertEqual([int(r["cycle"]) for r in csv.DictReader(handle)], [11,10])
        from standardize.converter import _native_history_channels
        arrays, channels = _native_history_channels({"input_files":[{"path":str(f)}]},self.base)
        self.assertEqual(len(channels),1)
        self.assertEqual(arrays["native_hl_y_value"].tolist(),[1.,2.5])
        self.assertEqual(arrays["native_hl_y_value_abscissa"].tolist(),[10.,11.])



    def test_parent_target_cannot_authorize_child(self):
        from pfc_headless import execution_authorization as auth
        args = types.SimpleNamespace(run_id="child", authorization_credential="permit")
        grant = {"binding":{"target":"pfc2d_9001/parent"}}
        with patch.object(auth,"authorize"), patch.object(auth,"load_credential_file",return_value=grant):
            with self.assertRaisesRegex(gateway.HeadlessError, "TARGET_MISMATCH"):
                auth.execution_dispatch(args, self.fail)

    def test_split_history_file_preserves_order(self):
        from standardize.converter import _native_history_channels
        path = self.base/"native_force.csv"
        path.write_text("cycle_or_step,value\n20,1.5\n10,-1\n",encoding="utf8")
        arrays, channels = _native_history_channels({"input_files":[{"path":str(path)}]},self.base)
        self.assertEqual(len(channels),1)
        self.assertEqual(arrays["native_1_value_abscissa"].tolist(),[20.,10.])
        self.assertEqual(arrays["native_1_value"].tolist(),[1.5,-1.])
