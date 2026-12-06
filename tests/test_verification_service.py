from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "pfc-research-evidence" / "scripts"))

from pfc_plugin.runtime import WorkflowStore, file_sha256, read_json  # noqa: E402
from pfc_plugin.decision_ledger import DecisionLedgerStore  # noqa: E402
from pfc_plugin.verification_service import VerificationService  # noqa: E402
from pfc_plugin.workflow_integrity import sign_record, verify_record  # noqa: E402
from pfc_re import CalibrationRecord, Evidence, ResearchLedger  # noqa: E402
from pfc_re.contracts import ResearchProject  # noqa: E402
from pfc_re.enums import LifecycleStatus  # noqa: E402


class VerificationServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        self.env_key = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
        self.previous_key = os.environ.get(self.env_key)
        os.environ[self.env_key] = str(Path(self.key_temp.name) / "state.key")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "workflow"
        self.project = self.root / "project"
        self.delivery = self.project / "deliveries" / "run1"
        self.delivery.mkdir(parents=True)
        (self.delivery / "metadata.json").write_text(
            json.dumps({"run_id": "run1", "validation_status": "PASS"}),
            encoding="utf-8",
        )
        (self.delivery / "delivery_manifest.json").write_text(
            json.dumps({"status": "PASS"}),
            encoding="utf-8",
        )
        run_metadata = self.project / "runs" / "run1" / "metadata"
        run_metadata.mkdir(parents=True)
        self.run_record = run_metadata / "run.json"
        self.run_record.write_text(json.dumps({
            "run_id": "run1",
            "mcp_task_id": "task1",
            "execution_nonce": "exec1",
            "task_status": "COMPLETED",
            "output_path": "deliveries/run1",
            "finalization": {"status": "VALIDATED"},
        }), encoding="utf-8")
        audit = self.project / "audit"
        audit.mkdir(parents=True)
        (audit / "execution_authorization.jsonl").write_text(
            json.dumps({
                "event": "EXECUTION_AUTHORIZATION_CONSUMED",
                "nonce": "exec1",
                "authorization_id": "auth1",
                "operation": "run.execute",
            }) + "\n" + json.dumps({
                "event": "EXECUTION_OPERATION_COMPLETED",
                "credential_nonce": "exec1",
                "authorization_id": "auth1",
                "run_id": "run1",
                "operation": "run.execute",
            }) + "\n",
            encoding="utf-8",
        )
        self.store = WorkflowStore(
            self.state_dir,
            project_id="p1",
            root=ROOT,
        )
        self.store.create()
        self._reach_simulation_ready()

    def tearDown(self) -> None:
        if self.previous_key is None:
            os.environ.pop(self.env_key, None)
        else:
            os.environ[self.env_key] = self.previous_key
        self.temp.cleanup()
        self.key_temp.cleanup()

    def _bind_file(self, object_type: str) -> None:
        self.store.bind_object(
            object_type=object_type,
            object_ref=str(self.run_record),
        )

    def _reach_simulation_ready(self) -> None:
        for name in ("research_question", "hypothesis", "evidence_requirements"):
            self._bind_file(name)
        self.store.advance("RESEARCH_PLANNING")
        self._bind_file("calibration_plan")
        self.store.advance("CALIBRATION_READY")
        for name in ("model", "parameter_set", "run_config"):
            self._bind_file(name)
        self.store.advance("SIMULATION_READY")

    def _service(self) -> VerificationService:
        return VerificationService(self.state_dir, "p1")

    def _write_final_delivery(self) -> Path:
        path = self.state_dir / "final_delivery" / "delivery_manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({
                "schema_version": "1.0.0",
                "contract": "pfc.final-delivery@1.0.0",
                "captured": [],
                "gaps": [],
                "completeness": "COMPLETE",
                "verification": "NOT_VERIFIED",
            }),
            encoding="utf-8",
        )
        return path

    def _reach_data_ready(self) -> None:
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {"contract": True}},
        ):
            self._service().verify_run_data(
                project=self.project,
                run_id="run1",
                delivery=self.delivery,
            )

    def _write_analysis(self) -> Path:
        analysis = self.project / "analysis_sv" / "run1"
        (analysis / "03_analysis").mkdir(parents=True)
        (analysis / "07_metadata").mkdir(parents=True)
        analysis_path = analysis / "03_analysis" / "analysis.json"
        analysis_path.write_text(
            json.dumps({
                "status": "GENERATED",
                "data_boundary": "REAL_PFC",
                "cases": [],
            }),
            encoding="utf-8",
        )
        manifest_hash = "sha256:" + hashlib.sha256(
            (self.delivery / "delivery_manifest.json").read_bytes()
        ).hexdigest()
        (analysis / "07_metadata" / "source_contract.json").write_text(
            json.dumps({
                "status": "VERIFIED_READ_ONLY",
                "root": str(self.delivery),
                "manifest_sha256": manifest_hash,
            }),
            encoding="utf-8",
        )
        (analysis / "07_metadata" / "pipeline_manifest.json").write_text(
            json.dumps({"source_manifest_sha256": manifest_hash}),
            encoding="utf-8",
        )
        digest = hashlib.sha256(analysis_path.read_bytes()).hexdigest()
        (analysis / "07_metadata" / "output_index.json").write_text(
            json.dumps({
                "data_boundary": "REAL_PFC",
                "files": [{
                    "path": "03_analysis/analysis.json",
                    "size_bytes": analysis_path.stat().st_size,
                    "sha256": digest,
                    "required_for_scientific_package": True,
                }],
            }),
            encoding="utf-8",
        )
        return analysis

    def test_run_data_verification_produces_signed_trusted_assertions(self) -> None:
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {"contract": True}},
        ):
            result = self._service().verify_run_data(
                project=self.project,
                run_id="run1",
                delivery=self.delivery,
            )
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["state"], "DATA_READY")
        workflow = self.store.status()
        self.assertEqual(workflow["assertions"]["run_status"], "completed")
        self.assertEqual(workflow["assertions"]["data_verification"], "PASS")
        receipt = result["transition_receipt"]
        self.assertEqual(receipt["from_state"], "SIMULATION_READY")
        self.assertEqual(receipt["to_state"], "DATA_READY")
        self.assertEqual(
            receipt["trusted_assertions"],
            {
                "run_status": "completed",
                "data_verification": "PASS",
            },
        )
        self.assertTrue(receipt["trigger_receipts"])
        self.assertEqual(receipt["scientific_status"], "NOT_VERIFIED")
        for assertion in ("run_status", "data_verification"):
            binding = workflow["assertion_bindings"][assertion]
            self.assertTrue(binding["trusted"])
            report = read_json(Path(binding["report_ref"]))
            verify_record(report)
            self.assertEqual(report["producer"], "pfc_verification_service")
            self.assertEqual(report["scientific_status"], "NOT_VERIFIED")

    def test_unfinalized_run_cannot_advance_data_state(self) -> None:
        record = read_json(self.run_record)
        record["finalization"]["status"] = "FAILED"
        self.run_record.write_text(json.dumps(record), encoding="utf-8")
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ):
            with self.assertRaisesRegex(Exception, "RUN_NOT_FINALIZED_VALIDATED"):
                self._service().verify_run_data(
                    project=self.project,
                    run_id="run1",
                    delivery=self.delivery,
                )
        self.assertEqual(self.store.status()["state"], "SIMULATION_READY")

    def test_delivery_path_must_be_the_run_output(self) -> None:
        alternate = self.project / "deliveries" / "other"
        alternate.mkdir()
        (alternate / "metadata.json").write_text(
            json.dumps({"run_id": "run1"}),
            encoding="utf-8",
        )
        (alternate / "delivery_manifest.json").write_text("{}", encoding="utf-8")
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ):
            with self.assertRaisesRegex(Exception, "DELIVERY_PATH_MISMATCH"):
                self._service().verify_run_data(
                    project=self.project,
                    run_id="run1",
                    delivery=alternate,
                )
        self.assertEqual(self.store.status()["state"], "SIMULATION_READY")

    def test_analysis_verification_advances_only_from_verified_data(self) -> None:
        self._reach_data_ready()
        analysis = self._write_analysis()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ):
            result = self._service().verify_analysis(
                delivery=self.delivery,
                analysis=analysis,
            )
        self.assertEqual(result["state"], "ANALYSIS_READY")
        workflow = self.store.status()
        self.assertEqual(workflow["assertions"]["source_integrity"], "PASS")
        self.assertTrue(
            workflow["assertion_bindings"]["source_integrity"]["trusted"]
        )

    def test_tampered_analysis_index_does_not_advance(self) -> None:
        self._reach_data_ready()
        analysis = self._write_analysis()
        analysis_json = analysis / "03_analysis" / "analysis.json"
        analysis_json.write_text(
            analysis_json.read_text(encoding="utf-8") + " ",
            encoding="utf-8",
        )
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ):
            with self.assertRaisesRegex(Exception, "INDEX_HASH_MISMATCH"):
                self._service().verify_analysis(
                    delivery=self.delivery,
                    analysis=analysis,
                )
        self.assertEqual(self.store.status()["state"], "DATA_READY")

    def test_report_scope_requires_real_user_conclusion_decision(self) -> None:
        self._reach_data_ready()
        analysis = self._write_analysis()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ):
            self._service().verify_analysis(
                delivery=self.delivery,
                analysis=analysis,
            )
        evidence = self.state_dir / "evidence_summary.json"
        evidence.write_text(
            json.dumps({
                "scope": "TECHNICAL_SAME_SOURCE_CHAIN_ONLY",
                "scientific_validation": "NOT_VERIFIED",
                "formal_findings": "NOT_IMPLEMENTED",
            }),
            encoding="utf-8",
        )
        self.store.bind_object(
            object_type="calibration_record",
            object_ref=str(evidence),
        )
        self.store.bind_object(
            object_type="evidence",
            object_ref=str(evidence),
            version=file_sha256(evidence),
        )
        report = evidence.with_name("evidence_integrity_report.json")
        report.write_text(
            json.dumps(sign_record({
                "producer": "pfc_verification_service",
                "assertion": "evidence_integrity",
                "object_type": "evidence",
                "object_ref": str(evidence.resolve()),
                "content_hash": file_sha256(evidence),
                "status": "PASS",
            })),
            encoding="utf-8",
        )
        self.store.set_verified_assertion(
            "evidence_integrity",
            "PASS",
            evidence={"report_ref": str(report)},
        )
        self.store.advance("EVIDENCE_REVIEW")

        decision_store = DecisionLedgerStore(self.state_dir, "p1")
        decision_store.propose(
            interaction_id="scope1",
            topic="结论范围",
            question="允许报告哪些结论？",
        )
        decision_store.answer(
            interaction_id="scope1",
            response="只报告技术同源链，科学结论未验证",
        )
        self._write_final_delivery()
        result = self._service().verify_report_scope(
            evidence_summary=evidence,
            decision_id="scope1",
        )
        self.assertEqual(result["state"], "REPORT_READY")
        self.assertEqual(result["scientific_status"], "NOT_VERIFIED")
        # Packaging is a REPORT_READY precondition: without the final delivery
        # manifest the scope verification must fail instead of silently passing.
        (self.state_dir / "final_delivery" / "delivery_manifest.json").unlink()
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_MANIFEST_NOT_FOUND"):
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )

    def test_evidence_and_report_scope_form_the_complete_p4_chain(self) -> None:
        self._reach_data_ready()
        analysis = self._write_analysis()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ):
            self._service().verify_analysis(
                delivery=self.delivery,
                analysis=analysis,
            )

        analysis_path = analysis / "03_analysis" / "analysis.json"
        manifest_hash = file_sha256(
            self.delivery / "delivery_manifest.json"
        )
        cv_path = self.project / "cv_result.json"
        cv_path.write_text(
            json.dumps({
                "source": {
                    "delivery_manifest_sha256": manifest_hash,
                    "task_id": "task1",
                }
            }),
            encoding="utf-8",
        )
        ledger_path = self.project / "re_ledger.json"
        re_ledger = ResearchLedger()
        project_object = ResearchProject(
            id="proj_1",
            project_id="p1",
            name="verification fixture",
            status=LifecycleStatus.ACTIVE.value,
        )
        evidence = Evidence(
            id="ev_1",
            project_id="p1",
            source_ref=project_object.id,
            location=str(analysis_path),
            claim="technical same-source chain",
        )
        calibration = CalibrationRecord(
            id="cal_1",
            project_id="p1",
            parameter_version="v1",
            calibration_state="NOT_CALIBRATED",
            identifiability="INVERSE_UNIQUE_FALSE",
        )
        re_ledger.add(project_object)
        re_ledger.add(evidence)
        re_ledger.add(calibration)
        re_ledger.save(ledger_path)

        summary_path = self.project / "re_summary.json"
        summary_path.write_text(
            json.dumps({
                "status": "PASS",
                "scope": "TECHNICAL_SAME_SOURCE_CHAIN_ONLY",
                "scientific_validation": "NOT_VERIFIED",
                "formal_findings": "NOT_IMPLEMENTED",
                "task_id": "task1",
                "delivery_manifest_sha256": manifest_hash,
                "ledger": str(ledger_path),
                "accepted_run": self.delivery.name,
                "objects": {
                    "evidence": evidence.id,
                    "calibration_record": calibration.id,
                },
            }),
            encoding="utf-8",
        )
        with mock.patch(
            "pfc_plugin.verification_service._verify_analysis_inputs",
            return_value=(
                {"source_contract": str(analysis_path)},
                analysis_path,
                analysis_path,
            ),
        ):
            evidence_result = self._service().verify_evidence(
                delivery=self.delivery,
                analysis=analysis,
                cv_result=cv_path,
                re_ledger=ledger_path,
                re_summary=summary_path,
            )
        self.assertEqual(evidence_result["state"], "EVIDENCE_REVIEW")
        self.assertEqual(
            evidence_result["transition_receipt"]["from_state"],
            "ANALYSIS_READY",
        )

        decisions = DecisionLedgerStore(self.state_dir, "p1")
        decisions.propose(
            topic="P4.结论范围",
            question="确认结论范围",
            interaction_id="scope-1",
        )
        decisions.answer(
            interaction_id="scope-1",
            response="仅限技术同源链",
        )
        self._write_final_delivery()
        scope_result = self._service().verify_report_scope(
            evidence_summary=summary_path,
            decision_id="scope-1",
        )
        self.assertEqual(scope_result["state"], "REPORT_READY")
        self.assertEqual(
            scope_result["transition_receipt"]["from_state"],
            "EVIDENCE_REVIEW",
        )


if __name__ == "__main__":
    unittest.main()
