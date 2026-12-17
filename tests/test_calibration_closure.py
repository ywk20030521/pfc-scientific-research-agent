from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pfc-calibration-validation"
sys.path.insert(0, str(SKILL / "scripts"))

from pfc_calibration import closure as cl  # noqa: E402
from pfc_calibration.spec_contracts import assert_target_isolation, TargetUse  # noqa: E402


CONDITION = cl.ModelConditionSnapshot(
    pfc_version="6.0", dimension="2D", contact_model="linear",
    particle_generation="uniform-radius", condition_fingerprint="COND-A",
    dataset_id="PFC300")


def _candidate_params() -> dict:
    return {"pb_E_GPa": 10.0, "pb_n": 0.25, "pb_cb": 1e5,
            "pb_phi": 0.5, "pb_mu": 0.3}


def _receipt(**overrides) -> cl.RunReceipt:
    fields = dict(
        tool_task_id="pfc-run-20261217-001", data_ref="runs/001/data.csv",
        data_sha256="a" * 64, pfc_version="6.0", dimension="2D",
        contact_model="linear",
        parameter_snapshot=_candidate_params(),
        executed_at="2026-12-17T10:00:00", seed=42,
        converged=True, numerical_stable=True,
        metrics={"E_GPa": 62.0, "poisson_ratio": 0.21,
                 "peak_strength_MPa": 33.0},
        metrics_hash="b" * 64, failure_mode="axial-splitting",
        failure_mode_normal=True, provenance_complete=True)
    fields.update(overrides)
    return cl.RunReceipt(**fields)


def _authorized_request(ledger: cl.ClosureLedger,
                        request_id: str = "req-1") -> object:
    req = ledger.create_trial_request(
        request_id=request_id, candidate_id="cand-1",
        parameters=_candidate_params(), condition=CONDITION,
        model_id="model-e-full10", expected_responses={"E_GPa": 61.5},
        expected_intervals={"E_GPa": 1.2}, domain_status="IN_DOMAIN",
        rationale="Pareto front top candidate")
    ledger.approve_parameters(request_id, True, operator="researcher")
    ledger.issue_operation_permit(request_id, cl.OperationPermit(
        permit_id="PERMIT-1", operator="researcher", decision="APPROVED",
        parameter_snapshot_hash=req.parameter_snapshot_hash,
        condition_fingerprint="COND-A", issued_at="2026-12-17T09:00:00"))
    return req


def _protocol(ledger: cl.ClosureLedger, registered_at: str = "2026-12-17T00:00:00",
              request_ids: list | None = None) -> cl.ValidationProtocol:
    proto = cl.ValidationProtocol.create(
        protocol_id="PROTO-UCS-BTS-1",
        condition_definition={"loading": "BTS", "geometry": "disc-d50",
                              "material_condition": "COND-A"},
        channel_tolerances={"BTS_MPa": 2.0},
        calibration_target_ids=["UCS", "E_static"],
        validation_target_ids=["BTS"],
        failure_mode_criteria="diametral-tensile-crack",
        repeatability={"n_repeats": 3, "allowed_dispersion": 0.15},
        applicability_scope="COND-A fingerprint only",
        registered_at=registered_at)
    proto.lock()
    ledger.register_protocol(proto, request_ids=request_ids or ["req-1"])
    return proto


