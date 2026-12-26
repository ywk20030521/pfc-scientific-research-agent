from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pfc-calibration-validation"
sys.path.insert(0, str(SKILL / "scripts"))

from pfc_calibration import inverse as inv  # noqa: E402
from pfc_calibration.model_registry import (  # noqa: E402
    ModelCard, ModelRegistry, RegisteredModel, feature_ranges_from_samples,
    fit_numerical_surrogate, training_data_hash,
)
from pfc_calibration.s4_contracts import CalibrationProject, ModelCondition  # noqa: E402
from pfc_calibration.surrogate import TrainingSample, fit_surrogate  # noqa: E402
from pfc_calibration.modules import ParameterCalibrationEngine  # noqa: E402


def _samples(n: int = 36) -> list[TrainingSample]:
    out = []
    for i in range(n):
        x1 = float(i) / (n - 1)
        x2 = float((i * 11) % n) / (n - 1)
        out.append(TrainingSample(
            "s%d" % i, {"x1": x1, "x2": x2},
            {"y1": 1.5 * x1 + 0.8 * x2,
             "y2": 0.5 * x1 * x1 + 0.3 * x2},
            data_boundary="SYNTHETIC"))
    return out


def _registered_rbf(samples: list[TrainingSample]) -> RegisteredModel:
    payload = fit_numerical_surrogate(
        samples, ["x1", "x2"], ["y1", "y2"], "rbf_kernel_ridge",
        {"length_scale": 1.0, "lambda": 1e-3})
    card = ModelCard(
        model_id="rbf-test", model_family="rbf_kernel_ridge",
        dataset_id="DEMO", data_hash=training_data_hash(samples),
        group_split_hash="g", pfc_version="UNKNOWN", dimension="2D",
        contact_model="LINEAR", feature_names=["x1", "x2"],
        response_names=["y1", "y2"],
        feature_ranges=feature_ranges_from_samples(samples, ["x1", "x2"]),
        hyperparams=payload["hyperparams"], metrics={"per_response": {}},
        status="TESTED_SYNTHETIC")
    return RegisteredModel(card, payload)


