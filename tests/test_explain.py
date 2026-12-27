from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pfc-calibration-validation"
sys.path.insert(0, str(SKILL / "scripts"))

from pfc_calibration import explain as ex  # noqa: E402
from pfc_calibration.surrogate import TrainingSample, fit_surrogate  # noqa: E402


def _samples(n: int = 60) -> list[TrainingSample]:
    out = []
    for i in range(n):
        x1 = float(i) / (n - 1)
        x2 = float((i * 7) % n) / (n - 1)
        out.append(TrainingSample(
            "s%d" % i, {"x1": x1, "x2": x2},
            {"y": 2.0 * x1 + 0.5 * x2, "z": 0.3 * x2},
            data_boundary="SYNTHETIC"))
    return out


class PdpTests(unittest.TestCase):
    def test_pdp_matches_direct_model_averaging(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y", "z"])
        background = [_as_dict(s) for s in samples]
        result = ex.pdp_1d(model, "x1", [0.0, 0.5, 1.0], background,
                           feature_names=["x1", "x2"])
        self.assertEqual(len(result["curve"]), 3)
        # independent recomputation at x1=0.5
        direct = [model.predict({**b["features"], "x1": 0.5}).responses["y"]
                  for b in background]
        curve_point = next(c for c in result["curve"]
                           if c["grid_value"] == 0.5)
        self.assertAlmostEqual(
            curve_point["mean_response"]["y"],
            sum(direct) / len(direct), places=8)
        self.assertTrue(result["non_causal"])

    def test_pdp_excludes_out_of_domain_grid(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        background = [_as_dict(s) for s in samples]
        result = ex.pdp_1d(model, "x1", [0.5, 5.0], background,
                           feature_names=["x1", "x2"])
        self.assertEqual(len(result["curve"]), 1)  # 5.0 excluded
        self.assertEqual(result["excluded_grid_points"][0]["reason"],
                         "HIGH_EXTRAPOLATION")

    def test_pdp_2d_domain_restricted(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        background = [_as_dict(s) for s in samples]
        result = ex.pdp_2d(model, "x1", "x2", [0.0, 0.5], [0.0, 9.0],
                           background, response="y",
                           feature_names=["x1", "x2"])
        self.assertEqual(len(result["cells"]), 2)  # x2=9.0 dropped
        self.assertTrue(all(c["b"] <= 1.0 for c in result["cells"]))


def _as_dict(sample: TrainingSample) -> dict:
    return {"features": dict(sample.features),
            "responses": dict(sample.responses)}


class PermutationImportanceTests(unittest.TestCase):
    def test_reproducible_and_informative_feature_ranks_first(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        rows = [_as_dict(s) for s in samples]
        r1 = ex.permutation_importance(model, rows, ["x1", "x2"], "y",
                                       n_repeats=4, seed=123)
        r2 = ex.permutation_importance(model, rows, ["x1", "x2"], "y",
                                       n_repeats=4, seed=123)
        self.assertEqual(r1["ranking"], r2["ranking"])
        self.assertEqual(r1["ranking"][0]["feature"], "x1")
        self.assertGreater(r1["ranking"][0]["mean_importance"],
                           r1["ranking"][1]["mean_importance"])
        self.assertTrue(r1["non_causal"])

    def test_baseline_rmse_consistency(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        rows = [_as_dict(s) for s in samples]
        r = ex.permutation_importance(model, rows, ["x1", "x2"], "y",
                                      n_repeats=2, seed=1)
        errs = [(model.predict(row["features"]).responses["y"]
                 - row["responses"]["y"]) ** 2 for row in rows]
        self.assertAlmostEqual(r["baseline_rmse"],
                               math.sqrt(sum(errs) / len(errs)), places=8)


class LocalAttributionTests(unittest.TestCase):
    def test_residual_reported_and_non_causal(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y", "z"])
        point = {"x1": 0.8, "x2": 0.4}
        reference = {"x1": 0.2, "x2": 0.7}
        result = ex.local_attribution(model, point, reference,
                                      ["x1", "x2"])
        self.assertEqual(len(result["contributions"]), 2)
        self.assertIn("residual_due_to_interactions", result)
        self.assertTrue(result["non_causal"])
        # each contribution equals moving that single feature
        moved = dict(reference)
        moved["x1"] = point["x1"]
        direct = (model.predict(moved).responses["y"]
                  - model.predict(reference).responses["y"])
        contrib = next(c for c in result["contributions"]
                       if c["feature"] == "x1")
        self.assertAlmostEqual(contrib["delta_response"]["y"]["raw"],
                               direct, places=8)

    def test_out_of_domain_point_excluded(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        result = ex.local_attribution(model, {"x1": 9.0, "x2": 0.5},
                                      {"x1": 0.2, "x2": 0.5}, ["x1", "x2"])
        self.assertEqual(result["status"], "EXCLUDED_HIGH_EXTRAPOLATION")


class ShapTests(unittest.TestCase):
    def test_explicit_degradation_when_unavailable(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        result = ex.shap_values(model, [_as_dict(s) for s in samples],
                                {"x1": 0.5, "x2": 0.5}, ["x1", "x2"])
        try:
            import shap  # noqa: F401
            installed = True
        except Exception:
            installed = False
        if installed:
            self.assertIn(result["status"], ("SHAP_OK", "SHAP_FAILED"))
        else:
            self.assertEqual(result["status"], "SHAP_UNAVAILABLE")
            self.assertIn("permutation_importance", result["fallback"])
        self.assertTrue(result["non_causal"])


if __name__ == "__main__":
    unittest.main()