class StateMachineTests(unittest.TestCase):
    def test_candidate_starts_predicted_and_cannot_skip(self) -> None:
        ledger = cl.ClosureLedger()
        req = ledger.create_trial_request(
            "req-skip", "cand-0", _candidate_params(), CONDITION, "m",
            {"E_GPa": 60.0})
        self.assertEqual(req.stage, cl.EvidenceStage.SURROGATE_PREDICTED)
        self.assertEqual(req.status, "REQUESTED")
        with self.assertRaises(ValueError):
            ledger.promote("req-skip", cl.EvidenceStage.PFC_VERIFIED)
        with self.assertRaises(ValueError):
            ledger.promote("req-skip",
                           cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_record_run_requires_authorization(self) -> None:
        ledger = cl.ClosureLedger()
        req = ledger.create_trial_request(
            "req-noauth", "cand-0", _candidate_params(), CONDITION, "m",
            {"E_GPa": 60.0})
        with self.assertRaises(ValueError):
            ledger.record_run("req-noauth", _receipt())
        # approving parameters is NOT authorizing a run
        ledger.approve_parameters("req-noauth", True, operator="r")
        with self.assertRaises(ValueError):
            ledger.record_run("req-noauth", _receipt())

    def test_two_step_authorization_and_snapshot_hash_guard(self) -> None:
        ledger = cl.ClosureLedger()
        req = _authorized_request(ledger)
        self.assertEqual(req.status, "AUTHORIZED")
        self.assertIsNotNone(req.permit)
        with self.assertRaises(ValueError):
            ledger.issue_operation_permit(
                "req-1", cl.OperationPermit(
                    permit_id="PERMIT-2", operator="r", decision="APPROVED",
                    parameter_snapshot_hash="wrong",
                    condition_fingerprint="COND-A"))

    def test_promote_requires_real_receipt_and_rejects_mock_refs(self) -> None:
        ledger = cl.ClosureLedger()
        _authorized_request(ledger)
        # quality fails (metrics missing) -> cannot promote
        ledger.record_run("req-1", _receipt(metrics={}, metrics_hash=""))
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        # mock/synthetic task ids are rejected by the evidence guard
        ledger.record_run("req-1", _receipt(tool_task_id="mock-run-1"))
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)

    def test_full_promotion_to_pfc_verified(self) -> None:
        ledger = cl.ClosureLedger()
        _authorized_request(ledger)
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True, reviewer="auditor")
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        req = ledger.requests["req-1"]
        self.assertEqual(req.stage, cl.EvidenceStage.PFC_VERIFIED)
        self.assertEqual(req.validation_status, "NOT_VERIFIED")


class QualityAndBackflowTests(unittest.TestCase):
    def test_five_class_classification(self) -> None:
        ledger = cl.ClosureLedger()
        _authorized_request(ledger)
        cases = [
            (_receipt(), cl.RunQuality.NORMAL_CONVERGED),
            (_receipt(converged=False),
             cl.RunQuality.NUMERICAL_INSTABILITY),
            (_receipt(numerical_stable=False),
             cl.RunQuality.NUMERICAL_INSTABILITY),
            (_receipt(metrics={}, metrics_hash=""),
             cl.RunQuality.METRIC_EXTRACTION_FAILED),
            (_receipt(dimension="3D"),
             cl.RunQuality.CONFIG_INCONSISTENT),
            (_receipt(contact_model="parallel-bond"),
             cl.RunQuality.CONFIG_INCONSISTENT),
            (_receipt(failure_mode_normal=False,
                      failure_mode="shear-band-anomaly"),
             cl.RunQuality.FAILURE_MODE_ANOMALY),
        ]
        for i, (receipt, expected) in enumerate(cases):
            req_id = "q%d" % i
            ledger.create_trial_request(
                req_id, "cand-%d" % i, _candidate_params(), CONDITION, "m",
                {"E_GPa": 60.0})
            ledger.approve_parameters(req_id, True, operator="r")
            req = ledger.requests[req_id]
            ledger.issue_operation_permit(req_id, cl.OperationPermit(
                permit_id="P-%s" % req_id, operator="r", decision="APPROVED",
                parameter_snapshot_hash=req.parameter_snapshot_hash,
                condition_fingerprint="COND-A"))
            ledger.record_run(req_id, receipt)
            self.assertEqual(ledger.requests[req_id].quality, expected)

    def test_backflow_policy(self) -> None:
        self.assertFalse(cl.backflow_decision(
            cl.RunQuality.NUMERICAL_INSTABILITY)["allowed"])
        self.assertFalse(cl.backflow_decision(
            cl.RunQuality.CONFIG_INCONSISTENT)["allowed"])
        self.assertFalse(cl.backflow_decision(
            cl.RunQuality.METRIC_EXTRACTION_FAILED)["allowed"])
        pending = cl.backflow_decision(
            cl.RunQuality.NORMAL_CONVERGED, audit_approved=False)
        self.assertFalse(pending["allowed"])
        self.assertEqual(pending["status"], "PENDING_AUDIT")
        ok = cl.backflow_decision(
            cl.RunQuality.NORMAL_CONVERGED, audit_approved=True)
        self.assertTrue(ok["allowed"])
        anomaly_default = cl.backflow_decision(
            cl.RunQuality.FAILURE_MODE_ANOMALY)
        self.assertFalse(anomaly_default["allowed"])
        anomaly_include = cl.backflow_decision(
            cl.RunQuality.FAILURE_MODE_ANOMALY, manual_review="INCLUDE")
        self.assertTrue(anomaly_include["allowed"])
        self.assertEqual(cl.BACKFLOW_POLICY["NORMAL_CONVERGED"],
                         "ALLOWED_AFTER_AUDIT")

    def test_ledger_backflow_requires_record(self) -> None:
        ledger = cl.ClosureLedger()
        ledger.create_trial_request(
            "req-norun", "cand-0", _candidate_params(), CONDITION, "m",
            {"E_GPa": 60.0})
        d = ledger.request_backflow("req-norun")
        self.assertFalse(d["allowed"])
        self.assertEqual(d["status"], "NO_RUN_RECORD")


