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

from pfc_calibration.model_registry import (  # noqa: E402
    ModelCard, ModelRegistry, ModelRegistryError, RegisteredModel,
    feature_ranges_from_samples, fit_numerical_surrogate, group_split_hash,
    training_data_hash,
)
from pfc_calibration.s4_contracts import CalibrationProject, ModelCondition  # noqa: E402
from pfc_calibration.surrogate import (  # noqa: E402
    SurrogateModel, TrainingSample, fit_surrogate,
)
from pfc_calibration.modules import ParameterCalibrationEngine  # noqa: E402
import train_surrogate_benchmark as bench  # noqa: E402


def _samples(n: int = 24) -> list[TrainingSample]:
    out = []
    for i in range(n):
        x1 = float(i) / (n - 1)
        x2 = float((i * 7) % n) / (n - 1)
        out.append(TrainingSample(
            "s%d" % i, {"x1": x1, "x2": x2},
            {"y": 3.0 * x1 + 2.0 * x2 + 0.3},
            data_boundary="SYNTHETIC"))
    return out


def _card(model_id: str, samples: list[TrainingSample], ranges: dict,
          family: str = "quadratic", metrics: dict | None = None) -> ModelCard:
    return ModelCard(
        model_id=model_id, model_family=family, dataset_id="DEMO",
        data_hash=training_data_hash(samples),
        group_split_hash=group_split_hash({"s%d" % i: "g%d" % (i % 4)
                                           for i in range(len(samples))}),
        condition_fingerprint="cf-test", pfc_version="UNKNOWN", dimension="2D",
        contact_model="LINEAR", data_boundary="SYNTHETIC", fidelity="SYNTHETIC",
        feature_names=["x1", "x2"], response_names=["y"],
        feature_ranges=ranges, hyperparams={},
        metrics=metrics or {"per_response": {"y": {"conformal90_halfwidth_mean": 0.05,
                                                   "r2_mean": 0.99, "rmse_mean": 0.1}}},
        status="TESTED_SYNTHETIC")


