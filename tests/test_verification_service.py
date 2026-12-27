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

    def _write_final_delivery(
        self,
        *,
        analysis: Path | None = None,
        hl_root: Path | None = None,
        manifest_path: Path | None = None,
        **overrides,
    ) -> Path:
        path = manifest_path or (
            self.state_dir / "final_delivery" / "delivery_manifest.json"
        )
        sv_root = analysis or getattr(self, "analysis", None)
        delivery_root = hl_root or self.delivery
        captured: list[dict] = []
        gaps: list[str] = []
        if delivery_root.is_dir():
            captured.append({
                "source": "HL",
                "contract": "pfc.standardized-experiment@1.0.0",
                "path": str(delivery_root),
                "type": "directory",
                "files": sum(1 for p in delivery_root.rglob("*") if p.is_file()),
            })
        else:
            gaps.append("HL standardized delivery root NOT_CAPTURED")
        if sv_root and Path(sv_root).is_dir():
            captured.append({
                "source": "SV",
                "contract": "sv-analysis@1.0.0",
                "path": str(sv_root),
                "type": "directory",
                "files": sum(1 for p in Path(sv_root).rglob("*") if p.is_file()),
            })
        else:
            gaps.append("SV analysis root NOT_CAPTURED")
        manifest = {
            "schema_version": "1.0.0",
            "contract": "pfc.final-delivery@1.0.0",
            "task_id": "task1",
            "generated_utc": "2026-12-23T00:00:00+00:00",
            "ownership": "index only",
            "captured": captured,
            "gaps": gaps,
            "completeness": "COMPLETE" if not gaps else "PARTIAL",
            "verification": "NOT_VERIFIED",
        }
        if "resource_disposition" not in overrides:
            evidence_path = self.root / "resource_stop_evidence.json"
            if not evidence_path.is_file():
                evidence_path.write_text(
                    json.dumps({"status": "STOPPED", "pid_alive": False, "port_released": True}),
                    encoding="utf-8",
                )
            manifest["resource_disposition"] = {
                "status": "STOPPED",
                "evidence": {"stop_result": str(evidence_path)},
                "pid_alive": False,
                "port_released": True,
            }
        manifest.update(overrides)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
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
        (analysis / "report").mkdir(parents=True, exist_ok=True)
        report_path = analysis / "report" / "experiment_report.md"
        report_path.write_text(
            "# 实验报告\n\n技术同源链报告。\n\n"
            "![图](../06_publication_figures/rendered/chart_01.svg)\n\n"
            "<!-- pfc-sv-report:COMPLETE -->\n",
            encoding="utf-8",
        )
        figures = analysis / "06_publication_figures"
        rendered = figures / "rendered"
        rendered.mkdir(parents=True, exist_ok=True)
        chart_path = rendered / "chart_01.svg"
        chart_path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="120">'
            '<rect width="200" height="120" fill="#ffffff"/>'
            '<line x1="20" y1="100" x2="180" y2="100" stroke="#333"/>'
            '<polyline fill="none" stroke="#c0392b" stroke-width="2" '
            'points="20,100 80,40 180,60"/>'
            '</svg>',
            encoding="utf-8",
        )
        plan_path = figures / "figure_plan.json"
        plan_path.write_text(
            json.dumps({"figures": [{"id": "figure_1", "panels": [{"chart_id": "chart_01"}]}]}),
            encoding="utf-8",
        )

        def _entry(path: Path) -> dict:
            return {
                "path": path.relative_to(analysis).as_posix(),
                "size_bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "required_for_scientific_package": True,
            }

        (analysis / "07_metadata" / "output_index.json").write_text(
            json.dumps({
                "data_boundary": "REAL_PFC",
                "files": [
                    _entry(analysis_path),
                    _entry(chart_path),
                    _entry(plan_path),
                    _entry(report_path),
                ],
            }),
            encoding="utf-8",
        )
        self.analysis = analysis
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
        check = result["transition_receipt"]["validators"][0]
        self.assertEqual(check["id"], "hl.run_data.verify")
        self.assertEqual(check["source"], "verification_service")
        self.assertEqual(check["verification"], "NOT_VERIFIED")
        self.assertEqual(check["objects"]["dataset"]["content_hash"],
                         file_sha256(self.delivery / "metadata.json"))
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

    def test_technical_transition_runs_configured_validators_before_publish(self) -> None:
        service = self._service()
        rule = service.store.definition["transitions"]["SIMULATION_READY"]["DATA_READY"]
        rule["validators"].append({"id": "unavailable.check", "version": "1.0.0"})
        before = self.store.status()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ), self.assertRaisesRegex(ValueError, "WORKFLOW_VALIDATOR_FAILED:unavailable.check"):
            service.verify_run_data(project=self.project, run_id="run1", delivery=self.delivery)
        self.assertEqual(self.store.status(), before)

    def test_verification_commit_failure_leaves_no_partial_state(self) -> None:
        before = self.store.record_path.read_bytes()
        audit = self.store.audit_path.read_bytes()
        with mock.patch.object(
            WorkflowStore, "commit_transition", side_effect=ValueError("conflict")
        ), self.assertRaisesRegex(ValueError, "conflict"):
            self._reach_data_ready()
        self.assertEqual(self.store.record_path.read_bytes(), before)
        self.assertEqual(self.store.audit_path.read_bytes(), audit)

    def test_run_data_commits_once_and_replays_without_new_writes(self) -> None:
        version = self.store.status()["record_version"]
        self._reach_data_ready()
        ready = self.store.status()
        self.assertEqual(ready["record_version"], version + 1)
        self._reach_data_ready()
        self.assertEqual(self.store.status(), ready)
        for binding in ready["assertion_bindings"].values():
            self.assertEqual(file_sha256(Path(binding["report_ref"])), binding["report_sha256"])

    def test_concurrent_workflow_change_aborts_verification_without_rollback(self) -> None:
        def concurrent_write(_):
            self.store.set_assertion("review_note", "keep")
            return {"status": "PASS", "checks": {}}

        before = self.store.status()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery", side_effect=concurrent_write
        ), self.assertRaisesRegex(ValueError, "TRANSITION_VERSION_CONFLICT"):
            self._service().verify_run_data(
                project=self.project, run_id="run1", delivery=self.delivery
            )
        after = self.store.status()
        self.assertEqual(after["objects"], before["objects"])
        self.assertEqual(after["assertions"], {"review_note": "keep"})
        self.assertEqual(after["record_version"], before["record_version"] + 1)

    def test_old_stage_retry_cannot_replace_already_analyzed_data(self) -> None:
        self._reach_data_ready()
        analysis = self._write_analysis()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ):
            self._service().verify_analysis(delivery=self.delivery, analysis=analysis)
        before = self.store.status()
        metadata = self.delivery / "metadata.json"
        metadata.write_text('{"run_id":"run1","revision":2}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "SOURCE_MISMATCH"):
            self._reach_data_ready()
        self.assertEqual(self.store.status(), before)

        self.store.bind_object(object_type="dataset", object_ref=str(metadata))
        rebound = self.store.status()
        for name in ("data_verification", "source_integrity"):
            self.assertNotIn(name, rebound["assertions"])
            self.assertEqual(rebound["assertion_bindings"][name]["status"], "STALE")

    def test_final_write_failure_does_not_publish_staged_analysis(self) -> None:
        self._reach_data_ready()
        analysis = self._write_analysis()
        before = self.store.status()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ), mock.patch.object(
            WorkflowStore, "_write_record", side_effect=OSError("disk full")
        ), self.assertRaisesRegex(OSError, "disk full"):
            self._service().verify_analysis(delivery=self.delivery, analysis=analysis)
        self.assertEqual(self.store.status(), before)
        for binding in before["assertion_bindings"].values():
            self.assertEqual(file_sha256(Path(binding["report_ref"])), binding["report_sha256"])

    def test_analysis_rejects_other_delivery_even_when_internally_valid(self) -> None:
        self._reach_data_ready()
        before = self.store.status()
        self.delivery = self.delivery.parent / "run2"
        self.delivery.mkdir()
        for name in ("metadata.json", "delivery_manifest.json"):
            (self.delivery / name).write_text('{"run_id":"run2"}', encoding="utf-8")
        analysis = self._write_analysis()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ), self.assertRaisesRegex(ValueError, "SOURCE_MISMATCH"):
            self._service().verify_analysis(delivery=self.delivery, analysis=analysis)
        self.assertEqual(self.store.status(), before)

    def test_modified_manifest_cannot_be_adopted_by_analysis(self) -> None:
        self._reach_data_ready()
        before = self.store.status()
        (self.delivery / "delivery_manifest.json").write_text('{"changed":true}', encoding="utf-8")
        analysis = self._write_analysis()
        with mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ), self.assertRaisesRegex(ValueError, "SOURCE_MISMATCH"):
            self._service().verify_analysis(delivery=self.delivery, analysis=analysis)
        self.assertEqual(self.store.status(), before)

    def test_chart_plan_allows_render_and_keeps_business_status(self) -> None:
        import pfc_gateway

        self._reach_data_ready()
        ledger = DecisionLedgerStore(self.state_dir, "p1")
        for topic in pfc_gateway.stage_policy.state_topics("DATA_READY"):
            decision = ledger.propose(topic=topic, question="确认分析范围")["decision"]
            ledger.answer(interaction_id=decision["interaction_id"], response="确认")
        gateway = pfc_gateway.Gateway()
        args = {
            "state_dir": str(self.state_dir), "project_id": "p1",
            "input": str(self.delivery), "output": str(self._write_analysis()),
        }
        with mock.patch("pfc_gateway._run_script") as run, mock.patch(
            "pfc_plugin.verification_service._verify_delivery",
            return_value={"status": "PASS", "checks": {}},
        ):
            for status in ("NO_SUPPORTED_CHART", "READY_FOR_USER_SELECTION"):
                run.return_value = {"status": status}
                plan = gateway.call_tool("sv_analyze", {**args, "plan_only": True})
                self.assertEqual(plan["status"], "PASS")
                self.assertEqual(plan["result"]["status"], status)
                self.assertEqual(plan["result"]["operation_receipt"]["status"], "SUCCEEDED")
            run.return_value = {"status": "GENERATED"}
            rendered = gateway.call_tool("sv_analyze", args)
        self.assertEqual(rendered["status"], "PASS")
        self.assertEqual(self.store.status()["state"], "ANALYSIS_READY")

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

    def _reach_evidence_review(self) -> tuple[Path, Path]:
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
        return evidence, analysis

    def test_report_scope_rejects_partial_manifest_missing_figure_and_report(self) -> None:
        import pfc_gateway

        evidence, analysis = self._reach_evidence_review()
        incomplete = self.root / "analysis_incomplete"
        (incomplete / "03_analysis").mkdir(parents=True)
        (incomplete / "03_analysis" / "analysis.json").write_text(
            json.dumps({"status": "GENERATED"}),
            encoding="utf-8",
        )
        self._write_final_delivery(
            analysis=incomplete,
            completeness="PARTIAL",
            gaps=[
                "P4 artifact figure_manifest NOT_CAPTURED",
                "P4 artifact analysis_report NOT_CAPTURED",
            ],
        )
        before = self.store.status()
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertEqual(
            sorted(caught.exception.details["missing"]),
            ["figure", "report"],
        )
        self.assertEqual(self.store.status(), before)
        self.assertEqual(self.store.status()["state"], "EVIDENCE_REVIEW")

        gateway = pfc_gateway.Gateway()
        result = gateway.workflow_verify({
            "state_dir": str(self.state_dir),
            "project_id": "p1",
            "kind": "report_scope",
            "re_summary": str(evidence),
            "decision_id": "scope1",
        })
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("FINAL_DELIVERY_INVALID", result["error"])
        self.assertEqual(
            result["next_tool_calls"],
            ["hl_finalize_delivery", "workflow_verify"],
        )
        status = gateway.workflow_status({
            "state_dir": str(self.state_dir),
            "project_id": "p1",
            "view": "full",
        })
        self.assertEqual(status["workflow"]["state"], "EVIDENCE_REVIEW")
        self.assertNotEqual(status["resume_packet"]["status"], "COMPLETE")

    def test_report_scope_rejects_complete_manifest_with_empty_captured(self) -> None:
        evidence, _ = self._reach_evidence_review()
        self._write_final_delivery(captured=[], gaps=[], completeness="COMPLETE")
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertIn("CAPTURED_EMPTY", caught.exception.details["issues"])
        self.assertEqual(self.store.status()["state"], "EVIDENCE_REVIEW")

    def test_report_scope_rejects_deleted_or_changed_delivery_file(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        self._write_final_delivery(analysis=analysis)
        figure = analysis / "06_publication_figures" / "rendered" / "chart_01.svg"
        original = figure.read_text(encoding="utf-8")
        figure.unlink()
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertEqual(caught.exception.details["missing"], ["figure"])
        self.assertEqual(self.store.status()["state"], "EVIDENCE_REVIEW")

        figure.write_text(original, encoding="utf-8")
        report = analysis / "report" / "experiment_report.md"
        report.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertEqual(caught.exception.details["missing"], ["report"])
        self.assertEqual(self.store.status()["state"], "EVIDENCE_REVIEW")

        # Restore the report and remove the whole analysis root: referenced
        # artifacts no longer exist on disk even though the manifest claims so.
        report.write_text("# restored\n", encoding="utf-8")
        for path in sorted(analysis.rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        analysis.rmdir()
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertTrue(
            any("CAPTURED_PATH_MISSING" in item for item in caught.exception.details["issues"])
        )

    def test_report_scope_rejects_delivery_referencing_another_run(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        other_delivery = self.project / "deliveries" / "run2"
        other_delivery.mkdir(parents=True)
        (other_delivery / "metadata.json").write_text(
            json.dumps({"run_id": "run2"}),
            encoding="utf-8",
        )
        (other_delivery / "delivery_manifest.json").write_text(
            json.dumps({"status": "PASS"}),
            encoding="utf-8",
        )
        self._write_final_delivery(analysis=analysis, hl_root=other_delivery)
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertIn("HL_SOURCE_RUN_MISMATCH", caught.exception.details["issues"])
        self.assertEqual(self.store.status()["state"], "EVIDENCE_REVIEW")

    def test_report_scope_rejects_manifest_referencing_wrong_analysis_run(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        other_analysis = self.root / "analysis_other"
        (other_analysis / "report").mkdir(parents=True)
        (other_analysis / "report" / "experiment_report.md").write_text(
            "# other run\n", encoding="utf-8"
        )
        (other_analysis / "06_publication_figures" / "rendered").mkdir(parents=True)
        (other_analysis / "06_publication_figures" / "rendered" / "chart_01.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<rect width="200" height="120" fill="#ffffff"/>'
            '<line x1="20" y1="100" x2="180" y2="100" stroke="#333"/>'
            '<polyline fill="none" stroke="#c0392b" points="20,100 80,40 180,60"/>'
            '</svg>',
            encoding="utf-8",
        )
        self._write_final_delivery(analysis=other_analysis)
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertIn("SV_SOURCE_RUN_MISMATCH", caught.exception.details["issues"])
        self.assertEqual(self.store.status()["state"], "EVIDENCE_REVIEW")

    def test_report_scope_valid_delivery_keeps_scientific_not_verified(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        self._write_final_delivery(analysis=analysis)
        result = self._service().verify_report_scope(
            evidence_summary=evidence,
            decision_id="scope1",
        )
        self.assertEqual(result["state"], "REPORT_READY")
        self.assertEqual(result["scientific_status"], "NOT_VERIFIED")
        self.assertEqual(result["delivery_completeness"], "COMPLETE")
        self.assertEqual(result["workflow"]["assertions"]["claim_scope"],
                         "TECHNICAL_SAME_SOURCE_CHAIN_ONLY")
        self.assertEqual(
            result["transition_receipt"]["scientific_status"],
            "NOT_VERIFIED",
        )

    def test_report_scope_allows_optional_channel_gap_with_readable_delivery(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        self._write_final_delivery(
            analysis=analysis,
            gaps=["OPTIONAL crack channel NOT_CAPTURED (event channel empty)"],
            completeness="PARTIAL",
        )
        result = self._service().verify_report_scope(
            evidence_summary=evidence,
            decision_id="scope1",
        )
        self.assertEqual(result["state"], "REPORT_READY")
        self.assertEqual(result["scientific_status"], "NOT_VERIFIED")
        self.assertTrue(result["delivery_gaps"])
        self.assertIn("OPTIONAL", result["delivery_gaps"][0])
        self.assertEqual(
            result["workflow"]["objects"]["report_scope"]["verified"],
            True,
        )

    def test_report_scope_resume_reports_incomplete_delivery_after_deletion(self) -> None:
        import pfc_gateway

        evidence, analysis = self._reach_evidence_review()
        self._write_final_delivery(analysis=analysis)
        result = self._service().verify_report_scope(
            evidence_summary=evidence,
            decision_id="scope1",
        )
        self.assertEqual(result["state"], "REPORT_READY")
        gateway = pfc_gateway.Gateway()
        base = {"state_dir": str(self.state_dir), "project_id": "p1"}
        healthy = gateway.workflow_status(base)["resume_packet"]
        self.assertEqual(healthy["status"], "COMPLETE")
        self.assertEqual(healthy["scientific_status"], "NOT_VERIFIED")
        self.assertTrue(healthy["report_scope_approved"])

        (analysis / "06_publication_figures" / "rendered" / "chart_01.svg").unlink()
        broken = gateway.workflow_status(base)
        packet = broken["resume_packet"]
        self.assertEqual(packet["status"], "DELIVERY_INCOMPLETE")
        self.assertEqual(packet["next_action"], "workflow_verify")
        self.assertEqual(
            packet["next_tool_calls"],
            ["hl_finalize_delivery", "workflow_verify"],
        )
        self.assertTrue(packet["delivery_issues"])
        self.assertIn(
            "report_success_with_incomplete_delivery",
            packet["must_not"],
        )
        self.assertEqual(packet["scientific_status"], "NOT_VERIFIED")
        self.assertEqual(broken["stage_handoff"]["status"], "DELIVERY_INCOMPLETE")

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

    def test_report_scope_rejects_missing_or_blank_approved_chart(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        self._write_final_delivery(analysis=analysis)
        chart = analysis / "06_publication_figures" / "rendered" / "chart_01.svg"
        original = chart.read_text(encoding="utf-8")
        chart.write_text("<svg/>", encoding="utf-8")
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        issues = caught.exception.details["issues"]
        self.assertTrue(
            any("APPROVED_CHART_INVALID:chart_01" in item for item in issues), issues
        )
        self.assertTrue(
            any("OUTPUT_INDEX_HASH_MISMATCH" in item for item in issues), issues
        )
        chart.write_text(original, encoding="utf-8")
        chart.unlink()
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertTrue(
            any(
                "APPROVED_CHART_MISSING:chart_01" in item
                for item in caught.exception.details["issues"]
            ),
            caught.exception.details["issues"],
        )
        self.assertEqual(self.store.status()["state"], "EVIDENCE_REVIEW")

    def test_report_scope_requires_traceable_resource_disposition(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        self._write_final_delivery(analysis=analysis, resource_disposition=None)
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertIn("RESOURCE_DISPOSITION_MISSING", caught.exception.details["issues"])
        self._write_final_delivery(
            analysis=analysis,
            resource_disposition={
                "status": "STOPPED",
                "evidence": {"stop_result": str(self.root / "does_not_exist.json")},
            },
        )
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertIn(
            "RESOURCE_DISPOSITION_UNTRACEABLE", caught.exception.details["issues"]
        )

    def test_report_scope_requires_report_figure_embeds(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        report = analysis / "report" / "experiment_report.md"
        report.write_text("# 实验报告\n\n只有文字。\n", encoding="utf-8")
        self._write_final_delivery(analysis=analysis)
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertTrue(
            any(
                "REPORT_FIGURE_EMBED_MISSING" in item
                for item in caught.exception.details["issues"]
            ),
            caught.exception.details["issues"],
        )

    def test_revision_rebinds_corrected_report_without_regressing_state(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        self._write_final_delivery(analysis=analysis)
        result = self._service().verify_report_scope(
            evidence_summary=evidence,
            decision_id="scope1",
        )
        self.assertEqual(result["state"], "REPORT_READY")
        before = self.store.status()
        revised_summary = self.root / "evidence_summary_v2.json"
        revised_summary.write_text(
            json.dumps({
                "scope": "TECHNICAL_SAME_SOURCE_CHAIN_ONLY",
                "scientific_validation": "NOT_VERIFIED",
                "formal_findings": "NOT_IMPLEMENTED",
                "revision": 2,
            }),
            encoding="utf-8",
        )
        evidence_report = self.root / "evidence_integrity_v2.json"
        evidence_report.write_text(json.dumps(sign_record({
            "producer": "pfc_verification_service",
            "assertion": "evidence_integrity",
            "object_type": "evidence",
            "object_ref": str(revised_summary.resolve()),
            "content_hash": file_sha256(revised_summary),
            "status": "PASS",
        })), encoding="utf-8")
        claim_report = self.root / "claim_scope_v2.json"
        claim_report.write_text(json.dumps(sign_record({
            "producer": "pfc_verification_service",
            "assertion": "claim_scope",
            "object_type": "evidence",
            "object_ref": str(revised_summary.resolve()),
            "content_hash": file_sha256(revised_summary),
            "status": "PASS",
        })), encoding="utf-8")
        after = self.store.revise_verification(
            reason="synthetic corrected report revision",
            objects={"evidence": (str(revised_summary), file_sha256(revised_summary))},
            assertions={
                "evidence_integrity": ("PASS", str(evidence_report)),
                "claim_scope": ("TECHNICAL_SAME_SOURCE_CHAIN_ONLY", str(claim_report)),
            },
        )
        self.assertEqual(after["state"], "REPORT_READY")
        self.assertEqual(after["record_version"], before["record_version"] + 1)
        self.assertEqual(len(after["verification_revisions"]), 1)
        self.assertEqual(
            after["verification_revisions"][0]["reason"],
            "synthetic corrected report revision",
        )
        self.assertEqual(after["assertions"]["claim_scope"], "TECHNICAL_SAME_SOURCE_CHAIN_ONLY")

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
        self.store.bind_object(object_type="artifact_manifest", object_ref=str(cv_path))
        invalidated = self.store.status()
        for name in ("data_verification", "source_integrity", "evidence_integrity", "claim_scope"):
            self.assertNotIn(name, invalidated["assertions"])
            self.assertEqual(invalidated["assertion_bindings"][name]["status"], "STALE")

    def test_report_scope_retention_requires_authorization(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        record = self.root / "retain_evidence.json"
        record.write_text(json.dumps({"status": "RETAINED"}), encoding="utf-8")
        self._write_final_delivery(
            analysis=analysis,
            resource_disposition={"status": "RETAINED", "evidence": str(record)},
        )
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertIn(
            "RESOURCE_RETENTION_UNAUTHORIZED",
            caught.exception.details["issues"],
        )
        self._write_final_delivery(
            analysis=analysis,
            resource_disposition={
                "status": "RETAINED",
                "authorization": "decision-retain-1",
                "evidence": str(record),
            },
        )
        result = self._service().verify_report_scope(
            evidence_summary=evidence,
            decision_id="scope1",
        )
        self.assertEqual(result["state"], "REPORT_READY")
        self.assertEqual(result["scientific_status"], "NOT_VERIFIED")
        self.assertEqual(
            result["workflow"]["objects"]["report_scope"]["verified"], True
        )

    def test_report_scope_rejects_resource_disposition_from_other_experiment(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        record = self.root / "other_experiment_resource.json"
        record.write_text(
            json.dumps({
                "project_id": "other-project",
                "run_id": "other-run",
                "resource_disposition": {"status": "STOPPED"},
            }),
            encoding="utf-8",
        )
        self._write_final_delivery(
            analysis=analysis,
            resource_disposition={"status": "STOPPED", "record": str(record)},
        )
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        issues = caught.exception.details["issues"]
        self.assertIn("RESOURCE_DISPOSITION_OTHER_PROJECT", issues)
        self.assertIn("RESOURCE_DISPOSITION_OTHER_RUN", issues)

    def test_report_scope_rejects_chart_from_wrong_source(self) -> None:
        evidence, analysis = self._reach_evidence_review()
        provenance = (
            analysis / "06_publication_figures" / "figure_provenance.json"
        )
        provenance.write_text(
            json.dumps({
                "charts": {
                    "chart_01": {
                        "chart_id": "chart_01",
                        "file_sha256": "0" * 64,
                        "spec_sha256": "0" * 64,
                    }
                }
            }),
            encoding="utf-8",
        )
        self._write_final_delivery(analysis=analysis)
        with self.assertRaisesRegex(Exception, "FINAL_DELIVERY_INVALID") as caught:
            self._service().verify_report_scope(
                evidence_summary=evidence,
                decision_id="scope1",
            )
        self.assertTrue(
            any(
                "APPROVED_CHART_SOURCE_MISMATCH:chart_01" in item
                for item in caught.exception.details["issues"]
            ),
            caught.exception.details["issues"],
        )


if __name__ == "__main__":
    unittest.main()
