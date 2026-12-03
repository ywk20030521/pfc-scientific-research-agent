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
            pfc_gateway.validate_tool_arguments("hl_run_status", base),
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


if __name__ == "__main__":
    unittest.main()
