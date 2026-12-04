from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.runtime import WorkflowStore  # noqa: E402
from pfc_plugin.workflow_integrity import sign_record  # noqa: E402


class WorkflowRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
            Path(self.key_temp.name) / "workflow-state.key"
        )
        self.state_dir = Path(tempfile.mkdtemp())
        self.object_path = self.state_dir / "object.json"
        self.object_path.write_text("{}", encoding="utf-8")
        self.report_path = self.state_dir / "report.json"
        self.report_path.write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
        self.store = WorkflowStore(self.state_dir, project_id="p1", root=ROOT)
        self.store.create()

    def tearDown(self) -> None:
        os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
        self.key_temp.cleanup()

    def _write_report(self, **overrides: object) -> None:
        report = sign_record({
            "schema_version": "1.0.0",
            "producer": "pfc_verification_service",
            "assertion": "run_status",
            "object_type": "simulation_run",
            **overrides,
        })
        self.report_path.write_text(json.dumps(report), encoding="utf-8")

    def test_unresolved_objects_cannot_gate_a_transition(self) -> None:
        for object_type in (
            "research_question",
            "hypothesis",
            "evidence_requirements",
        ):
            self.store.bind_object(
                object_type=object_type,
                object_ref="DOES_NOT_EXIST",
            )
        with self.assertRaisesRegex(Exception, "missing or unverified"):
            self.store.advance("RESEARCH_PLANNING")

    def test_verified_file_object_can_gate_a_transition(self) -> None:
        for object_type in (
            "research_question",
            "hypothesis",
            "evidence_requirements",
        ):
            self.store.bind_object(
                object_type=object_type,
                object_ref=str(self.object_path),
            )
        self.assertEqual(self.store.advance("RESEARCH_PLANNING")["state"], "RESEARCH_PLANNING")

    def test_report_without_status_is_rejected(self) -> None:
        self.store.bind_object(
            object_type="simulation_run",
            object_ref=str(self.object_path),
        )
        self._write_report()
        with self.assertRaisesRegex(Exception, "EVIDENCE_STATUS_REQUIRED"):
            self.store.set_verified_assertion(
                "run_status",
                "completed",
                evidence={"report_ref": str(self.report_path)},
            )

    def test_report_without_object_binding_is_rejected(self) -> None:
        self.store.bind_object(
            object_type="simulation_run",
            object_ref=str(self.object_path),
        )
        self._write_report(status="PASS")
        with self.assertRaisesRegex(Exception, "EVIDENCE_OBJECT_BINDING_REQUIRED"):
            self.store.set_verified_assertion(
                "run_status",
                "completed",
                evidence={"report_ref": str(self.report_path)},
            )

    def test_equivalent_resolved_object_paths_are_accepted(self) -> None:
        self.store.bind_object(
            object_type="simulation_run",
            object_ref="object.json",
        )
        report = sign_record({
            "schema_version": "1.0.0",
            "producer": "pfc_verification_service",
            "assertion": "run_status",
            "object_type": "simulation_run",
            "object_ref": str(self.object_path.resolve()),
            "content_hash": "sha256:"
            + __import__("hashlib").sha256(
                self.object_path.read_bytes()
            ).hexdigest(),
            "status": "PASS",
        })
        self.report_path.write_text(json.dumps(report), encoding="utf-8")
        workflow = self.store.set_verified_assertion(
            "run_status",
            "completed",
            evidence={"report_ref": str(self.report_path)},
        )
        self.assertEqual(workflow["assertions"]["run_status"], "completed")
        self.store.bind_object(
            object_type="simulation_run",
            object_ref=str(self.object_path.resolve()),
        )
        self.assertEqual(
            self.store.status()["assertions"]["run_status"],
            "completed",
        )

    def test_unsigned_verification_report_is_rejected(self) -> None:
        self.store.bind_object(
            object_type="simulation_run",
            object_ref=str(self.object_path),
        )
        self.report_path.write_text(json.dumps({
            "producer": "pfc_verification_service",
            "status": "PASS",
            "object_ref": str(self.object_path),
            "content_hash": "sha256:" + "0" * 64,
        }), encoding="utf-8")
        with self.assertRaisesRegex(Exception, "EVIDENCE_REPORT_INTEGRITY_INVALID"):
            self.store.set_verified_assertion(
                "run_status",
                "completed",
                evidence={"report_ref": str(self.report_path)},
            )

    def test_modified_workflow_record_is_rejected(self) -> None:
        record = json.loads(self.store.record_path.read_text(encoding="utf-8"))
        record["state"] = "REPORT_READY"
        self.store.record_path.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(Exception, "WORKFLOW_INTEGRITY_INVALID"):
            self.store.load()

    def test_legacy_record_migrates_without_trusting_transition_history(self) -> None:
        for object_type in (
            "research_question",
            "hypothesis",
            "evidence_requirements",
        ):
            self.store.bind_object(
                object_type=object_type,
                object_ref=str(self.object_path),
            )
        self.store.advance("RESEARCH_PLANNING")
        record = json.loads(self.store.record_path.read_text(encoding="utf-8"))
        record.pop("integrity", None)
        record["schema_version"] = "1.0.0"
        record.pop("record_version", None)
        record.pop("transition_receipts", None)
        self.store.record_path.write_text(
            json.dumps(sign_record(record)),
            encoding="utf-8",
        )
        migrated = self.store.migrate_record()
        self.assertEqual(migrated["schema_version"], "1.1.0")
        self.assertEqual(migrated["state"], "RESEARCH_PLANNING")
        self.assertEqual(
            migrated["transition_history_status"],
            "TRANSITION_HISTORY_UNVERIFIED",
        )
        version = migrated["record_version"]
        replay = self.store.migrate_record()
        self.assertEqual(replay["record_version"], version)


if __name__ == "__main__":
    unittest.main()
