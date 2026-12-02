from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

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


if __name__ == "__main__":
    unittest.main()
