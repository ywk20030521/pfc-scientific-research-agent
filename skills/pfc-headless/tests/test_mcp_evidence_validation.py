from __future__ import annotations

import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_headless.common import HeadlessError, atomic_write_json
from pfc_headless.contracts import make_run
from pfc_headless.project import init_project
from pfc_headless.simulation import finalize_run, record_status
from pfc_headless.mcp_evidence import (  # noqa: E402
    extract_task_state,
    validate_evidence,
)


class McpEvidenceValidationTests(unittest.TestCase):
    def _evidence(self, *, status: str = "PASS", observed: datetime | None = None):
        observed = observed or datetime.now(timezone.utc)
        return {
            "schema_version": "1.0.0",
            "status": status,
            "tool": "itasca_check_task_status",
            "run_id": "run-1",
            "instance_id": "pfc3d_9001",
            "task_id": "task-1",
            "connection_id": "conn-1",
            "identity_fingerprint": "fp-1",
            "observed_utc": observed.isoformat(timespec="seconds"),
            "request": {},
            "response": {"task_status": "running"},
        }

    def _validate(self, evidence):
        return validate_evidence(
            evidence,
            tool="itasca_check_task_status",
            run_id="run-1",
            instance_id="pfc3d_9001",
            task_id="task-1",
            connection_id="conn-1",
            identity_fingerprint="fp-1",
            max_age_seconds=600,
        )

    def test_status_pass_is_required(self) -> None:
        with self.assertRaisesRegex(Exception, "status=PASS"):
            self._validate(self._evidence(status="FAIL"))

    def test_stale_evidence_is_rejected(self) -> None:
        old = datetime.now(timezone.utc) - timedelta(hours=2)
        with self.assertRaisesRegex(Exception, "stale"):
            self._validate(self._evidence(observed=old))

    def test_valid_evidence_is_accepted_and_state_is_parsed(self) -> None:
        result = self._validate(self._evidence())
        self.assertIn("validated_utc", result)
        self.assertEqual(extract_task_state(result), "running")

    def _failed_task(self):
        evidence = self._evidence()
        evidence["request"] = {"task_id": "task-1"}
        evidence["response"] = {"ok": True, "data": {
            "task_id": "task-1", "task_status": "failed", "error": "PFC capture returned status 1",
        }}
        return evidence

    def test_failed_task_closes_run_without_allowing_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = init_project(Path(tmp) / "project", name="offline", project_id="p1")
            run = make_run(run_id="run-1", case_id=0, instance_id="pfc3d_9001",
                           input_snapshot="input", script_version="1", output_path="data")
            run.update(task_status="SUBMITTED", mcp_task_id="task-1", mcp_connection_id="conn-1",
                       instance_identity_fingerprint="fp-1")
            atomic_write_json(project.root / "runs/run-1/metadata/run.json", run)
            path = project.root / "status.json"
            atomic_write_json(path, self._failed_task())
            identity = ({"instance_id": run["instance_id"]}, None, {}, "fp-1")
            with patch("pfc_headless.simulation.verified_instance_identity", return_value=identity):
                record_status(project, "run-1", evidence_path=path)
                saved = project.get_run("run-1")
                self.assertEqual(saved["task_status"], "FAILED")
                self.assertIn("PFC capture", saved["error"]["message"])
                self.assertTrue(saved["end_time"])
                with self.assertRaisesRegex(HeadlessError, "Only COMPLETED"):
                    finalize_run(project, "run-1")

    def test_task_error_requires_consistent_failed_status_and_binding(self):
        for change in ({"task_status": "completed"}, {"task_id": "other"}, {"ok": False},
                       {"truncated": True}, {"task_status": "running"}):
            evidence = self._failed_task()
            evidence["response"]["data"].update(change)
            with self.subTest(change=change), self.assertRaises(HeadlessError):
                self._validate(evidence)
        for field, value in (("task_state", "completed"), ("request", {"task_id": "other"}),
                             ("identity_fingerprint", "other")):
            with self.subTest(field=field), self.assertRaises(HeadlessError):
                self._validate({**self._failed_task(), field: value})
        evidence = self._failed_task()
        evidence["response"]["ok"] = False
        with self.assertRaises(HeadlessError):
            self._validate(evidence)
        evidence = self._failed_task()
        evidence["response"] = {"result": {"isError": True, "structuredContent": evidence["response"]}}
        with self.assertRaises(HeadlessError):
            self._validate(evidence)


if __name__ == "__main__":
    unittest.main()