class ModelAgnosticInversionTests(unittest.TestCase):
    def test_adapter_gradient_matches_numeric_gradient(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y1", "y2"])
        adapter = inv.as_forward_adapter(model)
        point = {"x1": 0.4, "x2": 0.6}
        analytic = adapter.gradient(point)
        numeric = inv.numerical_gradient(model, point)
        for r in ("y1", "y2"):
            for a, b in zip(analytic[r], numeric[r]):
                self.assertAlmostEqual(a, b, places=4)

    def test_registered_numeric_model_is_invertible_model_agnostically(self) -> None:
        samples = _samples()
        model = _registered_rbf(samples)
        target = model.predict({"x1": 0.5, "x2": 0.4}).responses
        spec = inv.InversionSpec(targets=target, channels=["y1", "y2"])
        result = inv.invert(model, spec, n_starts=3, max_iter=30,
                            accept_error=0.25, seed=7)
        self.assertEqual(result.model_id, "rbf-test")
        self.assertEqual(result.status, "CANDIDATE_SET")
        self.assertGreaterEqual(len(result.accepted), 1)
        for sol in result.accepted:
            payload = sol.to_dict()
            self.assertEqual(payload["data_status"], "inverted_candidate")
            self.assertFalse(payload["is_calibration_result"])
            self.assertFalse(payload["is_independent_validation"])
            self.assertEqual(payload["verification_status"], "NOT_RUN")
        self.assertIn("model-agnostic", result.method)

    def test_out_of_domain_and_validation_role_guards(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y1", "y2"])
        spec = inv.InversionSpec(targets={"y1": 9.0, "y2": 0.1},
                                 channels=["y1"], response_weights={"y1": 1.0})
        result = inv.invert(model, spec, n_starts=2, max_iter=5,
                            accept_error=100.0,
                            response_domain={"y1": [0.0, 0.5]})
        self.assertEqual(result.status, "OUT_OF_DOMAIN")
        self.assertEqual(result.accepted, [])
        self.assertIn("out_of_domain_channels",
                      result.rejection_reasons)

        with self.assertRaises(ValueError):
            inv.InversionSpec(targets={"y1": 0.2}, channels=["y1"],
                              target_roles={"y1": "validation"})
        # auxiliary role is permitted
        ok = inv.InversionSpec(targets={"y1": 0.2}, channels=["y1"],
                               target_roles={"y1": "auxiliary"})
        self.assertEqual(ok.channels, ["y1"])

    def test_clusters_identifiability_and_multi_model(self) -> None:
        samples = _samples()
        quad = fit_surrogate(samples, ["x1", "x2"], ["y1", "y2"])
        rbf = _registered_rbf(samples)
        target = {"y1": 3.0 * 0.4 + 0.8 * 0.6, "y2": 0.5 * 0.4 * 0.4 + 0.3 * 0.6}
        spec = inv.InversionSpec(targets=target, channels=["y1", "y2"])
        result = inv.invert(quad, spec, n_starts=4, max_iter=30,
                            accept_error=0.2, seed=3)
        spread = inv.solution_spread(result)
        self.assertIn("per_parameter", spread)
        clusters = inv.cluster_solutions(result)
        self.assertIn("clusters", clusters)
        ident = inv.identifiability_from_solutions(result)
        self.assertIn("equivalent_solutions", ident)
        self.assertIn("structural_underdetermination", ident)
        dof = ident["structural_underdetermination"]
        self.assertEqual(dof["null_space_dimension_lower_bound"], 0)

        multi = inv.invert_multi_model(
            {"quadratic": quad, "rbf": rbf}, spec, n_starts=3,
            max_iter=30, accept_error=0.3, seed=5)
        self.assertEqual(set(multi["models"]), {"quadratic", "rbf"})
        self.assertIn("model_disagreement", multi)
        self.assertIn("flag", multi["model_disagreement"])
        self.assertFalse(multi["honesty"]["is_calibration_result"])
        local = inv.local_identifiability_report(quad, samples[:10])
        self.assertIn("per_parameter", local)
        self.assertIn("weak_direction_count", local)

    def test_parameter_normalisation_and_j2_uncertainty_fields(self) -> None:
        class ScaledLinear:
            feature_names = ["big", "small"]
            response_names = ["y"]
            feature_ranges = {"big": [0.0, 1000.0], "small": [0.0, 1.0]}
            model_id = "scaled-linear"
            model_family = "linear-test"

            def predict(self, features):
                return {"responses": {"y": features["big"] / 1000.0 + features["small"]},
                        "uncertainty": {"y": 0.01 * features["big"] / 1000.0}}

        model = ScaledLinear()
        target = {"y": 0.9}
        spec = inv.InversionSpec(targets=target, channels=["y"],
                                 uncertainty_weight=0.5,
                                 uncertainty_label="INTERVAL_BOUND_CONSERVATIVE")
        result = inv.invert(model, spec, n_starts=4, max_iter=40,
                            accept_error=0.05, seed=5)
        self.assertEqual(result.status, "CANDIDATE_SET")
        self.assertEqual(result.parameter_scaling,
                         "normalized [0,1] per parameter bounds")
        self.assertIn("big", result.resolved_bounds)
        self.assertGreater(len(result.accepted), 0)
        for sol in result.accepted:
            self.assertIsNotNone(sol.objective_j2)
            self.assertIsNotNone(sol.uncertainty_value)
            self.assertGreaterEqual(sol.objective_j2, sol.weighted_error - 1e-9)
            self.assertIn("effective_rank", sol.local_diagnostics)
            self.assertIn("local_effective_dof", sol.local_diagnostics)
        values = [s.objective_j2 for s in result.accepted]
        self.assertEqual(values, sorted(values))
        self.assertEqual(result.to_dict()["uncertainty_label"],
                         "INTERVAL_BOUND_CONSERVATIVE")

    def test_local_effective_rank_and_cluster_stability(self) -> None:
        samples = _samples()
        quad = fit_surrogate(samples, ["x1", "x2"], ["y1", "y2"])
        local = inv.local_identifiability_report(quad, samples[:12])
        self.assertIn("effective_rank", local)
        self.assertIn("local_effective_dof", local)
        self.assertEqual(local["local_effective_dof"],
                         len(local["feature_names"]) - local["effective_rank"])
        self.assertIn("structural_count_lower_bound", local)
        target = {"y1": 1.5 * 0.4 + 0.8 * 0.6,
                  "y2": 0.5 * 0.4 * 0.4 + 0.3 * 0.6}
        spec = inv.InversionSpec(targets=target, channels=["y1", "y2"])
        r1 = inv.invert(quad, spec, n_starts=4, max_iter=20,
                        accept_error=0.2, seed=3)
        r2 = inv.invert(quad, spec, n_starts=4, max_iter=20,
                        accept_error=0.2, seed=10)
        stability = inv.cluster_stability({"a": r1, "b": r2})
        self.assertIn(stability["status"], ("STABLE", "UNSTABLE"))
        self.assertIn("max_center_shift_normalised", stability)
        dof = inv.structural_underdetermination(5, 3)
        self.assertTrue(dof["counting_lower_bound_only"])
        self.assertIn("regularity_conditions", dof)
        self.assertIn("note", dof)

    def test_calibration_module_invert_targets_and_registry(self) -> None:
        samples = _samples()
        project = CalibrationProject(
            project_id="p", title="t",
            condition=ModelCondition(contact_model="LINEAR", pfc_version="9.0"))
        engine = ParameterCalibrationEngine(project)
        model = engine.calibration.train_surrogate(
            samples, ["x1", "x2"], ["y1", "y2"],
            dataset_id="DEMO", register=True)
        target = {"y1": 1.2, "y2": 0.2}
        out = engine.calibration.invert_targets(
            target, model_id=model.model_id, n_starts=3, max_iter=25,
            accept_error=0.3, seed=11)
        self.assertEqual(out["level"], "LEVEL2_INVERSION")
        self.assertIn("identifiability", out)
        self.assertIn("accepted_solutions", out)
        self.assertFalse(out["honesty"]["is_calibration_result"])
        self.assertTrue(any(h["event"] == "invert_targets"
                            for h in project.history))


if __name__ == "__main__":
    unittest.main()
