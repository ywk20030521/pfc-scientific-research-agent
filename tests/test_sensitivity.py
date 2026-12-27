from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pfc-calibration-validation"
sys.path.insert(0, str(SKILL / "scripts"))

from pfc_calibration import sensitivity  # noqa: E402
from pfc_calibration.s4_contracts import CalibrationProject, ModelCondition  # noqa: E402
from pfc_calibration.surrogate import TrainingSample, fit_surrogate  # noqa: E402
from pfc_calibration.modules import ParameterCalibrationEngine  # noqa: E402


class SensitivityTests(unittest.TestCase):
    def test_morris_analytic_ranking_and_interaction(self) -> None:
        linear = lambda x: {"y": x["x1"] + 2.0 * x["x2"]}
        ranges = {"x1": [0.0, 1.0], "x2": [0.0, 1.0]}
        result = sensitivity.morris_screen(
            linear, ranges, n_trajectories=20, levels=4, seed=42, responses=["y"])
        block = result["responses"]["y"]
        self.assertGreater(block["mu_star"]["x2"], block["mu_star"]["x1"])
        self.assertEqual(block["ranking"][0], "x2")
        self.assertAlmostEqual(block["mu_star"]["x1"], 1.0, places=6)
        self.assertAlmostEqual(block["mu_star"]["x2"], 2.0, places=6)
        self.assertEqual(result["input_mode"], "uniform_box")

        interaction = lambda x: {"y": x["x1"] * x["x2"]}
        inter = sensitivity.morris_screen(
            interaction, ranges, n_trajectories=20, levels=4, seed=7, responses=["y"])
        self.assertGreater(inter["responses"]["y"]["sigma"]["x1"], 0.0)
        self.assertGreater(inter["responses"]["y"]["sigma"]["x2"], 0.0)

    def test_sobol_invariants_linear_and_interaction(self) -> None:
        linear = lambda x: {"y": x["x1"] + 2.0 * x["x2"]}
        ranges = {"x1": [0.0, 1.0], "x2": [0.0, 1.0]}
        result = sensitivity.sobol_indices(
            linear, ranges, n_base_samples=512, seed=42, responses=["y"],
            n_bootstrap=10)
        block = result["responses"]["y"]
        for f in ("x1", "x2"):
            self.assertGreaterEqual(block["first_order"][f], 0.0)
            self.assertLessEqual(block["first_order"][f], block["total_order"][f])
            self.assertLessEqual(block["total_order"][f], 1.0)
        self.assertTrue(result["invariants"]["bounds_0_1"])
        self.assertTrue(result["invariants"]["first_order_le_total_order"])
        self.assertGreater(block["total_order"]["x2"], block["total_order"]["x1"])
        self.assertGreater(block["first_order"]["x1"], 0.0)

        interaction = lambda x: {"y": x["x1"] * x["x2"]}
        inter = sensitivity.sobol_indices(
            interaction, ranges, n_base_samples=512, seed=42, responses=["y"],
            n_bootstrap=0)
        ib = inter["responses"]["y"]
        self.assertGreater(ib["total_order"]["x1"], ib["first_order"]["x1"])
        self.assertGreater(ib["total_order"]["x2"], ib["first_order"]["x2"])
        self.assertIn("second_order", ib)
        self.assertIn("raw_first_order", ib)
        self.assertTrue(inter["invariants"]["evaluated_on_raw"])
        self.assertIn("raw_bounds_violation_count", inter["invariants"])
        matrix = sensitivity.interaction_matrix(inter, "y")
        self.assertGreater(matrix["pairwise_upper_bound"]["x1"]["x2"], 0.0)
        self.assertTrue(matrix["second_order_available"])
        self.assertGreater(matrix["second_order"]["x1"]["x2"], 0.0)
        self.assertIn("非直接", matrix["note"])
        self.assertIn("total_higher_order_share", matrix)

    def test_observed_distribution_and_collinearity_flag(self) -> None:
        rows = [{"x1": i / 10.0, "x2": i / 10.0} for i in range(11)]
        diag = sensitivity.collinearity_diagnostics(rows, ["x1", "x2"])
        self.assertTrue(diag["multicollinearity_detected"])
        self.assertGreaterEqual(diag["max_abs_correlation"], 0.99)
        self.assertLess(diag["effective_rank"], 2.0)
        model = lambda x: {"y": x["x1"] + x["x2"]}
        ranges = {"x1": [0.0, 1.0], "x2": [0.0, 1.0]}
        morris = sensitivity.morris_screen(
            model, ranges, n_trajectories=10, levels=4, seed=42,
            input_mode="observed_distribution", observed_samples=rows,
            responses=["y"])
        self.assertEqual(morris["input_mode"], "observed_distribution")
        self.assertFalse(morris["input_distribution"]["joint_design_correlation_preserved"])
        self.assertTrue(morris["input_distribution"]["not_causal"])
        # R2: standard Sobol is rejected for correlated/observed input
        with self.assertRaises(ValueError):
            sensitivity.sobol_indices(
                model, ranges, n_base_samples=64, seed=42,
                input_mode="observed_distribution", observed_samples=rows,
                responses=["y"], n_bootstrap=0)
        conditional = sensitivity.conditional_sensitivity(
            model, ranges, rows, responses=["y"], n_bins=4)
        self.assertEqual(conditional["input_mode"], "correlated_observed")
        self.assertTrue(conditional["joint_design_correlation_preserved"])
        self.assertIn("x1", conditional["responses"]["y"]["variance_share"])
        shapley = sensitivity.shapley_effects(
            model, ranges, rows, responses=["y"], n_eval=24,
            k_neighbors=3, n_bootstrap=2, seed=42)
        self.assertEqual(shapley["input_mode"], "correlated_observed")
        self.assertTrue(shapley["joint_design_correlation_preserved"])
        self.assertAlmostEqual(
            shapley["responses"]["y"]["sum_shapley_effects"], 1.0, delta=0.2)
        self.assertIn("shapley_effects_ci90",
                      shapley["responses"]["y"])

    def test_raw_estimates_are_not_hidden_by_clipping(self) -> None:
        # Noisy small sample can produce negative raw estimates; the raw fields
        # and violation counts must stay visible, clipping is display-only.
        interaction = lambda x: {"y": x["x1"] * x["x2"]}
        result = sensitivity.sobol_indices(
            interaction, {"x1": [0.0, 1.0], "x2": [0.0, 1.0]},
            n_base_samples=32, seed=3, responses=["y"], n_bootstrap=3)
        block = result["responses"]["y"]
        self.assertIn("raw_first_order", block)
        self.assertIn("raw_total_order", block)
        self.assertTrue(result["invariants"]["evaluated_on_raw"])
        self.assertTrue(result["invariants"]["clipping_does_not_establish_validity"])
        self.assertIn("convergence_status", block)

    def test_identifiability_cross_check_flags_sensitive_but_not_identifiable(self) -> None:
        samples = []
        for i in range(30):
            x = float(i) / 29.0
            samples.append(TrainingSample(
                "s%d" % i, {"x1": x, "x2": x}, {"y": 3.0 * x + 0.1},
                data_boundary="SYNTHETIC"))
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        morris = sensitivity.morris_screen(
            model, model.feature_ranges, n_trajectories=10, levels=4,
            seed=42, responses=["y"])
        cross = sensitivity.identifiability_cross_check(morris, model, samples)
        self.assertGreater(cross["pr0_identifiability"]["weak_direction_count"], 0)
        statuses = {entry["status"] for entry in cross["cross_table"].values()}
        self.assertIn("SENSITIVE_BUT_NOT_IDENTIFIABLE", statuses)
        self.assertTrue(cross["disagreement_is_diagnostic"])

    def test_fixed_seed_is_deterministic(self) -> None:
        model = lambda x: {"y": x["x1"] * x["x2"] + x["x1"]}
        ranges = {"x1": [0.0, 2.0], "x2": [0.0, 2.0]}
        a = sensitivity.morris_screen(
            model, ranges, n_trajectories=8, levels=4, seed=11, responses=["y"])
        b = sensitivity.morris_screen(
            model, ranges, n_trajectories=8, levels=4, seed=11, responses=["y"])
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        c = sensitivity.sobol_indices(
            model, ranges, n_base_samples=64, seed=11, responses=["y"],
            n_bootstrap=0)
        d = sensitivity.sobol_indices(
            model, ranges, n_base_samples=64, seed=11, responses=["y"],
            n_bootstrap=0)
        self.assertEqual(json.dumps(c, sort_keys=True), json.dumps(d, sort_keys=True))

    def test_sensitivity_and_identifiability_module_integration(self) -> None:
        project = CalibrationProject(
            project_id="p", title="t",
            condition=ModelCondition(contact_model="LINEAR", pfc_version="9.0"))
        engine = ParameterCalibrationEngine(project)
        model = lambda x: {"y": x["x1"] + x["x2"]}
        out = engine.sensitivity.global_sensitivity(
            model, {"x1": [0.0, 1.0], "x2": [0.0, 1.0]},
            response_names=["y"], n_trajectories=4,
            n_base_samples=32, n_bootstrap=0)
        self.assertIn("morris", out)
        self.assertIn("sobol", out)
        self.assertIn("interactions", out)
        self.assertTrue(any(h["event"] == "global_sensitivity" for h in project.history))

        samples = [
            TrainingSample("s%d" % i,
                           {"x1": float(i) / 19.0, "x2": float(i % 5) / 4.0},
                           {"y": 2.0 * (float(i) / 19.0) + float(i % 5) / 4.0},
                           data_boundary="SYNTHETIC")
            for i in range(20)
        ]
        fitted = fit_surrogate(samples, ["x1", "x2"], ["y"])
        report = engine.identifiability.identifiability_report(
            fitted, samples, sensitivity_result=out)
        self.assertIn("identifiability", report)
        self.assertIsNotNone(report["sensitivity_cross_check"])


if __name__ == "__main__":
    unittest.main()