class ModelRegistryTests(unittest.TestCase):
    def test_quadratic_card_roundtrip_and_prediction_contract(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "registry.json")
            registry = ModelRegistry(path)
            registry.register_model(
                _card("quad", samples, model.feature_ranges),
                {"family": "quadratic", "model": model.to_dict()})
            self.assertEqual([c.model_id for c in registry.list_models()], ["quad"])
            loaded = ModelRegistry.load(path)
            pred = loaded.load_model("quad").predict({"x1": 0.5, "x2": 0.5})
            self.assertEqual(pred.model_id, "quad")
            self.assertAlmostEqual(pred.responses["y"], 3.0 * 0.5 + 2.0 * 0.5 + 0.3,
                                   places=4)
            payload = pred.to_dict()
            self.assertEqual(payload["verification_status"], "NOT_RUN")
            self.assertEqual(payload["data_status"], "predicted")
            self.assertFalse(payload["is_calibration_result"])
            self.assertFalse(payload["is_independent_validation"])
            self.assertEqual(payload["domain_status"], "IN_DOMAIN")
            ood = loaded.load_model("quad").predict({"x1": 5.0, "x2": 0.5})
            self.assertEqual(ood.domain_status, "HIGH_EXTRAPOLATION")

    def test_numeric_family_fit_register_and_predict(self) -> None:
        samples = _samples()
        ranges = feature_ranges_from_samples(samples, ["x1", "x2"])
        for family, hp in (
            ("quadratic_ridge", {"lambda": 0.01}),
            ("rbf_kernel_ridge", {"length_scale": 1.0, "lambda": 0.001}),
            ("gaussian_process", {"length_scale": 1.0, "noise": 0.001}),
        ):
            payload = fit_numerical_surrogate(
                samples, ["x1", "x2"], ["y"], family, hp)
            self.assertEqual(payload["family"], family)
            registry = ModelRegistry()
            card = _card(family, samples, ranges, family=family,
                         metrics={"per_response": {"y": {"conformal90_halfwidth_mean": 0.2}}})
            registry.register_model(card, payload)
            pred = registry.load_model(family).predict({"x1": 0.5, "x2": 0.5})
            self.assertAlmostEqual(pred.responses["y"], 2.8, delta=0.5)
            self.assertEqual(pred.uncertainty["y"], 0.2)
            self.assertEqual(pred.uncertainty_basis["y"], "CONFORMAL90")
            self.assertEqual(pred.verification_status, "NOT_RUN")

    def test_invalidation_triggers_and_refusal_to_load(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        registry = ModelRegistry()
        registry.register_model(
            _card("m", samples, model.feature_ranges),
            {"family": "quadratic", "model": model.to_dict()})
        with self.assertRaises(ValueError):
            registry.invalidate_model("m", "bad", trigger="not_a_trigger")
        card = registry.invalidate_model("m", "data updated", trigger="data_hash_changed")
        self.assertEqual(card.status, "INVALIDATED")
        self.assertEqual(card.invalidation_trigger, "data_hash_changed")
        self.assertEqual(registry.list_models(), [])
        self.assertEqual(len(registry.list_models(include_invalidated=True)), 1)
        with self.assertRaises(ModelRegistryError):
            registry.load_model("m")

    def test_check_invalidations_for_provenance_changes(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        registry = ModelRegistry()
        registry.register_model(
            _card("m", samples, model.feature_ranges),
            {"family": "quadratic", "model": model.to_dict()})
        changed = registry.check_invalidations(condition_fingerprint="cf-other")
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].invalidation_trigger, "condition_fingerprint_changed")

    def test_old_surrogate_json_is_loadable_and_registrable(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        data = model.to_dict()
        # simulate a legacy v1.0 JSON without the v1.1 optional fields
        for key in ("feature_center", "feature_scale", "xtx_inv",
                    "response_scale", "uncertainty_basis"):
            data.pop(key, None)
        data["model_version"] = "1.0.0"
        legacy = SurrogateModel.from_dict(data)
        self.assertEqual(legacy.model_version, "1.0.0")
        registry = ModelRegistry()
        registry.register_model(
            _card("legacy", samples, legacy.feature_ranges),
            {"family": "quadratic", "model": legacy.to_dict()})
        pred = registry.load_model("legacy").predict({"x1": 0.4, "x2": 0.6})
        self.assertEqual(pred.model_id, "legacy")
        self.assertEqual(pred.verification_status, "NOT_RUN")

    def test_card_validation_and_duplicate_registration(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        registry = ModelRegistry()
        payload = {"family": "quadratic", "model": model.to_dict()}
        card = _card("dup", samples, model.feature_ranges)
        registry.register_model(card, payload)
        with self.assertRaises(ModelRegistryError):
            registry.register_model(card, payload)
        with self.assertRaises(ModelRegistryError):
            registry.register_model(card, {"model": model.to_dict()})
        valid = _card("ok", samples, model.feature_ranges).to_dict()
        valid["feature_ranges"] = {"x1": [0.0, 1.0]}  # missing x2 range
        with self.assertRaises(ValueError):
            ModelCard.from_dict(valid)

    def test_calibration_module_registry_integration(self) -> None:
        samples = _samples()
        project = CalibrationProject(
            project_id="p", title="t",
            condition=ModelCondition(contact_model="LINEAR", pfc_version="9.0"))
        engine = ParameterCalibrationEngine(project)
        model = engine.calibration.train_surrogate(
            samples, ["x1", "x2"], ["y"], dataset_id="DEMO",
            group_split_hash="g", register=True)
        self.assertIsNotNone(engine.calibration.registry)
        loaded = engine.calibration.load_registered_model(model.model_id)
        self.assertEqual(loaded.model_id, model.model_id)
        self.assertEqual(loaded.predict({"x1": 0.5, "x2": 0.5}).verification_status,
                         "NOT_RUN")
        comparison = engine.calibration.compare_surrogates(["y"])
        self.assertEqual(len(comparison["models"]), 1)
        self.assertIn("best_by_r2", comparison["by_response"]["y"])

    def test_r2_card_fields_roundtrip_and_legacy_defaults(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        card = _card("r2", samples, model.feature_ranges)
        card.generalization_status = "GROUP_GENERALIZATION"
        card.calibration = {"method": "separate group calibration conformal 90%",
                            "target": 0.9, "n_calibration_per_seed": [12]}
        card.effective_rank = 1.05
        card.complexity = {"tier": "LOW", "effective_dof": 6}
        data = card.to_dict()
        self.assertEqual(data["card_schema_version"], "2.0.0")
        self.assertEqual(data["generalization_status"], "GROUP_GENERALIZATION")
        self.assertIn("calibration", data)
        self.assertEqual(data["effective_rank"], 1.05)
        loaded = ModelCard.from_dict(data)
        self.assertEqual(loaded.generalization_status, "GROUP_GENERALIZATION")
        self.assertEqual(loaded.calibration["target"], 0.9)
        self.assertEqual(loaded.complexity["tier"], "LOW")
        # legacy dict without R2 fields degrades to safe defaults
        legacy = card.to_dict()
        for key in ("card_schema_version", "generalization_status", "calibration",
                    "effective_rank", "complexity"):
            legacy.pop(key, None)
        old = ModelCard.from_dict(legacy)
        self.assertEqual(old.generalization_status, "IN_DOMAIN")
        self.assertEqual(old.calibration, {})
        self.assertIsNone(old.effective_rank)

    def test_nested_data_roles_are_disjoint_and_coverage_ci_is_bounded(self) -> None:
        group_list = [[i] for i in range(40)]
        dev, calib, test = bench._nested_split(group_list, 42)
        self.assertFalse(set(dev) & set(calib))
        self.assertFalse(set(dev) & set(test))
        self.assertFalse(set(calib) & set(test))
        self.assertTrue(dev and calib and test)
        low, high = bench._wilson_interval(27, 30)
        self.assertLess(low, 0.9)
        self.assertGreater(high, 0.9)
        self.assertTrue(0.0 <= low <= high <= 1.0)

    def test_compare_models_prefers_reported_metrics(self) -> None:
        samples = _samples()
        ranges = feature_ranges_from_samples(samples, ["x1", "x2"])
        registry = ModelRegistry()
        m1 = fit_surrogate(samples, ["x1", "x2"], ["y"])
        registry.register_model(
            _card("a", samples, ranges, metrics={
                "per_response": {"y": {"r2_mean": 0.90, "rmse_mean": 0.2}}}),
            {"family": "quadratic", "model": m1.to_dict()})
        registry.register_model(
            _card("b", samples, ranges, metrics={
                "per_response": {"y": {"r2_mean": 0.95, "rmse_mean": 0.1}}}),
            {"family": "quadratic", "model": m1.to_dict()})
        result = registry.compare_models(["y"])
        self.assertEqual(result["by_response"]["y"]["best_by_r2"]["model_id"], "b")
        self.assertEqual(result["by_response"]["y"]["best_by_rmse"]["model_id"], "b")


class ModelIdDeterminismTests(unittest.TestCase):
    """R2 §9.4 fixed-seed reproducibility: refitting the same data yields the
    same content-derived model_id (regression for the 2026-12-17 release)."""

    def test_refit_same_data_same_id(self) -> None:
        samples = _samples()
        m1 = fit_surrogate(samples, ["x1", "x2"], ["y"])
        m2 = fit_surrogate(samples, ["x1", "x2"], ["y"])
        self.assertEqual(m1.model_id, m2.model_id)
        self.assertEqual(m1.training_data_hash, m2.training_data_hash)

    def test_different_ridge_changes_id(self) -> None:
        samples = _samples()
        a = fit_surrogate(samples, ["x1", "x2"], ["y"], ridge=1e-6)
        b = fit_surrogate(samples, ["x1", "x2"], ["y"], ridge=1.0)
        self.assertNotEqual(a.model_id, b.model_id)


if __name__ == "__main__":
    unittest.main()
