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

import pfc_gateway as gateway  # noqa: E402
from pfc_plugin import transition_validators  # noqa: E402
from pfc_plugin.runtime import OperationReceiptStore  # noqa: E402


class ProcessResultTests(unittest.TestCase):
    def run_script(self, code, text):
        process = subprocess.CompletedProcess([], code, text, "diagnostic")
        with mock.patch("subprocess.run", return_value=process):
            return gateway._run_script(Path("fixture.py"), [])

    def test_exit_code_overrides_reported_success(self):
        result = self.run_script(2, '{"status":"PASS","returncode":0}')
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["returncode"], 2)
        self.assertEqual(result["stderr"], "diagnostic")
        failed = self.run_script(1, '{"status":"FAIL","error":"NOT_READY"}')
        self.assertEqual(failed["error"], "NOT_READY")
        self.assertFalse(failed.get("outcome_unknown"))

    def test_invalid_output_never_reports_success(self):
        for output in ("", "log", "[]", "{}", '{"status":null}', '{"status":"  "}',
                       '{"status":"PASS","data":NaN}', '{"status":"PASS"}\n{"status":"FAIL"}'):
            with self.subTest(output=output):
                result = self.run_script(0, output)
                self.assertEqual(result["status"], "FAIL")
                self.assertEqual(result["error"], "INVALID_PROCESS_RESULT")
        self.assertEqual(self.run_script(0, '{"status":"GENERATED"}'), {"status": "GENERATED"})

    def test_child_transport_error_is_uncertain_even_with_explicit_failure(self):
        result = self.run_script(1, '{"status":"FAIL","error_type":"ConnectionError"}')
        self.assertTrue(result["outcome_unknown"])

    def test_watch_progress_does_not_hide_final_failure(self):
        process = subprocess.CompletedProcess(
            [], 0, '{"task_status":"running","run_id":"r1"}\n{\n"status":"FAIL","error":"STOPPED"\n}', ""
        )
        with mock.patch("subprocess.run", return_value=process):
            result = gateway._run_script(Path("bridge_session.py"), ["watch"])
        self.assertEqual(result["error"], "STOPPED")


class GatewayBoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(mock.patch.dict(os.environ, {
            "PFC_WORKFLOW_INTEGRITY_KEY_FILE": str(self.root / "workflow.key"),
        }))
        self.args = {"state_dir": str(self.root), "project_id": "p1"}
        self.gateway = gateway.Gateway()
        self.gateway.workflow_create(self.args)

    def test_uncertain_outcome_blocks_retry_until_reconciliation(self):
        store = OperationReceiptStore(self.root, "p1")
        for failure in (subprocess.TimeoutExpired("test", 1), ConnectionError("lost")):
            with self.subTest(failure=failure):
                kwargs = dict(operation="run.execute", expected_states={"PROJECT_READY"},
                              credential_required=False)
                with mock.patch("subprocess.run", side_effect=failure):
                    result = self.gateway._run_formal_operation(
                        self.args, **kwargs, action=lambda: gateway._run_script(Path("test"), [])
                    )
                self.assertEqual(result["status"], "FAIL")
                receipt = result["operation_receipt"]
                self.assertEqual(receipt["verification_status"], "UNKNOWN_OUTCOME")
                retry = mock.Mock()
                blocked = self.gateway._run_formal_operation(self.args, **kwargs, action=retry)
                retry.assert_not_called()
                self.assertEqual(blocked["error"], "WORKFLOW_RECONCILIATION_REQUIRED")
                store.reconcile(receipt["receipt_id"], disposition="ABANDON", note="fixture")

    def test_cli_and_gateway_reject_the_same_missing_decisions(self):
        source = self.root / "object.json"
        source.write_text("{}", encoding="utf-8")
        store = self.gateway._store(self.args)
        for name in ("research_question", "hypothesis", "evidence_requirements"):
            store.bind_object(object_type=name, object_ref=str(source))
        before = store.status()
        response = self.gateway.workflow_advance({**self.args, "target_state": "RESEARCH_PLANNING"})
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "plugin_workflow.py"),
             "--state-dir", str(self.root), "--project-id", "p1",
             "advance", "--target", "RESEARCH_PLANNING"],
            capture_output=True, text=True, encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertTrue(proc.stdout, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["error"], response["error"])
        self.assertEqual(store.status(), before)

    def test_missing_or_incompatible_validator_is_blocking(self):
        for validator in ({"id": "future.verify", "version": "1.0.0"},
                          {"id": "research.design.verify", "version": "9.0.0"}):
            with self.subTest(validator=validator):
                results = transition_validators.run_validators([validator], record={})
                self.assertEqual(transition_validators.failed(results), results)
                self.assertEqual(results[0]["status"], "NOT_IMPLEMENTED")

    def test_skill_imports_do_not_shadow_host_modules(self):
        code = """
import sys, types
sys.path.insert(0, 'scripts')
before = list(sys.path)
for name in ('scripts', 'readiness', 'pfc_headless', 'pfc_re', 'schema'):
    sys.modules[name] = types.ModuleType(name)
from pfc_plugin import stage_policy, ask_user, verification_service
assert stage_policy.readiness.evaluate('P1')['required']
assert ask_user._materialize_cards({'factory': 'hl_launch_path'})
from pathlib import Path
try:
    verification_service._verify_delivery(Path('nonexistent'))
except verification_service.VerificationError:
    pass
from pfc_plugin.bundled.pfc_re import ResearchLedger
assert sys.path == before
"""
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
