from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.provenance import (  # noqa: E402
    AD_HOC,
    FORMAL,
    MANUAL,
    classify_run,
)


class EvidenceProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name) / "project"
        run_metadata = self.project / "runs" / "r1" / "metadata"
        run_metadata.mkdir(parents=True)
        (run_metadata / "run.json").write_text(
            json.dumps({
                "run_id": "r1",
                "mcp_task_id": "task1",
                "execution_nonce": "run-exec1",
                "task_status": "COMPLETED",
                "finalization": {"status": "VALIDATED"},
            }),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_finalized_run_with_consumed_authorization_is_formal(self) -> None:
        audit = self.project / "audit"
        audit.mkdir()
        (audit / "execution_authorization.jsonl").write_text(
            json.dumps({
                "event": "EXECUTION_AUTHORIZATION_CONSUMED",
                "nonce": "credential1",
                "authorization_id": "a1",
            }) + "\n" + json.dumps({
                "event": "EXECUTION_OPERATION_COMPLETED",
                "credential_nonce": "credential1",
                "authorization_id": "a1",
                "run_id": "r1",
            }) + "\n",
            encoding="utf-8",
        )
        result = classify_run(self.project, "r1")
        self.assertEqual(result["provenance_class"], FORMAL)
        self.assertTrue(result["formal_workflow_eligible"])
        self.assertEqual(result["scientific_validation"], "NOT_VERIFIED")

    def test_real_pfc_without_authorization_is_manual(self) -> None:
        data = self.project / "runs" / "r1" / "data"
        data.mkdir(parents=True)
        (data / "static.json").write_text(
            json.dumps({"data_boundary": "REAL_PFC"}),
            encoding="utf-8",
        )
        result = classify_run(self.project, "r1")
        self.assertEqual(result["provenance_class"], MANUAL)
        self.assertFalse(result["formal_workflow_eligible"])

    def test_unknown_data_is_ad_hoc(self) -> None:
        result = classify_run(self.project, "missing-run")
        self.assertEqual(result["provenance_class"], AD_HOC)


if __name__ == "__main__":
    unittest.main()
