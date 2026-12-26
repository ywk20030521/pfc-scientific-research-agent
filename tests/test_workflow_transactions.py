from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.runtime import WorkflowStore  # noqa: E402


class WorkflowTransactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
            Path(self.key_temp.name) / "workflow-state.key"
        )
        self.state_dir = Path(tempfile.mkdtemp())
        self.addCleanup(self._cleanup_state)
        self.object_path = self.state_dir / "object.json"
        self.object_path.write_text("{}", encoding="utf-8")
        self.store = WorkflowStore(self.state_dir, project_id="p1", root=ROOT)
        self.store.create()
        for object_type in (
            "research_question",
            "hypothesis",
            "evidence_requirements",
        ):
            self.store.bind_object(
                object_type=object_type,
                object_ref=str(self.object_path),
            )

    def tearDown(self) -> None:
        os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
        self.key_temp.cleanup()

    def _cleanup_state(self) -> None:
        if not self.state_dir.exists():
            return
        for path in sorted(self.state_dir.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
        self.state_dir.rmdir()

    def test_preflight_reports_version_without_mutating_state(self) -> None:
        before = self.store.status()
        plan = self.store.preflight_transition("RESEARCH_PLANNING")
        after = self.store.status()
        self.assertEqual(plan["status"], "READY")
        self.assertEqual(plan["current_state"], "PROJECT_READY")
        self.assertEqual(plan["target_state"], "RESEARCH_PLANNING")
        self.assertEqual(plan["expected_version"], before["record_version"])
        self.assertEqual(after["state"], before["state"])
        self.assertEqual(after["record_version"], before["record_version"])
        self.assertEqual(after.get("transition_receipts", {}), {})

    def test_commit_transition_is_idempotent_and_records_receipt(self) -> None:
        expected_version = self.store.status()["record_version"]
        first = self.store.commit_transition(
            "RESEARCH_PLANNING",
            expected_version=expected_version,
            trigger_receipts=["operation:prepare-p1"],
            idempotency_key="PROJECT_READY->RESEARCH_PLANNING:p1:v1",
        )
        receipt_id = first["transition_receipt"]["transition_id"]
        inputs = first["transition_receipt"]["input_objects"]
        self.assertEqual([entry["type"] for entry in inputs], [
            "research_question", "hypothesis", "evidence_requirements",
        ])
        for entry in inputs:
            obj = first["objects"][entry["type"]]
            self.assertEqual(entry, {
                "type": entry["type"],
                "object_ref": str(self.object_path),
                "version": obj["version"],
                "content_hash": obj["content_hash"],
            })
        self.assertEqual(first["state"], "RESEARCH_PLANNING")
        self.assertIn(receipt_id, first["transition_receipts"])
        self.assertEqual(
            first["transition_receipt"]["trusted_assertions"],
            {},
        )
        replay = self.store.commit_transition(
            "RESEARCH_PLANNING",
            expected_version=expected_version,
            trigger_receipts=["operation:prepare-p1"],
            idempotency_key="PROJECT_READY->RESEARCH_PLANNING:p1:v1",
        )
        self.assertEqual(
            replay["transition_receipt"]["transition_id"],
            receipt_id,
        )
        self.assertEqual(
            replay["record_version"],
            first["record_version"],
        )

    def test_commit_rejects_stale_expected_version(self) -> None:
        current = self.store.status()["record_version"]
        with self.assertRaisesRegex(ValueError, "TRANSITION_VERSION_CONFLICT"):
            self.store.commit_transition(
                "RESEARCH_PLANNING",
                expected_version=current - 1,
                idempotency_key="stale-version",
            )
        self.assertEqual(self.store.status()["state"], "PROJECT_READY")

    def test_commit_rejects_conflicting_idempotency_replay(self) -> None:
        expected_version = self.store.status()["record_version"]
        self.store.commit_transition(
            "RESEARCH_PLANNING",
            expected_version=expected_version,
            trigger_receipts=["operation:a"],
            idempotency_key="same-key",
        )
        with self.assertRaisesRegex(ValueError, "TRANSITION_RECEIPT_CONFLICT"):
            self.store.commit_transition(
                "BLOCKED",
                expected_version=expected_version,
                trigger_receipts=["operation:b"],
                idempotency_key="same-key",
            )

    def test_write_failure_does_not_change_state_or_add_receipt(self) -> None:
        before = self.store.status()
        with mock.patch.object(
            self.store,
            "_write_record",
            side_effect=OSError("disk full"),
        ):
            with self.assertRaises(OSError):
                self.store.commit_transition(
                    "RESEARCH_PLANNING",
                    expected_version=before["record_version"],
                    idempotency_key="disk-failure",
                )
        after = self.store.status()
        self.assertEqual(after["state"], before["state"])
        self.assertEqual(after["record_version"], before["record_version"])
        self.assertEqual(after.get("transition_receipts", {}), {})

    def test_concurrent_commits_cannot_both_win(self) -> None:
        expected_version = self.store.status()["record_version"]

        def commit(target: str) -> str:
            try:
                self.store.commit_transition(
                    target,
                    expected_version=expected_version,
                    idempotency_key="concurrent-" + target,
                )
            except ValueError as exc:
                return str(exc)
            return "PASS"

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(
                commit,
                ("RESEARCH_PLANNING", "BLOCKED"),
            ))
        self.assertEqual(results.count("PASS"), 1)
        self.assertEqual(len(self.store.status()["transition_receipts"]), 1)


if __name__ == "__main__":
    unittest.main()
