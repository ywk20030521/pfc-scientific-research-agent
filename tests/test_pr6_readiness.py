from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pfc-calibration-validation"
sys.path.insert(0, str(SKILL / "scripts"))

import run_pr6_readiness as rpr  # noqa: E402
from pfc_calibration import ucs_bts_protocol as ubt  # noqa: E402


class ReadinessGateTests(unittest.TestCase):
    def test_default_state_not_ready_and_not_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = rpr.run(out_path=os.path.join(tmp, "r.json"))
        self.assertEqual(report["readiness_status"], "NOT_READY")
        self.assertFalse(any(report["gates"].values()))
        self.assertEqual(report["real_pfc_e2e"]["status"], "NOT_RUN")
        self.assertEqual(report["evidence_status"]["current_stage"],
                         "SURROGATE_PREDICTED")
        self.assertTrue(report["evidence_status"]["offline_substitute_forbidden"])
        gaps = {g["path"]: g["status"] for g in report["new_data_requirements"]}
        self.assertEqual(gaps["training/soil_scale_pfc_scans/"], "MISSING")
        self.assertEqual(gaps["training/multicondition_targets/"], "MISSING")
        self.assertIn("土尺度", " ".join(
            g["why"] for g in report["new_data_requirements"]))

    def test_protocol_template_is_draft_not_locked(self) -> None:
        self.assertTrue(rpr.TEMPLATE_PATH and os.path.isfile(rpr.TEMPLATE_PATH))
        text = Path(rpr.TEMPLATE_PATH).read_text(encoding="utf-8")
        self.assertIn("DRAFT", text)
        self.assertIn("PREREGISTRATION_VIOLATION", text)
        check = rpr.check_preregistered_protocol()
        self.assertEqual(check["status"], "DRAFT_ONLY")
        self.assertFalse(check["template_locked"])

    def test_runbook_order_matches_closure_state_machine(self) -> None:
        steps = [s["action"] for s in rpr.execution_runbook()]
        self.assertIn("closure.ClosureLedger.create_trial_request", steps[0])
        permit_pos = next(i for i, s in enumerate(steps)
                          if "issue_operation_permit" in s)
        run_pos = next(i for i, s in enumerate(steps) if "record_run" in s)
        audit_pos = next(i for i, s in enumerate(steps)
                         if "request_backflow" in s)
        proto_pos = next(i for i, s in enumerate(steps)
                         if "ValidationProtocol.create" in s)
        promote_pos = next(i for i, s in enumerate(steps)
                           if "SCIENTIFICALLY_VALIDATED" in s)
        self.assertLess(permit_pos, run_pos)   # 授权先于运行
        self.assertLess(run_pos, audit_pos)    # 回执先于回流审核
        self.assertLess(proto_pos, promote_pos)
        self.assertIn("冻结由用户最终决定", steps[-1])

    def test_gate_flips_ready_with_valid_fixture_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            permits = os.path.join(tmp, "permits")
            protocols = os.path.join(tmp, "protocols")
            soil = os.path.join(tmp, "soil_scale_pfc_scans")
            multi = os.path.join(tmp, "multicondition_targets")
            for d in (permits, protocols, soil, multi):
                os.makedirs(d)
            permit = {
                "permit_id": "PERMIT-TEST-1", "operator": "user",
                "decision": "APPROVED", "scope": "REAL_PFC_EXECUTION",
                "parameter_snapshot_hash": "a" * 64,
                "condition_fingerprint": "COND-SOIL-1",
                "issued_at": "2026-12-18T00:00:00",
            }
            with open(os.path.join(permits, "OPERATION_PERMIT_1.json"),
                      "w", encoding="utf-8") as fh:
                json.dump(permit, fh)
            protocol = {
                "protocol_id": "PROTO-SOILSCALE-X-1", "version": 1,
                "condition_definition": {"material": "soil-target"},
                "channel_tolerances": {"deviatoric_kPa": 10.0},
                "failure_mode_criteria": "shear-band",
                "repeatability": {"n_repeats": 3},
                "applicability_scope": "COND-SOIL-1 only",
                "registered_at": "2026-12-17T00:00:00",
                "locked": True,
                "protocol_hash": "b" * 64,
            }
            with open(os.path.join(
                    protocols, "PREREGISTERED_PROTOCOL_1.json"),
                    "w", encoding="utf-8") as fh:
                json.dump(protocol, fh)
            (Path(soil) / "scan_001.csv").write_text("meso,macro\n1,2\n")
            (Path(multi) / "targets.json").write_text("{}")
            saved = (rpr.PERMITS_DIR, rpr.PROTOCOLS_DIR,
                     rpr.SOIL_SCALE_DIR, rpr.MULTI_CONDITION_DIR)
            rpr.PERMITS_DIR, rpr.PROTOCOLS_DIR = permits, protocols
            rpr.SOIL_SCALE_DIR, rpr.MULTI_CONDITION_DIR = soil, multi
            try:
                report = rpr.run(out_path=os.path.join(tmp, "r.json"))
            finally:
                (rpr.PERMITS_DIR, rpr.PROTOCOLS_DIR,
                 rpr.SOIL_SCALE_DIR, rpr.MULTI_CONDITION_DIR) = saved
            self.assertEqual(report["readiness_status"],
                             "READY_FOR_AUTHORIZED_RUN")
            self.assertTrue(all(report["gates"].values()))
            # ready does NOT mean executed: real E2E stays NOT_RUN
            self.assertEqual(report["real_pfc_e2e"]["status"], "NOT_RUN")
            self.assertEqual(
                report["evidence_status"]["current_stage"],
                "SURROGATE_PREDICTED")

    def test_invalid_permit_and_unlocked_protocol_do_not_pass_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            permits = os.path.join(tmp, "permits")
            protocols = os.path.join(tmp, "protocols")
            os.makedirs(permits)
            os.makedirs(protocols)
            with open(os.path.join(permits, "OPERATION_PERMIT_bad.json"),
                      "w", encoding="utf-8") as fh:
                json.dump({"permit_id": "P", "operator": "x",
                           "decision": "MAYBE", "scope": "WRONG"}, fh)
            with open(os.path.join(
                    protocols, "PREREGISTERED_PROTOCOL_bad.json"),
                    "w", encoding="utf-8") as fh:
                json.dump({"protocol_id": "P", "locked": False}, fh)
            saved = rpr.PERMITS_DIR, rpr.PROTOCOLS_DIR
            rpr.PERMITS_DIR, rpr.PROTOCOLS_DIR = permits, protocols
            try:
                auth = rpr.check_authorization()
                proto = rpr.check_preregistered_protocol()
            finally:
                rpr.PERMITS_DIR, rpr.PROTOCOLS_DIR = saved
            self.assertEqual(auth["status"], "MISSING")  # 无有效许可
            self.assertTrue(auth["invalid_artifacts"])
            self.assertEqual(proto["status"], "DRAFT_ONLY")
            self.assertTrue(proto["invalid_artifacts"])

    def test_pr6_ready_is_not_rock_ucs_bts_acceptance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = rpr.run(out_path=os.path.join(tmp, "pr6.json"))
        self.assertEqual(report["real_pfc_e2e"]["status"], "NOT_RUN")
        self.assertEqual(report["evidence_status"]["scientifically_validated"],
                         "NOT_VERIFIED")
        self.assertFalse(report["honesty"]["is_independent_validation"])
        self.assertFalse(report["honesty"]["is_calibration_result"])
        # the rock UCS/BTS protocol draft stays an unlocked incomplete draft
        draft = ubt.build_draft()
        self.assertFalse(draft["locked"])
        self.assertFalse(draft["readiness"]["ready_to_lock"])
        self.assertNotEqual(report["readiness_status"],
                            "SCIENTIFICALLY_VALIDATED")


if __name__ == "__main__":
    unittest.main()