class ValidationProtocolTests(unittest.TestCase):
    def test_promotion_without_protocol_refused(self) -> None:
        ledger = cl.ClosureLedger()
        _authorized_request(ledger)
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True, reviewer="auditor")
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_unlocked_or_unregistered_protocol_refused(self) -> None:
        ledger = cl.ClosureLedger()
        _authorized_request(ledger)
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        proto = cl.ValidationProtocol.create(
            "P-U", {"loading": "BTS"}, {"BTS_MPa": 2.0}, ["UCS"], ["BTS"])
        ledger.register_protocol(proto, request_ids=["req-1"])
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_preregistration_violation_refused(self) -> None:
        ledger = cl.ClosureLedger()
        _authorized_request(ledger)
        ledger.record_run("req-1", _receipt())  # executed 10:00
        ledger.mark_audit("req-1", True)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        # registered AFTER the run
        proto = _protocol(ledger, registered_at="2026-12-17T11:00:00")
        self.assertTrue(proto.locked)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_failed_validation_reports_validation_failed_and_blocks_retry(self) -> None:
        ledger = cl.ClosureLedger()
        _authorized_request(ledger)
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        _protocol(ledger)  # registered before 10:00
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 3.5, "met": False}},
            repeatability_satisfied=True, failure_mode_ok=True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(
            ledger.requests["req-1"].validation_status, "VALIDATION_FAILED")
        # retry-until-pass is forbidden: a VALIDATION_FAILED request must go
        # back through recalibration / a new request, not repeat validation
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 0.5, "met": True}},
            repeatability_satisfied=True, failure_mode_ok=True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_successful_validation_requires_all_clauses(self) -> None:
        # repeatability clause missing -> VALIDATION_FAILED (separate request)
        ledger = cl.ClosureLedger()
        for rid in ("req-1", "req-2"):
            _authorized_request(ledger, request_id=rid)
            ledger.record_run(rid, _receipt())
            ledger.mark_audit(rid, True)
            ledger.promote(rid, cl.EvidenceStage.PFC_VERIFIED)
        proto = _protocol(ledger, request_ids=["req-1", "req-2"])
        ledger.record_validation_result(
            "req-2", {"BTS_MPa": {"error": 1.0, "met": True}},
            repeatability_satisfied=False, failure_mode_ok=True)
        with self.assertRaises(ValueError):
            ledger.promote("req-2", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(
            ledger.requests["req-2"].validation_status, "VALIDATION_FAILED")
        # all clauses met on the untouched request -> promoted
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 1.0, "met": True}},
            repeatability_satisfied=True, failure_mode_ok=True)
        ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(
            ledger.requests["req-1"].stage,
            cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(
            ledger.requests["req-1"].validation_status,
            "INDEPENDENTLY_VALIDATED")

    def test_protocol_revision_new_version_no_retroactive_history(self) -> None:
        proto = cl.ValidationProtocol.create(
            "P-R", {"loading": "BTS"}, {"BTS_MPa": 2.0}, ["UCS"], ["BTS"])
        h1 = proto.lock()
        revised = proto.revise("tolerance refinement",
                               registered_at="2026-12-18T00:00:00")
        revised.channel_tolerances = {"BTS_MPa": 1.5}
        h2 = revised.lock()
        self.assertEqual(proto.version, 1)
        self.assertEqual(proto.protocol_hash, h1)
        self.assertEqual(revised.version, 2)
        self.assertNotEqual(h1, h2)
        self.assertEqual(revised.revision_history[0]["from_version"], 1)
        self.assertEqual(revised.revision_history[0]["reason"],
                         "tolerance refinement")
        # unlocked protocol cannot be revised
        with self.assertRaises(ValueError):
            cl.ValidationProtocol.create(
                "P-R2", {}, {}, ["UCS"], ["BTS"]).revise("x")

    def test_target_isolation_enforced_at_protocol_creation(self) -> None:
        with self.assertRaises(ValueError):
            cl.ValidationProtocol.create(
                "P-LEAK", {"loading": "BTS"}, {"BTS_MPa": 2.0},
                ["UCS", "BTS"], ["BTS"])
        summary = assert_target_isolation(
            [TargetUse("UCS", "calibration"), TargetUse("BTS", "validation")])
        self.assertEqual(summary["calibration"], ["UCS"])
        self.assertEqual(summary["validation"], ["BTS"])


class ReportCompletenessTests(unittest.TestCase):
    def test_report_fields_and_not_run_markers(self) -> None:
        ledger = cl.ClosureLedger()
        req = ledger.create_trial_request(
            "req-rep", "cand-0", _candidate_params(), CONDITION, "m",
            {"E_GPa": 60.0})
        report = ledger.report("req-rep")
        for field in ("parameter_snapshot", "evidence_stage",
                      "quality_classification", "validation_status",
                      "prediction_vs_real", "preregistered_protocol",
                      "incomplete_items", "honesty"):
            self.assertIn(field, report)
        self.assertEqual(report["evidence_stage"], "SURROGATE_PREDICTED")
        self.assertIsNone(report["prediction_vs_real"])
        self.assertIsNone(report["preregistered_protocol"])
        self.assertIn("real_run: NOT_RUN", report["incomplete_items"])
        self.assertIn("preregistered_validation_protocol: NOT_REGISTERED",
                      report["incomplete_items"])
        self.assertFalse(report["honesty"]["is_real_pfc_verified"])

    def test_report_after_full_loop(self) -> None:
        ledger = cl.ClosureLedger()
        _authorized_request(ledger)
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        _protocol(ledger)
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 1.0, "met": True}},
            repeatability_satisfied=True, failure_mode_ok=True)
        ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        report = ledger.report("req-1")
        self.assertEqual(report["incomplete_items"], ["NONE"])
        self.assertTrue(report["honesty"]["is_independently_validated"])
        self.assertIsNotNone(report["prediction_vs_real"])
        self.assertEqual(report["preregistered_protocol"]["protocol_id"],
                         "PROTO-UCS-BTS-1")


