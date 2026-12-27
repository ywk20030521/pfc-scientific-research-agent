from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-scientific-visualization" / "scripts"))

from analysis.requested_scope import compute_requested_scope, normalize_scope  # noqa: E402


def _analysis(crack: bool = False) -> dict:
    strain = [0.0, 0.001, 0.002, 0.003, 0.004, 0.005, 0.006, 0.007, 0.008]
    stress = [0.0, 1.0e6, 2.0e6, 3.0e6, 4.0e6, 5.0e6, 6.0e6, 7.0e6, 1.0e5]
    return {
        "cases": [
            {
                "case_id": 0,
                "crack_available": crack,
                "series": {
                    "axial_strain": strain,
                    "axial_stress_pa": stress,
                    "crack_count_cumulative": [0.0] * 9,
                    "crack_tension_cumulative": [0.0] * 9,
                    "crack_shear_cumulative": [0.0] * 9,
                },
            }
        ]
    }


class RequestedScopeTests(unittest.TestCase):
    def test_peak_strain_and_stiffness_are_computed_with_formula(self) -> None:
        result = compute_requested_scope(
            _analysis(),
            {
                "metrics": [
                    "peak_axial_stress",
                    "peak_axial_strain",
                    "initial_axial_stiffness",
                ],
                "plot_authorization": "stress-strain",
            },
        )
        items = {item["id"]: item for item in result["cases"][0]["items"]}
        self.assertEqual(items["peak_axial_stress_pa"]["status"], "COMPUTED")
        self.assertAlmostEqual(items["peak_axial_stress_pa"]["value"], 7.0e6)
        self.assertAlmostEqual(items["peak_axial_strain"]["value"], 0.007)
        stiffness = items["initial_axial_stiffness_pa"]
        self.assertEqual(stiffness["status"], "COMPUTED")
        self.assertAlmostEqual(stiffness["value"], 1.0e9, delta=1.0e-3)
        self.assertEqual(stiffness["method"], "LEAST_SQUARES_10_50_PERCENT_PEAK")
        self.assertEqual(result["plot_authorization"], "stress-strain")

    def test_missing_bond_channel_is_not_reported_as_zero(self) -> None:
        result = compute_requested_scope(_analysis(crack=False), ["bond_break_statistics"])
        item = result["cases"][0]["items"][0]
        self.assertEqual(item["status"], "NOT_CAPTURED")
        self.assertIsNone(item["value"])
        self.assertIn("NOT_CAPTURED", item["reason"])

    def test_captured_bond_channel_reports_counts(self) -> None:
        analysis = _analysis(crack=True)
        series = analysis["cases"][0]["series"]
        series["crack_count_cumulative"][-1] = 12.0
        series["crack_tension_cumulative"][-1] = 7.0
        series["crack_shear_cumulative"][-1] = 5.0
        result = compute_requested_scope(analysis, ["bond_break_statistics"])
        item = result["cases"][0]["items"][0]
        self.assertEqual(item["status"], "COMPUTED")
        self.assertEqual(item["value"]["total"], 12)
        self.assertEqual(item["value"]["tension"], 7)
        self.assertEqual(item["value"]["shear"], 5)

    def test_unknown_metric_is_declared_unsupported(self) -> None:
        result = compute_requested_scope(_analysis(), ["acoustic_emission_rate"])
        self.assertEqual(result["unsupported_metrics"], ["acoustic_emission_rate"])
        self.assertEqual(result["cases"][0]["items"], [])

    def test_captured_zero_observation_is_zero_not_missing(self) -> None:
        analysis = _analysis(crack=True)
        result = compute_requested_scope(analysis, ["bond_break_statistics"])
        item = result["cases"][0]["items"][0]
        self.assertEqual(item["status"], "COMPUTED")
        self.assertEqual(item["value"]["total"], 0)
        self.assertIsNone(result["cases"][0]["items"][0].get("reason"))

    def test_normalize_accepts_plain_list_and_single_string(self) -> None:
        self.assertEqual(
            normalize_scope(["peak_stress"])["metrics"], ["peak_axial_stress_pa"]
        )
        self.assertEqual(
            normalize_scope("bond_break")["metrics"], ["bond_break_statistics"]
        )


if __name__ == "__main__":
    unittest.main()
