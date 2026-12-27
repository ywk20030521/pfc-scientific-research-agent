from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pfc-calibration-validation"
sys.path.insert(0, str(SKILL / "scripts"))

from pfc_calibration import closure as cl  # noqa: E402
from pfc_calibration import ucs_bts_protocol as ubt  # noqa: E402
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


class CC06IdentityAndProtocolTests(unittest.TestCase):
    """CC06: identity independence, revision/conversion retention, UCS/BTS draft."""

    @staticmethod
    def _ident(sample_id, batch, specimen, condition, ref, digest):
        return cl.SampleIdentity(
            sample_id=sample_id, material_batch_id=batch,
            physical_specimen_id=specimen, test_condition_id=condition,
            raw_source_ref=ref, raw_data_sha256=digest, data_origin="SYNTHETIC")

    def test_same_batch_different_specimen_is_independent(self):
        reg = cl.IndependenceRegistry()
        reg.register(self._ident("dev-1", "batch-1", "spec-1", "UCS",
                                 "raw/dev1.csv", "1" * 64))
        reg.register(self._ident("val-1", "batch-1", "spec-2", "BTS",
                                 "raw/val1.csv", "2" * 64))
        result = reg.check_split(["dev-1"], ["val-1"])
        self.assertEqual(result["status"], "INDEPENDENT")
        self.assertTrue(result["allowed"])
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["evidence_gaps"], [])
        self.assertEqual(len(result["same_batch_pairs"]), 1)
        self.assertEqual(cl.assert_split_independence(
            reg, ["dev-1"], ["val-1"])["status"], "INDEPENDENT")

    def test_same_specimen_or_raw_data_renamed_reuse_detected(self):
        reg = cl.IndependenceRegistry()
        reg.register(self._ident("dev-1", "batch-1", "spec-1", "UCS",
                                 "raw/dev1.csv", "1" * 64))
        reg.register(self._ident("val-renamed", "batch-1", "spec-1", "BTS",
                                 "raw/other.csv", "9" * 64))
        res = reg.check_split(["dev-1"], ["val-renamed"])
        self.assertEqual(res["status"], "REUSE_OR_LEAKAGE_DETECTED")
        self.assertFalse(res["allowed"])
        self.assertEqual([c["code"] for c in res["conflicts"]],
                         ["SPECIMEN_REUSED"])
        # different specimen but identical raw data hash/ref
        reg.register(self._ident("dev-2", "batch-2", "spec-3", "UCS",
                                 "raw/dev1.csv", "1" * 64))
        reg.register(self._ident("val-2", "batch-3", "spec-4", "BTS",
                                 "raw/dev1_copy.csv", "1" * 64))
        res2 = reg.check_split(["dev-2"], ["val-2"])
        self.assertEqual(res2["status"], "REUSE_OR_LEAKAGE_DETECTED")
        codes = {c["code"] for c in res2["conflicts"]}
        self.assertIn("RAW_DATA_REUSED", codes)
        with self.assertRaises(ValueError):
            cl.assert_split_independence(reg, ["dev-2"], ["val-2"])

    def test_validation_truth_used_in_selection_detected(self):
        reg = cl.IndependenceRegistry()
        reg.register(self._ident("dev-1", "batch-1", "spec-1", "UCS",
                                 "raw/dev1.csv", "1" * 64))
        reg.register(self._ident("val-1", "batch-1", "spec-2", "BTS",
                                 "raw/val1.csv", "2" * 64))
        res = reg.check_split(["dev-1"], ["val-1"],
                              selection_input_ids=["dev-1", "val-1"])
        self.assertEqual(res["status"], "REUSE_OR_LEAKAGE_DETECTED")
        self.assertEqual([c["code"] for c in res["conflicts"]],
                         ["VALIDATION_TRUTH_USED_IN_SELECTION"])
        self.assertEqual(res["conflicts"][0]["validation_sample_ids"], ["val-1"])

    def test_unproven_independence_reported_as_gap(self):
        reg = cl.IndependenceRegistry()
        reg.register(cl.SampleIdentity(
            sample_id="dev-x", material_batch_id="", physical_specimen_id="spec-x",
            test_condition_id="UCS", raw_source_ref="", raw_data_sha256=""))
        reg.register(self._ident("val-1", "batch-1", "spec-2", "BTS",
                                 "raw/val1.csv", "2" * 64))
        res = reg.check_split(["dev-x"], ["val-1"])
        self.assertEqual(res["status"], "INDEPENDENCE_UNPROVEN")
        self.assertFalse(res["allowed"])
        missing = set(res["evidence_gaps"][0]["missing_fields"])
        self.assertIn("material_batch_id", missing)
        self.assertIn("raw_source_ref_or_raw_data_sha256", missing)
        unregistered = reg.check_split(["dev-unknown"], ["val-1"])
        self.assertEqual(unregistered["status"], "INDEPENDENCE_UNPROVEN")
        self.assertIn("identity_not_registered",
                      unregistered["evidence_gaps"][0]["missing_fields"])

    def test_protocol_revision_keeps_old_decision_and_hash(self):
        ledger = cl.ClosureLedger()
        _authorized_request(ledger, request_id="req-1")
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        proto = _protocol(ledger, request_ids=["req-1"])
        old_hash = proto.protocol_hash
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 3.5, "met": False}},
            repeatability_satisfied=True, failure_mode_ok=True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].validation_status,
                         "VALIDATION_FAILED")
        revised = proto.revise("tolerance refinement",
                               registered_at="2026-12-17T00:00:00")
        revised.channel_tolerances = {"BTS_MPa": 1.5}
        revised.lock()
        ledger.register_protocol(revised, request_ids=["req-1", "req-2"])
        self.assertIs(ledger.protocols["PROTO-UCS-BTS-1"], revised)
        archived = ledger.protocol_history["PROTO-UCS-BTS-1"]
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0].protocol_hash, old_hash)
        self.assertEqual(archived[0].version, 1)
        # old failed decision is retained and retry-until-pass still blocked
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 0.5, "met": True}},
            repeatability_satisfied=True, failure_mode_ok=True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].validation_status,
                         "VALIDATION_FAILED")
        # a new request can be judged under the revised locked version
        _authorized_request(ledger, request_id="req-2")
        ledger.record_run("req-2", _receipt())
        ledger.mark_audit("req-2", True)
        ledger.promote("req-2", cl.EvidenceStage.PFC_VERIFIED)
        ledger.record_validation_result(
            "req-2", {"BTS_MPa": {"error": 1.0, "met": True}},
            repeatability_satisfied=True, failure_mode_ok=True)
        ledger.promote("req-2", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        report = ledger.report("req-2")
        self.assertEqual(report["preregistered_protocol"]["version"], 2)
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.PFC_VERIFIED)

    def test_validation_to_development_requires_new_holdout(self):
        proto = cl.ValidationProtocol.create(
            "P-CONV", {"loading": "BTS"}, {"BTS_MPa": 2.0},
            ["UCS"], ["BTS", "BTS-2"])
        proto.lock()
        old_hash = proto.protocol_hash
        with self.assertRaises(ValueError):
            cl.ValidationProtocol.create(
                "P-UNLOCKED", {}, {"BTS_MPa": 1.0}, ["UCS"], ["BTS"]
            ).move_validation_to_development(["BTS"], ["BTS-NEW"], "x")
        with self.assertRaises(ValueError):
            proto.move_validation_to_development(["BTS"], [], "x")
        # moved target cannot be reused as the new holdout
        with self.assertRaises(ValueError):
            proto.move_validation_to_development(["BTS"], ["BTS"], "x")
        new = proto.move_validation_to_development(
            ["BTS"], ["BTS-NEW"], "BTS promoted to development",
            registered_at="2026-12-18T00:00:00")
        self.assertEqual(proto.version, 1)
        self.assertEqual(proto.protocol_hash, old_hash)
        self.assertEqual(proto.validation_target_ids, ["BTS", "BTS-2"])
        self.assertEqual(proto.calibration_target_ids, ["UCS"])
        self.assertEqual(new.version, 2)
        self.assertFalse(new.locked)
        self.assertIn("BTS", new.calibration_target_ids)
        self.assertEqual(new.validation_target_ids, ["BTS-2", "BTS-NEW"])
        self.assertNotIn("BTS", new.validation_target_ids)
        self.assertEqual(new.revision_history[0]["moved_to_development"],
                         ["BTS"])
        # ledger conversion archives v1 and registers locked v2
        ledger = cl.ClosureLedger()
        ledger.register_protocol(proto, request_ids=["req-1"])
        converted = ledger.convert_validation_to_development(
            "P-CONV", ["BTS"], ["BTS-NEW"], "conversion",
            registered_at="2026-12-18T00:00:00")
        self.assertTrue(converted.locked)
        self.assertEqual(converted.version, 2)
        self.assertIs(ledger.protocols["P-CONV"], converted)
        self.assertEqual(ledger.protocol_history["P-CONV"][0].protocol_hash,
                         old_hash)
        self.assertIn("CONVERT_VALIDATION_TO_DEVELOPMENT",
                      [e["event"] for e in ledger.events])

    def test_ucs_bts_draft_leaves_unknown_values_blank(self):
        draft = ubt.build_draft()
        self.assertEqual(draft["status"], "DRAFT_UNLOCKED")
        self.assertFalse(draft["locked"])
        self.assertEqual(draft["calibration_target_ids"], ["UCS"])
        self.assertEqual(draft["validation_target_ids"], ["BTS"])
        self.assertEqual(draft["aggregation_rule"], "ALL_CHANNELS")
        self.assertIn("INTERVAL_BOUND", draft["prediction_interval_basis"])
        self.assertIn("never unseals", draft["unsealing"])
        self.assertIn("VALIDATION_FAILED", draft["failure_handling"])
        self.assertIn("NEW holdout", draft["failure_handling"])
        self.assertFalse(draft["fabricate_when_missing"])
        readiness = draft["readiness"]
        self.assertFalse(readiness["ready_to_lock"])
        for field in ("candidate_families",
                      "failure_location_prediction_method",
                      "applicability_scope", "failure_mode_criteria",
                      "threshold_source", "repeatability.n_repeats",
                      "repeatability.allowed_dispersion", "registered_at",
                      "channel_tolerances.BTS_splitting_strength_MPa"):
            self.assertIn(field, readiness["missing_required_fields"])
        self.assertTrue(all(v is None for v in
                            draft["channel_tolerances"].values()))
        with self.assertRaises(ValueError) as ctx:
            ubt.to_validation_protocol(draft)
        self.assertIn("PROTOCOL_DRAFT_INCOMPLETE", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx2:
            ubt.require_valid_observations(None)
        self.assertIn("NO_VALID_OBSERVATION", str(ctx2.exception))
        with self.assertRaises(ValueError):
            ubt.require_valid_observations([{"channel": "BTS", "value": None}])

    def test_complete_ucs_bts_draft_builds_unlocked_protocol_only(self):
        inputs = {
            "channel_tolerances": {
                "UCS_peak_nominal_stress_MPa": 2.0,
                "UCS_modulus_GPa": 1.5,
                "BTS_nominal_strength_MPa": 1.0,
                "BTS_splitting_strength_MPa": 1.0},
            "threshold_source": "SYNTHETIC_TEST_THRESHOLDS_NOT_RESEARCHER_DATA",
            "candidate_families": [{"family_id": "SYN-FAMILY-1",
                                    "parameters": "declared"}],
            "candidate_selection_rationale": "synthetic unit-test rationale",
            "failure_location_prediction_method":
                "synthetic declared method; not validated",
            "applicability_scope": "SYNTHETIC UNUT-ONLY scope",
            "failure_mode_criteria": "synthetic: diametral splitting evidence",
            "repeatability": {"n_repeats": 3, "allowed_dispersion": 0.15},
            "registered_at": "2026-12-22T00:00:00"}
        draft = ubt.build_draft(inputs)
        self.assertTrue(draft["readiness"]["ready_to_lock"])
        proto = ubt.to_validation_protocol(draft)
        self.assertFalse(proto.locked)
        self.assertEqual(proto.protocol_hash, "")
        self.assertEqual(proto.calibration_target_ids, ["UCS"])
        self.assertEqual(proto.validation_target_ids, ["BTS"])
        digest = proto.lock()
        self.assertTrue(proto.locked)
        self.assertTrue(digest)
        # locking a draft never implies validation: no ledger stage changes
        ledger = cl.ClosureLedger()
        ledger.register_protocol(proto, request_ids=[])
        self.assertEqual(ledger.requests, {})
        self.assertEqual(proto.acceptance_rule, "ALL_CHANNELS")
        valid = ubt.require_valid_observations(
            [{"channel": "BTS_splitting_strength_MPa", "value": 6.3}])
        self.assertEqual(len(valid), 1)


class CC06R1RegressionTests(unittest.TestCase):
    """CC06-R1: numeric validation guard, binding/history, independence path."""

    def _fixture(self, executed_at="2026-12-17T10:00:00",
                 registered_at="2026-12-17T00:00:00", protocol_timeout=2.0):
        ledger = cl.ClosureLedger()
        _authorized_request(ledger, request_id="req-1")
        proto = cl.ValidationProtocol.create(
            "PROTO-R1", {"loading": "BTS"}, {"BTS_MPa": protocol_timeout},
            ["UCS"], ["BTS"], registered_at=registered_at)
        proto.lock()
        ledger.register_protocol(proto, request_ids=["req-1"])
        ledger.record_run("req-1", _receipt(executed_at=executed_at))
        ledger.mark_audit("req-1", True, reviewer="synthetic-test-only")
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        return ledger, proto

    def _record_and_promote(self, ledger, errors, repeat=True, failure=True):
        ledger.record_validation_result("req-1", errors, repeat, failure)
        ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_numeric_error_tolerance_conflict_and_extra_channel_guard(self):
        ledger, _ = self._fixture()
        with self.assertRaises(ValueError):
            self._record_and_promote(
                ledger, {"BTS_MPa": {"error": 99.0, "met": True}})
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.PFC_VERIFIED)
        self.assertEqual(ledger.requests["req-1"].validation_status,
                         "VALIDATION_FAILED")

        ledger2, _ = self._fixture()
        with self.assertRaises(ValueError):
            self._record_and_promote(
                ledger2, {"BTS_MPa": {"error": 0.5, "met": False}})
        self.assertEqual(ledger2.requests["req-1"].validation_status,
                         "VALIDATION_FAILED")

        # non-criterion extra channel (even failed) must not change verdict
        ledger3, _ = self._fixture()
        self._record_and_promote(
            ledger3,
            {"BTS_MPa": {"error": 1.0, "met": True},
             "EXTRA_DIAGNOSTIC": {"error": 999.0, "met": False}})
        self.assertEqual(ledger3.requests["req-1"].stage,
                         cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

        # non-finite channel error is invalid evidence -> stays NOT_VERIFIED
        ledger4, _ = self._fixture()
        with self.assertRaises(ValueError):
            self._record_and_promote(
                ledger4, {"BTS_MPa": {"error": float("nan"), "met": True}})
        self.assertEqual(ledger4.requests["req-1"].stage,
                         cl.EvidenceStage.PFC_VERIFIED)
        self.assertEqual(ledger4.requests["req-1"].validation_status,
                         "NOT_VERIFIED")

        # numeric-only criterion without declared flag still judged by value
        ledger5, _ = self._fixture()
        self._record_and_promote(ledger5, {"BTS_MPa": {"error": 1.0}})
        self.assertEqual(ledger5.requests["req-1"].stage,
                         cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_timezone_ordering_and_missing_execution_time(self):
        # 01:00+08:00 is 17:00 UTC previous day, earlier than 00:00 UTC
        ledger, _ = self._fixture(
            executed_at="2026-12-17T01:00:00+08:00",
            registered_at="2026-12-17T00:00:00+00:00")
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 0.1, "met": True}}, True, True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.PFC_VERIFIED)
        self.assertEqual(ledger.requests["req-1"].validation_status,
                         "NOT_VERIFIED")

        # missing execution time cannot prove preregistration
        ledger2, _ = self._fixture(executed_at="")
        ledger2.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 0.1, "met": True}}, True, True)
        with self.assertRaises(ValueError):
            ledger2.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger2.requests["req-1"].stage,
                         cl.EvidenceStage.PFC_VERIFIED)

        # aware positive: 09:00+08:00 = 01:00 UTC > 00:00 UTC
        ledger3, _ = self._fixture(
            executed_at="2026-12-17T09:00:00+08:00",
            registered_at="2026-12-17T00:00:00+00:00")
        self._record_and_promote(
            ledger3, {"BTS_MPa": {"error": 0.1, "met": True}})
        self.assertEqual(ledger3.requests["req-1"].stage,
                         cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_protocol_binding_revision_and_archive_snapshot(self):
        ledger, proto = self._fixture()
        req = ledger.requests["req-1"]
        self.assertEqual(req.validation_protocol_binding["version"], 1)
        old_hash = proto.protocol_hash
        req.validation_status = "NOT_VERIFIED"
        with self.assertRaises(ValueError):
            self._record_and_promote(
                ledger, {"BTS_MPa": {"error": 3.5, "met": False}})
        before = ledger.report("req-1")["preregistered_protocol"]
        revised = proto.revise("synthetic revision",
                               registered_at="2026-12-18T00:00:00")
        revised.channel_tolerances = {"BTS_MPa": 99.0}
        revised.lock()
        ledger.register_protocol(revised, request_ids=["req-1"])
        after = ledger.report("req-1")["preregistered_protocol"]
        self.assertEqual(before, after)
        self.assertEqual(after["version"], 1)
        self.assertEqual(after["hash"], old_hash)
        # mutating the old object does not rewrite archive or binding
        proto.channel_tolerances["BTS_MPa"] = 777.0
        self.assertEqual(
            ledger.protocol_history["PROTO-R1"][0].channel_tolerances["BTS_MPa"],
            2.0)
        self.assertEqual(
            req.validation_protocol_binding["channel_tolerances"]["BTS_MPa"],
            2.0)
        # failed decision retained; new threshold cannot overturn it
        ledger.record_validation_result(
            "req-1", {"BTS_MPa": {"error": 0.5, "met": True}}, True, True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(req.validation_status, "VALIDATION_FAILED")
        self.assertEqual(req.stage, cl.EvidenceStage.PFC_VERIFIED)

    def test_selection_alias_unknown_and_empty_development_gaps(self):
        reg = cl.IndependenceRegistry()
        for sid, src, cond in (("dev", "A", "UCS"), ("hold", "B", "BTS"),
                               ("alias", "B", "BTS")):
            reg.register(cl.SampleIdentity(
                sid, "batch", src, cond, "raw/" + src, src.lower() * 64,
                "SYNTHETIC"))
        alias = reg.check_split(["dev"], ["hold"], ["alias"])
        self.assertFalse(alias["allowed"])
        self.assertEqual(alias["status"], "REUSE_OR_LEAKAGE_DETECTED")
        self.assertEqual(alias["conflicts"][0]["code"],
                         "VALIDATION_TRUTH_USED_IN_SELECTION")
        unknown = reg.check_split(["dev"], ["hold"], ["unregistered"])
        self.assertFalse(unknown["allowed"])
        self.assertEqual(unknown["status"], "INDEPENDENCE_UNPROVEN")
        empty_dev = reg.check_split([], ["hold"])
        self.assertFalse(empty_dev["allowed"])
        self.assertEqual(empty_dev["status"], "INDEPENDENCE_UNPROVEN")
        # positive: selection using only development sample is independent
        ok = reg.check_split(["dev"], ["hold"], ["dev"])
        self.assertTrue(ok["allowed"])
        self.assertEqual(ok["status"], "INDEPENDENT")

    def test_move_validation_rejects_reused_or_duplicate_holdout(self):
        proto = cl.ValidationProtocol.create(
            "P-R1-CONV", {"loading": "BTS"}, {"BTS_MPa": 2.0},
            ["UCS"], ["BTS-1", "BTS-2"])
        proto.lock()
        for bad_new in (["BTS-1"], ["BTS-2"], ["NEW", "NEW"],
                        ["NEW", "BTS-2"], ["UCS"]):
            with self.assertRaises(ValueError):
                proto.move_validation_to_development(
                    ["BTS-1"], bad_new, "synthetic")
        new = proto.move_validation_to_development(
            ["BTS-1"], ["NEW"], "synthetic")
        self.assertEqual(new.validation_target_ids, ["BTS-2", "NEW"])
        self.assertEqual(new.calibration_target_ids, ["UCS", "BTS-1"])
        self.assertEqual(proto.validation_target_ids, ["BTS-1", "BTS-2"])

    def test_candidate_freeze_and_invalid_draft_fields_blocked(self):
        args = dict(
            candidate_families=[{"family_id": "A"}],
            candidate_selection_rationale="first rationale",
            threshold_source="synthetic",
            failure_location_prediction_method="synthetic method",
            failure_mode_criteria="synthetic criteria",
            applicability_scope="synthetic scope",
            channel_tolerances={k: 1.0 for k in ubt.CHANNEL_TOLERANCE_KEYS},
            repeatability={"n_repeats": 3, "allowed_dispersion": 0.1},
            registered_at="2026-12-17T00:00:00")

        def locked(fields):
            proto = ubt.to_validation_protocol(ubt.build_draft(fields))
            return proto, proto.lock()

        x, hx = locked(args)
        y, hy = locked(dict(
            args, candidate_families=[{"family_id": "B"}],
            candidate_selection_rationale="different rationale"))
        self.assertNotEqual(hx, hy)
        self.assertEqual(
            x.condition_definition["candidate_families"],
            [{"family_id": "A"}])
        self.assertEqual(
            x.condition_definition["candidate_selection_rationale"],
            "first rationale")
        self.assertEqual(
            y.condition_definition["candidate_families"],
            [{"family_id": "B"}])
        invalid_cases = [
            dict(repeatability={"n_repeats": -1, "allowed_dispersion": 0.1}),
            dict(repeatability={"n_repeats": 0, "allowed_dispersion": 0.1}),
            dict(repeatability={"n_repeats": 3, "allowed_dispersion": -0.1}),
            dict(repeatability={"n_repeats": 3,
                                "allowed_dispersion": float("nan")}),
            dict(channel_tolerances={k: -1.0
                                     for k in ubt.CHANNEL_TOLERANCE_KEYS}),
            dict(channel_tolerances={k: 0.0
                                     for k in ubt.CHANNEL_TOLERANCE_KEYS}),
            dict(aggregation_rule="ANY_CHANNEL"),
            dict(registered_at="not-a-time"),
        ]
        for override in invalid_cases:
            with self.subTest(override=override):
                with self.assertRaises(ValueError):
                    ubt.to_validation_protocol(
                        ubt.build_draft(dict(args, **override)))
        for bad_tol in (-1.0, 0.0, float("nan")):
            with self.assertRaises(ValueError):
                cl.ValidationProtocol.create(
                    "P-BAD", {}, {"x": bad_tol}, ["UCS"], ["BTS"])
        with self.assertRaises(ValueError):
            cl.ValidationProtocol.create(
                "P-BAD", {}, {"x": 1.0}, ["UCS"], ["BTS"],
                repeatability={"n_repeats": -1, "allowed_dispersion": 0.1})
        with self.assertRaises(ValueError):
            cl.ValidationProtocol.create(
                "P-BAD", {}, {"x": 1.0}, ["UCS"], ["BTS"],
                acceptance_rule="ANY_CHANNEL")
        with self.assertRaises(ValueError):
            cl.ValidationProtocol.create(
                "P-BAD", {}, {"x": 1.0}, ["UCS"], ["BTS"],
                registered_at="bad-time")

    def test_ucs_bts_promotion_cannot_skip_independence_check(self):
        args = dict(
            candidate_families=[{"family_id": "A"}],
            candidate_selection_rationale="synthetic rationale",
            threshold_source="synthetic",
            failure_location_prediction_method="synthetic",
            failure_mode_criteria="synthetic",
            applicability_scope="synthetic",
            channel_tolerances={k: 1.0 for k in ubt.CHANNEL_TOLERANCE_KEYS},
            repeatability={"n_repeats": 3, "allowed_dispersion": 0.1},
            registered_at="2026-12-17T00:00:00",
            development_sample_ids=["dev-1"],
            validation_sample_ids=["val-1"],
            selection_input_ids=["dev-1"])
        ledger = cl.ClosureLedger()
        _authorized_request(ledger, request_id="req-1")
        proto = ubt.to_validation_protocol(ubt.build_draft(args))
        proto.lock()
        ledger.register_protocol(proto, request_ids=["req-1"])
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        errors = {k: {"error": 0.1, "met": True}
                  for k in ubt.CHANNEL_TOLERANCE_KEYS}
        ledger.record_validation_result("req-1", errors, True, True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.PFC_VERIFIED)
        self.assertEqual(ledger.requests["req-1"].validation_status,
                         "NOT_VERIFIED")
        reg = cl.IndependenceRegistry()
        reg.register(cl.SampleIdentity(
            "dev-1", "batch-1", "spec-1", "UCS", "raw/dev1.csv",
            "1" * 64, "SYNTHETIC"))
        reg.register(cl.SampleIdentity(
            "val-1", "batch-1", "spec-2", "BTS", "raw/val1.csv",
            "2" * 64, "SYNTHETIC"))
        check = ledger.check_protocol_independence("DRAFT-UCS-DEV-BTS-HOLDOUT",
                                                   reg)
        self.assertTrue(check["allowed"])
        self.assertEqual(check["status"], "INDEPENDENT")
        ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)


class CC06R2RegressionTests(unittest.TestCase):
    """CC06-R2: locked split groups, tamper checks, strict evidence rules."""

    @staticmethod
    def _draft_args():
        return dict(
            candidate_families=[{"family_id": "A"}],
            candidate_selection_rationale="synthetic rationale for R2",
            threshold_source="synthetic",
            failure_location_prediction_method="synthetic",
            failure_mode_criteria="synthetic",
            applicability_scope="synthetic",
            channel_tolerances={k: 1.0 for k in ubt.CHANNEL_TOLERANCE_KEYS},
            repeatability={"n_repeats": 3, "allowed_dispersion": 0.1},
            registered_at="2026-12-17T00:00:00",
            development_sample_ids=["dev"],
            validation_sample_ids=["hold"],
            selection_input_ids=["dev"])

    @staticmethod
    def _registry():
        reg = cl.IndependenceRegistry()
        for sid, cond, src in (
                ("dev", "UCS", "a"), ("hold", "BTS", "b"),
                ("alias", "BTS", "b"), ("other", "BTS", "c")):
            reg.register(cl.SampleIdentity(
                sid, "batch", "spec-" + src, cond, "raw/" + src,
                src * 64, "SYNTHETIC"))
        return reg

    def _draft_fixture(self):
        ledger = cl.ClosureLedger()
        _authorized_request(ledger, request_id="req-1")
        args = self._draft_args()
        draft = ubt.build_draft(args)
        proto = ubt.to_validation_protocol(draft)
        proto.lock()
        ledger.register_protocol(proto, request_ids=["req-1"])
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        errors = {k: {"error": 0.1, "met": True}
                  for k in ubt.CHANNEL_TOLERANCE_KEYS}
        ledger.record_validation_result("req-1", errors, True, True)
        return ledger, proto, draft

    def test_r2_locked_groups_cannot_be_replaced_and_conflicts_win(self):
        ledger, proto, _ = self._draft_fixture()
        reg = self._registry()
        # replacing or deleting locked groups is refused, never recorded as OK
        with self.assertRaises(ValueError):
            ledger.check_protocol_independence(
                proto.protocol_id, reg, validation_ids=["other"])
        with self.assertRaises(ValueError):
            ledger.check_protocol_independence(
                proto.protocol_id, reg, selection_input_ids=[])
        with self.assertRaises(ValueError):
            ledger.check_protocol_independence(
                proto.protocol_id, reg, development_ids=[])
        self.assertEqual(ledger.independence_checks, [])
        # draft cannot opt out of the mandatory independence check
        opt_out = ubt.build_draft(self._draft_args())
        opt_out["requires_independence_check"] = False
        with self.assertRaises(ValueError):
            ubt.to_validation_protocol(opt_out)
        # positive legitimate split
        ok = ledger.check_protocol_independence(proto.protocol_id, reg)
        self.assertEqual(ok["status"], "INDEPENDENT")
        self.assertTrue(ok["allowed"])
        # later conflicting check cannot be masked by the earlier success
        reg.samples["dev"].physical_specimen_id = "spec-b"
        conflict = ledger.check_protocol_independence(proto.protocol_id, reg)
        self.assertEqual(conflict["status"], "REUSE_OR_LEAKAGE_DETECTED")
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.PFC_VERIFIED)
        self.assertEqual(ledger.requests["req-1"].validation_status,
                         "NOT_VERIFIED")

    def test_r2_locked_registration_time_and_history_snapshot(self):
        ledger = cl.ClosureLedger()
        _authorized_request(ledger, request_id="req-1")
        proto = cl.ValidationProtocol.create(
            "P-R2-T", {"loading": "BTS"}, {"BTS_MPa": 2.0},
            ["UCS"], ["BTS"], registered_at="2026-12-18T00:00:00")
        proto.lock()
        proto.registered_at = "2026-12-17T00:00:00"
        with self.assertRaises(ValueError):
            ledger.register_protocol(proto, request_ids=["req-1"])
        # archived history uses the registration-time snapshot, not a mutated object
        ledger2 = cl.ClosureLedger()
        _authorized_request(ledger2, request_id="req-1")
        proto2 = cl.ValidationProtocol.create(
            "P-R2-S", {"loading": "BTS"}, {"BTS_MPa": 2.0},
            ["UCS"], ["BTS"], registered_at="2026-12-17T00:00:00")
        proto2.lock()
        ledger2.register_protocol(proto2, request_ids=["req-1"])
        revised = proto2.revise("synthetic revision",
                                registered_at="2026-12-18T00:00:00")
        revised.lock()
        proto2.channel_tolerances["BTS_MPa"] = 777.0
        proto2.registered_at = "2026-12-16T00:00:00"
        ledger2.register_protocol(revised, request_ids=["req-1"])
        archived = ledger2.protocol_history["P-R2-S"][0]
        self.assertEqual(archived.channel_tolerances["BTS_MPa"], 2.0)
        self.assertEqual(archived.registered_at, "2026-12-17T00:00:00")
        self.assertEqual(archived.protocol_hash, proto2.protocol_hash)

    def test_r2_strict_booleans_empty_criteria_and_revision_rules(self):
        ledger, proto, _ = self._draft_fixture()
        # numeric tolerance/error must reject booleans
        with self.assertRaises(ValueError):
            cl.ValidationProtocol.create(
                "P-BOOL-TOL", {}, {"x": True}, ["UCS"], ["BTS"])
        # empty criterion cannot be created, locked, or promoted
        with self.assertRaises(ValueError):
            cl.ValidationProtocol.create(
                "P-EMPTY", {}, {}, ["UCS"], ["BTS"])
        ledger_empty = cl.ClosureLedger()
        _authorized_request(ledger_empty, request_id="req-1")
        p_empty = cl.ValidationProtocol.create(
            "P-EMPTY-LOCK", {}, {"BTS_MPa": 2.0}, ["UCS"], ["BTS"],
            registered_at="2026-12-17T00:00:00")
        p_empty.lock()
        p_empty.channel_tolerances = {}
        with self.assertRaises(ValueError):
            p_empty.lock()
        # revision re-lock must revalidate rule (ANY_CHANNEL forbidden)
        revised = proto.revise("revision", registered_at="2026-12-18T00:00:00")
        revised.acceptance_rule = "ANY_CHANNEL"
        with self.assertRaises(ValueError):
            revised.lock()

        # invalid strict-boolean clause fields stay NOT_VERIFIED; real failures persist
        args = self._draft_args()
        for repeat, failure, expected_status in (
                ("false", True, "NOT_VERIFIED"),
                (True, "false", "NOT_VERIFIED"),
                (False, True, "VALIDATION_FAILED"),
                (True, False, "VALIDATION_FAILED")):
            with self.subTest(repeat=repeat, failure=failure):
                l = cl.ClosureLedger()
                _authorized_request(l, request_id="req-1")
                d = ubt.build_draft(args)
                p = ubt.to_validation_protocol(d)
                p.lock()
                l.register_protocol(p, request_ids=["req-1"])
                l.record_run("req-1", _receipt())
                l.mark_audit("req-1", True)
                l.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
                reg = self._registry()
                l.check_protocol_independence(p.protocol_id, reg)
                errors = {k: {"error": 0.1, "met": True}
                          for k in ubt.CHANNEL_TOLERANCE_KEYS}
                l.record_validation_result("req-1", errors, repeat, failure)
                with self.assertRaises(ValueError):
                    l.promote("req-1",
                              cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
                self.assertEqual(l.requests["req-1"].validation_status,
                                 expected_status)
                self.assertEqual(l.requests["req-1"].stage,
                                 cl.EvidenceStage.PFC_VERIFIED)
    def test_r2_boolean_error_and_valid_positive_path(self):
        args = self._draft_args()
        l = cl.ClosureLedger()
        _authorized_request(l, request_id="req-1")
        p = ubt.to_validation_protocol(ubt.build_draft(args))
        p.lock()
        l.register_protocol(p, request_ids=["req-1"])
        l.record_run("req-1", _receipt())
        l.mark_audit("req-1", True)
        l.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        reg = self._registry()
        # positive path succeeds with legitimate independent split
        self.assertEqual(
            l.check_protocol_independence(p.protocol_id, reg)["status"],
            "INDEPENDENT")
        errors = {k: {"error": 0.1, "met": True}
                  for k in ubt.CHANNEL_TOLERANCE_KEYS}
        l.record_validation_result("req-1", errors, True, True)
        l.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(l.requests["req-1"].stage,
                         cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        # boolean error rejected as invalid evidence
        l2 = cl.ClosureLedger()
        _authorized_request(l2, request_id="req-1")
        p2 = ubt.to_validation_protocol(ubt.build_draft(args))
        p2.lock()
        l2.register_protocol(p2, request_ids=["req-1"])
        l2.record_run("req-1", _receipt())
        l2.mark_audit("req-1", True)
        l2.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        l2.check_protocol_independence(p2.protocol_id, self._registry())
        bad = dict(errors)
        first = next(iter(bad))
        bad[first] = {"error": False, "met": True}
        l2.record_validation_result("req-1", bad, True, True)
        with self.assertRaises(ValueError):
            l2.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(l2.requests["req-1"].validation_status, "NOT_VERIFIED")


class CC06R3RegressionTests(unittest.TestCase):
    """CC06-R3: mixed missing/failure retention and detached check results."""

    @staticmethod
    def _fixture():
        args = dict(CC06R2RegressionTests._draft_args())
        ledger = cl.ClosureLedger()
        _authorized_request(ledger, request_id="req-1")
        proto = ubt.to_validation_protocol(ubt.build_draft(args))
        proto.lock()
        ledger.register_protocol(proto, request_ids=["req-1"])
        ledger.record_run("req-1", _receipt())
        ledger.mark_audit("req-1", True)
        ledger.promote("req-1", cl.EvidenceStage.PFC_VERIFIED)
        return ledger, proto

    @staticmethod
    def _good():
        return {k: {"error": 0.1, "met": True}
                for k in ubt.CHANNEL_TOLERANCE_KEYS}

    def test_r3_missing_channel_does_not_mask_explicit_failure(self):
        keys = ubt.CHANNEL_TOLERANCE_KEYS
        for flag in ("repeat", "mode", "error"):
            with self.subTest(flag=flag):
                ledger, _ = self._fixture()
                partial = self._good()
                del partial[keys[-1]]
                if flag == "error":
                    partial[keys[0]] = {"error": 9.0, "met": False}
                ledger.record_validation_result(
                    "req-1", partial, flag != "repeat", flag != "mode")
                with self.assertRaises(ValueError):
                    ledger.promote(
                        "req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
                self.assertEqual(
                    ledger.requests["req-1"].validation_status,
                    "VALIDATION_FAILED")
                latest = ledger.requests["req-1"].validation_attempts[-1]
                self.assertEqual(latest["status"], "VALIDATION_FAILED")
                self.assertEqual(latest["unmeasured_channels"], [keys[-1]])
                if flag == "error":
                    self.assertEqual(
                        latest["failed_channels"][0]["channel"], keys[0])
                else:
                    self.assertEqual(
                        latest["failed_clauses"][0]["clause"],
                        "repeatability_satisfied" if flag == "repeat"
                        else "failure_mode_ok")
                # the same request cannot be retried with replacement values
                ledger.record_validation_result(
                    "req-1", self._good(), True, True)
                with self.assertRaises(ValueError):
                    ledger.promote(
                        "req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
                self.assertEqual(
                    ledger.requests["req-1"].validation_status,
                    "VALIDATION_FAILED")
                self.assertEqual(ledger.requests["req-1"].stage,
                                 cl.EvidenceStage.PFC_VERIFIED)

    def test_r3_incomplete_only_and_invalid_input_stay_not_verified(self):
        keys = ubt.CHANNEL_TOLERANCE_KEYS
        ledger, proto = self._fixture()
        ledger.check_protocol_independence(
            proto.protocol_id, CC06R2RegressionTests._registry())
        partial = self._good()
        del partial[keys[-1]]
        ledger.record_validation_result("req-1", partial, True, True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].validation_status,
                         "NOT_VERIFIED")
        latest = ledger.requests["req-1"].validation_attempts[-1]
        self.assertEqual(latest["unmeasured_channels"], [keys[-1]])
        # invalid strict-boolean evidence remains missing/invalid, not failed
        ledger2, proto2 = self._fixture()
        ledger2.check_protocol_independence(
            proto2.protocol_id, CC06R2RegressionTests._registry())
        partial2 = self._good()
        del partial2[keys[-1]]
        ledger2.record_validation_result("req-1", partial2, "false", True)
        with self.assertRaises(ValueError):
            ledger2.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger2.requests["req-1"].validation_status,
                         "NOT_VERIFIED")
        self.assertEqual(
            ledger2.requests["req-1"].validation_attempts[-1]["status"],
            "NOT_VERIFIED")
        # completing the missing evidence later is allowed for a pure gap
        ledger.record_validation_result("req-1", self._good(), True, True)
        ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)

    def test_r3_independence_result_is_detached_from_ledger(self):
        ledger, proto = self._fixture()
        reg = CC06R2RegressionTests._registry()
        ok = ledger.check_protocol_independence(proto.protocol_id, reg)
        self.assertEqual(ok["status"], "INDEPENDENT")
        ok["protocol_id"] = "anonymous"
        ok["development_ids"].append("tampered")
        ok["conflicts"].append({"code": "FAKE"})
        stored = ledger.independence_checks[-1]
        self.assertEqual(stored["protocol_id"], proto.protocol_id)
        self.assertEqual(stored["development_ids"], ["dev"])
        self.assertEqual(stored["conflicts"], [])
        # mutate a real conflict return value: ledger record must remain intact
        reg2 = CC06R2RegressionTests._registry()
        reg2.samples["dev"].physical_specimen_id = "spec-b"
        conflict = ledger.check_protocol_independence(proto.protocol_id, reg2)
        self.assertEqual(conflict["status"], "REUSE_OR_LEAKAGE_DETECTED")
        conflict.pop("protocol_id", None)
        conflict["conflicts"].clear()
        stored_conflict = ledger.independence_checks[-1]
        self.assertEqual(stored_conflict["protocol_id"], proto.protocol_id)
        self.assertTrue(stored_conflict["conflicts"])
        ledger.record_validation_result("req-1", self._good(), True, True)
        with self.assertRaises(ValueError):
            ledger.promote("req-1", cl.EvidenceStage.SCIENTIFICALLY_VALIDATED)
        self.assertEqual(ledger.requests["req-1"].stage,
                         cl.EvidenceStage.PFC_VERIFIED)
        self.assertEqual(ledger.requests["req-1"].validation_status,
                         "NOT_VERIFIED")


if __name__ == "__main__":
    unittest.main()