class AuditRegressionTests(unittest.TestCase):
    """Findings from the 2026-12-17 implementation review; each is a guard."""

    def _authorized_and_run(self, ledger: cl.ClosureLedger, rid: str = "req-1",
                            **receipt_kw) -> None:
        _authorized_request(ledger, request_id=rid)
        ledger.record_run(rid, _receipt(**receipt_kw))
        ledger.mark_audit(rid, True)

    def test_incomplete_provenance_blocks_promotion(self) -> None:
        ledger = cl.ClosureLedger()
        self._authorized_and_run(ledger, provenance_complete=False)
        self.assertEqual(ledger.requests["req-1"].quality,
                         cl.RunQuality.NORMAL_CONVERGED)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.SURROGATE_PREDICTED)

    def test_protocol_without_registered_at_blocks_promotion(self) -> None:
        ledger = cl.ClosureLedger()
        self._authorized_and_run(ledger)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        proto = cl.ValidationProtocol.create(
            "P-NOTIME", {"loading": "BTS"}, {"BTS_MPa": 2.0},
            ["UCS"], ["BTS"], registered_at="")
        proto.lock()
        ledger.register_protocol(proto, request_ids=["req-1"])
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 1.0, "met": True}},
            repeatability_satisfied=True, failure_mode_ok=True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(
            ledger.requests["req-1"].validation_status, "NOT_VERIFIED")

    def test_partial_channel_coverage_keeps_not_verified(self) -> None:
        ledger = cl.ClosureLedger()
        self._authorized_and_run(ledger)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        proto = cl.ValidationProtocol.create(
            "P-PARTIAL", {"loading": "BTS"},
            {"BTS_MPa": 2.0, "modulus_GPa": 1.0}, ["UCS"], ["BTS", "E"],
            registered_at="2026-12-17T00:00:00")
        proto.lock()
        ledger.register_protocol(proto, request_ids=["req-1"])
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 1.0, "met": True}},
            repeatability_satisfied=True, failure_mode_ok=True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        # incomplete coverage is NOT a measured failure: status stays
        # NOT_VERIFIED, never a silent partial VALIDATION_FAILED
        self.assertEqual(
            ledger.requests["req-1"].validation_status, "NOT_VERIFIED")


if __name__ == "__main__":
    unittest.main()
