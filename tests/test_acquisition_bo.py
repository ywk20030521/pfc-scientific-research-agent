from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pfc-calibration-validation"
sys.path.insert(0, str(SKILL / "scripts"))

from pfc_calibration import acquisition as acq  # noqa: E402
from pfc_calibration import bo  # noqa: E402
from pfc_calibration.s4_contracts import CalibrationProject, ModelCondition  # noqa: E402
from pfc_calibration.surrogate import TrainingSample, fit_surrogate  # noqa: E402
from pfc_calibration.modules import ParameterCalibrationEngine  # noqa: E402

import run_bo_benchmark  # noqa: E402


def _samples(n: int = 36) -> list[TrainingSample]:
    out = []
    for i in range(n):
        x1 = float(i) / (n - 1)
        x2 = float((i * 7) % n) / (n - 1)
        out.append(TrainingSample(
            "s%d" % i, {"x1": x1, "x2": x2},
            {"y": 2.0 * x1 + 1.0 * x2},
            data_boundary="SYNTHETIC"))
    return out


class AcquisitionTests(unittest.TestCase):
    def test_ei_math_checks(self) -> None:
        closed = acq.expected_improvement(0.5, 0.2, 0.6)
        mc = acq.expected_improvement_monte_carlo(
            0.5, 0.2, 0.6, draws=20000, seed=123)
        self.assertLess(abs(closed - mc) / mc, 0.01)
        self.assertGreaterEqual(acq.expected_improvement(0.5, 0.2, 0.6), 0.0)
        values = [acq.expected_improvement(0.4, s, 0.6)
                  for s in (0.01, 0.1, 0.2, 0.5)]
        self.assertTrue(all(values[i] <= values[i + 1] for i in range(len(values) - 1)))
        self.assertAlmostEqual(acq.expected_improvement(0.4, 0.0, 0.6), 0.2)
        self.assertEqual(acq.probability_of_improvement(0.4, 0.0, 0.6), 1.0)
        self.assertEqual(acq.probability_of_improvement(0.8, 0.0, 0.6), 0.0)
        self.assertAlmostEqual(acq.upper_confidence_bound(0.4, 0.1, 2.0), 0.2)

    def test_batch_select_excludes_out_of_domain_and_close_points(self) -> None:
        scored = [
            {"features": {"x": 0.1}, "acquisition": 1.0,
             "objective_mean": 0.5, "domain_status": "IN_DOMAIN",
             "ranking_allowed": True},
            {"features": {"x": 0.12}, "acquisition": 0.9,
             "objective_mean": 0.6, "domain_status": "IN_DOMAIN",
             "ranking_allowed": True},
            {"features": {"x": 2.0}, "acquisition": 99.0,
             "objective_mean": 0.0, "domain_status": "HIGH_EXTRAPOLATION",
             "ranking_allowed": False},
            {"features": {"x": 0.9}, "acquisition": 0.8,
             "objective_mean": 0.7, "domain_status": "IN_DOMAIN",
             "ranking_allowed": True},
        ]
        batch = acq.batch_select(
            scored, batch_size=2, min_normalized_distance=0.2,
            feature_ranges={"x": [0.0, 1.0]})
        self.assertEqual(len(batch["selected"]), 2)
        self.assertEqual(len(batch["excluded"]), 1)
        self.assertEqual(batch["excluded"][0]["domain_status"], "HIGH_EXTRAPOLATION")
        self.assertTrue(any(s["reason"] == "too_close_to_selected"
                            for s in batch["skipped"]))

    def test_weighted_objective_error(self) -> None:
        err = acq.weighted_target_error(
            {"a": 1.0, "b": 2.0}, {"a": 0.0, "b": 2.0}, ["a", "b"])
        self.assertAlmostEqual(err, (1.0 + 0.0) ** 0.5 / 2.0 ** 0.5)

    def test_bo_math_checks_pass(self) -> None:
        checks = run_bo_benchmark._math_checks()
        self.assertTrue(checks["ei_closed_vs_mc_ok"])
        self.assertTrue(checks["ei_non_negative_and_bounded"])
        self.assertTrue(checks["ei_monotone_in_sigma"])
        self.assertTrue(checks["sigma_zero_boundary"]["ok"])
        self.assertTrue(checks["out_of_domain_excluded"])
        self.assertTrue(checks["uncertainty_source_guard_ok"])
        self.assertTrue(checks["interval_bound_ok"])

    def test_bootstrap_eta_and_speedup_are_reciprocal_in_direction(self) -> None:
        ratios = [0.5, 1.0, 0.25, 2.0]
        eta = run_bo_benchmark._bootstrap_ratio(ratios, "eta", n_boot=50)
        speed = run_bo_benchmark._bootstrap_ratio(
            [1.0 / r for r in ratios], "speedup", n_boot=50)
        self.assertLess(eta["value"], 1.0)
        self.assertGreater(speed["value"], 1.0)
        self.assertIn("ci90", eta)
        self.assertIn("ci90", speed)

    def test_interval_uncertainty_cannot_use_probabilistic_acquisition(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        candidates = [{"x1": 0.5, "x2": 0.5}, {"x1": 0.2, "x2": 0.3}]
        targets = {"y": 1.0}
        with self.assertRaises(ValueError):
            bo.score_candidates(model, candidates, targets, channels=["y"],
                                acquisition="ei",
                                uncertainty_source="CONFORMAL_INTERVAL")
        with self.assertRaises(ValueError):
            bo.run_bo(model, candidates, targets,
                      oracle=lambda f: {"y": 1.0}, budget=2, channels=["y"],
                      acquisition="ucb", uncertainty_source="INTERVAL_BOUND")
        scored = bo.score_candidates(
            model, candidates, targets, channels=["y"],
            acquisition="interval_conservative",
            uncertainty_source="INTERVAL_BOUND")
        self.assertEqual(scored["uncertainty_source"], "INTERVAL_BOUND")
        self.assertTrue(all("acquisition_detail" in item
                            for item in scored["scored"]))
        upper = acq.weighted_interval_error(
            {"y": 1.0}, {"y": 0.0}, {"y": 0.2}, ["y"], bound="upper")
        lower = acq.weighted_interval_error(
            {"y": 1.0}, {"y": 0.0}, {"y": 0.2}, ["y"], bound="lower")
        self.assertAlmostEqual(upper, 1.2)
        self.assertAlmostEqual(lower, 0.8)


class BOLoopTests(unittest.TestCase):
    def test_run_bo_offline_labels_and_stop(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        pool = [{"x1": float(i) / 10.0, "x2": float(j) / 10.0}
                for i in range(1, 10) for j in range(1, 10)]
        targets = {"y": 1.5}
        oracle = lambda f: {"y": 2.0 * f["x1"] + f["x2"]}
        for name in ("ei", "ucb", "pi"):
            result = bo.run_bo(
                model, pool, targets, oracle=oracle, budget=4,
                channels=["y"], acquisition=name, tolerance=0.2,
                seed=7, oracle_label="OFFLINE_PSEUDO_ORACLE")
            self.assertLessEqual(result["calls_used"], 4)
            self.assertGreaterEqual(len(result["history"]), 1)
            self.assertEqual(result["real_pfc_calls"], None)
            self.assertEqual(result["real_pfc_efficiency_status"], "NOT_RUN")
            for trial in result["history"]:
                self.assertEqual(trial["data_status"], "OFFLINE_PSEUDO_ORACLE")
                self.assertFalse(trial["is_pfc_verified"])
                self.assertFalse(trial["is_calibration_result"])
                self.assertEqual(trial["verification_status"], "NOT_RUN")
            self.assertTrue(result["honesty"]["never_auto_executes_pfc"])

    def test_interval_acquisition_run_bo_and_speedup_structure(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        pool = [{"x1": float(i) / 10.0, "x2": float(j) / 10.0}
                for i in range(1, 10) for j in range(1, 10)]
        target = {"y": 1.5}
        oracle = lambda f: {"y": 2.0 * f["x1"] + f["x2"]}
        result = bo.run_bo(
            model, pool, target, oracle=oracle, budget=3,
            channels=["y"], acquisition="interval_conservative",
            tolerance=0.2, seed=7, oracle_label="OFFLINE_PSEUDO_ORACLE",
            uncertainty_source="INTERVAL_BOUND")
        self.assertEqual(result["uncertainty_source"], "INTERVAL_BOUND")
        self.assertEqual(result["real_pfc_efficiency_status"], "NOT_RUN")
        self.assertFalse(result["honesty"]["is_calibration_result"])
        self.assertLessEqual(result["calls_used"], 3)

    def test_unidentifiable_stop_rule_and_next_trial(self) -> None:
        samples = _samples()
        project = CalibrationProject(
            project_id="p", title="t",
            condition=ModelCondition(contact_model="LINEAR", pfc_version="9.0"))
        engine = ParameterCalibrationEngine(project)
        model = engine.calibration.train_surrogate(
            samples, ["x1", "x2"], ["y"], dataset_id="DEMO", register=True)
        wrong = {"x1": 0.5, "x2": 0.5}
        result = bo.run_bo(model, [wrong], {"y": 1.0},
                           oracle=lambda f: {"y": 0.0}, budget=2,
                           channels=["y"], unidentifiable=True)
        self.assertEqual(result["stop_reason"],
                         "unidentifiable_requires_new_observation")
        self.assertEqual(result["calls_used"], 0)

        candidates = [{"x1": 0.3, "x2": 0.4}, {"x1": 0.7, "x2": 0.2}]
        req = engine.calibration.recommend_next_trial(
            {"y": 1.5}, candidates, channels=["y"], acquisition="ei",
            batch_size=1)
        self.assertEqual(req["request_type"], "trial_request")
        self.assertEqual(len(req["selected_candidates"]), 1)
        self.assertTrue(req["requires_user_authorization"])
        self.assertFalse(req["is_calibration_result"])
        self.assertEqual(req["verification_status"], "NOT_RUN")
        self.assertTrue(any(h["event"] == "recommend_next_trial"
                            for h in project.history))

        forced = engine.calibration.recommend_next_trial(
            {"y": 1.5}, candidates, channels=["y"],
            compensation_detected=True)
        self.assertEqual(forced["request_type"], "new_observation_request")
        self.assertEqual(forced["action"], "new_observation")
        self.assertTrue(forced["forced_by_compensation"])
        self.assertTrue(forced["pause_parameter_search"])
        self.assertEqual(forced["selected_candidates"], [])

    def test_next_experiment_accepts_acquisition_value(self) -> None:
        project = CalibrationProject(
            project_id="p", title="t",
            condition=ModelCondition(contact_model="LINEAR", pfc_version="9.0"))
        engine = ParameterCalibrationEngine(project)
        out = engine.calibration.decide_next([
            {"action": "single_perturbation", "information_gain": 1.0,
             "cost": 1.0, "parameter_uncertainty": 0.0,
             "scientific_value": 0.0, "acquisition_value": 2.5,
             "acquisition_name": "ei"},
            {"action": "new_observation", "information_gain": 0.5,
             "cost": 1.0, "parameter_uncertainty": 0.0,
             "scientific_value": 0.0},
        ])
        self.assertEqual(out["chosen"]["action"], "single_perturbation")
        self.assertIn("acquisition_value", out["chosen"])


if __name__ == "__main__":
    unittest.main()
