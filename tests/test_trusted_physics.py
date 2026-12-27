"""CC04/CC05 trusted physics tests: UCS/BTS metrics and anomaly diagnostics.

CC04 parts are offline synthetic UCS/BTS metrics; CC05 adds five diagnostic
classes with synthetic controls. No real PFC run is implied.

Reference values and tolerances were fixed beforehand in
output/claude-code/CC04/20261222-222609/rules_preregistered.md (section 3):
relative tolerance 1e-9 for synthetic reference values; status labels, reason
codes and frame indices must match exactly.
"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-scientific-visualization" / "scripts"))

from analysis.rock_mechanics import (  # noqa: E402
    METHOD_VERSION,
    compute_bts_metrics,
    compute_ucs_metrics,
)

REL_TOL = 1e-9

# ---- pre-registered UCS synthetic sample (two equivalent unit systems) ----
UCS_FRAMES = [0, 1, 2, 3, 4, 5, 6]
UCS_DISP_MM = [0.0, 0.02, 0.06, 0.10, 0.12, 0.20, 0.22]
UCS_STRESS_MPA = [0.0, 2.0, 6.0, 10.0, 12.0, 20.0, 12.0]
UCS_D_MM = 50.0
UCS_H0_MM = 100.0
UCS_AREA_M2 = math.pi * 0.05 ** 2 / 4.0
UCS_LOADS_N = [s * 1.0e6 * UCS_AREA_M2 for s in UCS_STRESS_MPA]
UCS_REF = {
    "peak_frame": 5,
    "peak_load_N": 39269.908169872414,
    "peak_nominal_stress_pa": 20.0e6,
    "peak_strain": 0.002,
    "modulus_pa": 10.0e9,
    "fit_points": 3,
    "fit_frames": [1, 2, 3],
}

# ---- pre-registered BTS synthetic sample ----
BTS_FRAMES = [0, 1, 2]
BTS_LOADS_N = [0.0, 4000.0, 10000.0]
BTS_D_MM = 50.0
BTS_T_MM = 20.0
BTS_REFERENCE_PA = 2.0 * 10000.0 / (math.pi * 0.05 * 0.02)
BTS_WRONG_UCS_AREA_PA = 10000.0 / UCS_AREA_M2


def _ucs(loads_kwargs=None, **overrides):
    kwargs = dict(
        frames=UCS_FRAMES,
        loads=UCS_LOADS_N,
        load_unit="N",
        compression_sign="positive_is_compression",
        diameter=UCS_D_MM,
        diameter_unit="mm",
        displacements=UCS_DISP_MM,
        displacement_unit="mm",
        initial_height=UCS_H0_MM,
        height_unit="mm",
    )
    kwargs.update(overrides)
    return compute_ucs_metrics(**kwargs)


def _bts(**overrides):
    kwargs = dict(
        frames=BTS_FRAMES,
        loads=BTS_LOADS_N,
        load_unit="N",
        compression_sign="positive_is_compression",
        diameter=BTS_D_MM,
        diameter_unit="mm",
        thickness=BTS_T_MM,
        thickness_unit="mm",
        contact_geometry="diametral_line",
        failure_evidence="splitting_along_loading_diameter",
    )
    kwargs.update(overrides)
    return compute_bts_metrics(**kwargs)


class UCSTrustedPhysicsTests(unittest.TestCase):
    def assertRel(self, actual, expected, tol=REL_TOL):
        self.assertIsNotNone(actual)
        self.assertLessEqual(abs(actual - expected),
                             tol * max(abs(expected), 1.0), (actual, expected))

    def test_equivalent_unit_systems_agree_with_preregistered_values(self):
        a = _ucs()
        b = _ucs(
            loads=[v / 1000.0 for v in UCS_LOADS_N], load_unit="kN",
            displacements=[v / 1000.0 for v in UCS_DISP_MM],
            displacement_unit="m",
            diameter=UCS_D_MM / 1000.0, diameter_unit="m",
            initial_height=UCS_H0_MM / 1000.0, height_unit="m",
        )
        for result in (a, b):
            values = result["values"]
            self.assertEqual(result["status"]["peak_load"], "COMPUTED")
            self.assertEqual(result["status"]["peak_nominal_stress"], "COMPUTED")
            self.assertEqual(result["status"]["peak_strain"], "COMPUTED")
            self.assertEqual(result["status"]["modulus"], "COMPUTED")
            self.assertEqual(values["peak_frame"], UCS_REF["peak_frame"])
            self.assertRel(values["peak_load_N"], UCS_REF["peak_load_N"])
            self.assertRel(values["initial_area_m2"], UCS_AREA_M2)
            self.assertRel(values["peak_nominal_stress_pa"],
                           UCS_REF["peak_nominal_stress_pa"])
            self.assertRel(values["peak_strain"], UCS_REF["peak_strain"])
            self.assertRel(values["modulus_pa"], UCS_REF["modulus_pa"])
            self.assertRel(values["peak_displacement_m"], 2.0e-4)
            modulus = result["records"]["modulus"]
            self.assertEqual(modulus["fit_points"], UCS_REF["fit_points"])
            self.assertEqual(modulus["fit_frames"], UCS_REF["fit_frames"])
            self.assertEqual(modulus["fit_interval"], [0.10, 0.50])
            self.assertTrue(modulus["no_fallback"])
        for key in ("peak_load_N", "initial_area_m2", "peak_nominal_stress_pa",
                    "peak_strain", "modulus_pa"):
            self.assertRel(a["values"][key], b["values"][key])

    def test_compression_sign_handling(self):
        positive = _ucs(loads=[-v for v in UCS_LOADS_N],
                        compression_sign="negative_is_compression")
        self.assertRel(positive["values"]["peak_load_N"],
                       UCS_REF["peak_load_N"])
        self.assertRel(positive["values"]["peak_nominal_stress_pa"],
                       UCS_REF["peak_nominal_stress_pa"])
        self.assertRel(positive["values"]["modulus_pa"], UCS_REF["modulus_pa"])

        unknown = _ucs(compression_sign=None)
        self.assertEqual(unknown["status"]["peak_load"], "NOT_COMPUTED")
        self.assertEqual(unknown["reasons"]["peak_load"],
                         "SIGN_CONVENTION_UNKNOWN")
        self.assertIsNone(unknown["values"]["peak_load_N"])
        self.assertEqual(unknown["status"]["peak_nominal_stress"],
                         "NOT_COMPUTED")
        self.assertEqual(unknown["reasons"]["peak_nominal_stress"],
                         "SIGN_CONVENTION_UNKNOWN")
        self.assertIsNone(unknown["values"]["modulus_pa"])

        inverted = _ucs(loads=[-v for v in UCS_LOADS_N],
                        compression_sign="positive_is_compression")
        self.assertEqual(inverted["status"]["peak_load"], "NOT_COMPUTED")
        self.assertEqual(inverted["reasons"]["peak_load"],
                         "INVALID_COMPRESSION_SIGN")
        self.assertIsNone(inverted["values"]["peak_nominal_stress_pa"])

        paired = _ucs(paired_loads=list(UCS_LOADS_N))
        self.assertRel(paired["values"]["peak_load_N"], UCS_REF["peak_load_N"])
        self.assertEqual(paired["conventions"]["force_source"],
                         "mean_of_two_platen_channels")

    def test_missing_load_unit_does_not_fabricate_stress(self):
        result = _ucs(load_unit=None)
        values = result["values"]
        self.assertEqual(result["status"]["peak_load"], "NOT_COMPUTED")
        self.assertEqual(result["reasons"]["peak_load"], "LOAD_UNIT_MISSING")
        self.assertIsNone(values["peak_load_N"])
        self.assertRel(values["peak_load_source_value"],
                       UCS_REF["peak_load_N"])
        self.assertEqual(values["peak_frame"], UCS_REF["peak_frame"])
        self.assertEqual(result["status"]["peak_nominal_stress"], "NOT_COMPUTED")
        self.assertEqual(result["reasons"]["peak_nominal_stress"],
                         "LOAD_UNIT_MISSING")
        self.assertIsNone(values["peak_nominal_stress_pa"])
        self.assertEqual(result["reasons"]["modulus"], "LOAD_UNIT_MISSING")
        self.assertIsNone(values["modulus_pa"])
        # strain is independent of the load unit and stays computable
        self.assertEqual(result["status"]["peak_strain"], "COMPUTED")
        self.assertRel(values["peak_strain"], UCS_REF["peak_strain"])

    def test_invalid_dimensions_keep_peak_load(self):
        for bad_d in (0.0, -50.0, None, float("nan")):
            result = _ucs(diameter=bad_d)
            self.assertEqual(result["status"]["peak_load"], "COMPUTED")
            self.assertRel(result["values"]["peak_load_N"],
                           UCS_REF["peak_load_N"])
            self.assertEqual(result["records"]["initial_area"]["status"],
                             "NOT_COMPUTED")
            self.assertEqual(result["records"]["initial_area"]["reason"],
                             "INVALID_DIMENSION")
            self.assertIsNone(result["values"]["initial_area_m2"])
            self.assertIsNone(result["values"]["peak_nominal_stress_pa"])
            self.assertEqual(result["reasons"]["peak_nominal_stress"],
                             "INVALID_DIMENSION")
            self.assertIsNone(result["values"]["modulus_pa"])

    def test_missing_displacement_or_height_keeps_peak_stress(self):
        no_disp = _ucs(displacements=None)
        self.assertEqual(no_disp["status"]["peak_nominal_stress"], "COMPUTED")
        self.assertRel(no_disp["values"]["peak_nominal_stress_pa"],
                       UCS_REF["peak_nominal_stress_pa"])
        self.assertEqual(no_disp["status"]["peak_strain"], "NOT_COMPUTED")
        self.assertEqual(no_disp["reasons"]["peak_strain"],
                         "MISSING_DISPLACEMENT")
        self.assertEqual(no_disp["reasons"]["modulus"], "MISSING_DISPLACEMENT")
        self.assertIsNone(no_disp["values"]["modulus_pa"])

        no_height = _ucs(initial_height=None)
        self.assertEqual(no_height["status"]["peak_nominal_stress"], "COMPUTED")
        self.assertRel(no_height["values"]["peak_nominal_stress_pa"],
                       UCS_REF["peak_nominal_stress_pa"])
        self.assertEqual(no_height["status"]["peak_strain"], "NOT_COMPUTED")
        self.assertEqual(no_height["reasons"]["peak_strain"],
                         "MISSING_INITIAL_HEIGHT")
        self.assertEqual(no_height["reasons"]["modulus"],
                         "MISSING_INITIAL_HEIGHT")
        self.assertIsNone(no_height["values"]["modulus_pa"])
        self.assertRel(no_height["values"]["peak_displacement_m"], 2.0e-4)

        no_disp_unit = _ucs(displacement_unit=None)
        self.assertEqual(no_disp_unit["reasons"]["peak_strain"],
                         "DISPLACEMENT_UNIT_MISSING")
        self.assertEqual(no_disp_unit["status"]["peak_nominal_stress"],
                         "COMPUTED")

    def test_insufficient_fit_points_gives_no_modulus(self):
        keep = [0, 1, 3, 4, 5, 6]  # drop frame 2 (6 MPa)
        result = _ucs(
            frames=[UCS_FRAMES[i] for i in keep],
            loads=[UCS_LOADS_N[i] for i in keep],
            displacements=[UCS_DISP_MM[i] for i in keep],
        )
        self.assertEqual(result["status"]["peak_nominal_stress"], "COMPUTED")
        self.assertRel(result["values"]["peak_nominal_stress_pa"],
                       UCS_REF["peak_nominal_stress_pa"])
        self.assertRel(result["values"]["peak_strain"], UCS_REF["peak_strain"])
        self.assertEqual(result["status"]["modulus"], "NOT_COMPUTED")
        self.assertEqual(result["reasons"]["modulus"],
                         "INSUFFICIENT_FIT_POINTS")
        self.assertEqual(result["records"]["modulus"]["fit_points"], 2)
        self.assertIsNone(result["values"]["modulus_pa"])

        zero = _ucs(loads=[0.0] * len(UCS_FRAMES))
        self.assertEqual(zero["status"]["peak_load"], "COMPUTED")
        self.assertEqual(zero["reasons"]["modulus"], "ZERO_PEAK_STRESS")
        self.assertIsNone(zero["values"]["modulus_pa"])

    def test_method_version_and_nominal_interpretation(self):
        result = _ucs()
        self.assertEqual(result["method_version"], METHOD_VERSION)
        self.assertEqual(
            result["records"]["peak_nominal_stress"]["interpretation"],
            "NOMINAL_PEAK_STRESS_ONLY")
        self.assertIn("synthetic", result["synthetic_scope_note"].lower())


class BTSTrustedPhysicsTests(unittest.TestCase):
    def assertRel(self, actual, expected, tol=REL_TOL):
        self.assertIsNotNone(actual)
        self.assertLessEqual(abs(actual - expected),
                             tol * max(abs(expected), 1.0), (actual, expected))

    def test_nominal_value_and_evidence_gated_strength(self):
        accepted = _bts()
        self.assertEqual(accepted["status"]["peak_load"], "COMPUTED")
        self.assertEqual(accepted["status"]["nominal_brazilian_stress"],
                         "COMPUTED")
        self.assertEqual(accepted["status"]["brazilian_splitting_strength"],
                         "COMPUTED")
        self.assertRel(accepted["values"]["peak_load_N"], 10000.0)
        self.assertEqual(accepted["values"]["peak_frame"], 2)
        self.assertRel(accepted["values"]["nominal_brazilian_stress_pa"],
                       BTS_REFERENCE_PA)
        self.assertRel(accepted["values"]["brazilian_splitting_strength_pa"],
                       BTS_REFERENCE_PA)
        self.assertEqual(accepted["values"]["strength_evidence_status"],
                         "ACCEPTED_WITH_FAILURE_EVIDENCE")
        self.assertFalse(accepted["conventions"]["ucs_area_conversion_used"])
        # must not reuse the UCS cross-section area conversion
        self.assertGreater(abs(BTS_REFERENCE_PA - BTS_WRONG_UCS_AREA_PA), 1.0e6)

        no_evidence = _bts(failure_evidence=None)
        self.assertEqual(no_evidence["status"]["nominal_brazilian_stress"],
                         "COMPUTED")
        self.assertRel(
            no_evidence["values"]["nominal_brazilian_stress_pa"],
            BTS_REFERENCE_PA)
        self.assertEqual(no_evidence["status"]["brazilian_splitting_strength"],
                         "NOT_COMPUTED")
        self.assertEqual(no_evidence["reasons"]["brazilian_splitting_strength"],
                         "INSUFFICIENT_FAILURE_EVIDENCE")
        self.assertIsNone(no_evidence["values"]["brazilian_splitting_strength_pa"])

        crushing = _bts(failure_evidence="crushing")
        self.assertEqual(crushing["reasons"]["brazilian_splitting_strength"],
                         "INSUFFICIENT_FAILURE_EVIDENCE")
        self.assertIsNone(crushing["values"]["brazilian_splitting_strength_pa"])

    def test_equivalent_unit_systems_agree(self):
        a = _bts()
        b = _bts(
            loads=[v / 1000.0 for v in BTS_LOADS_N], load_unit="kN",
            diameter=BTS_D_MM / 1000.0, diameter_unit="m",
            thickness=BTS_T_MM / 1000.0, thickness_unit="m",
        )
        for key in ("peak_load_N", "nominal_brazilian_stress_pa",
                    "brazilian_splitting_strength_pa"):
            self.assertRel(a["values"][key], BTS_REFERENCE_PA
                           if key != "peak_load_N" else 10000.0)
            self.assertRel(a["values"][key], b["values"][key])

    def test_loading_contact_sign_units_and_dimensions(self):
        unsupported = _bts(contact_geometry="distributed_arc")
        self.assertEqual(unsupported["status"]["nominal_brazilian_stress"],
                         "NOT_COMPUTED")
        self.assertEqual(unsupported["reasons"]["nominal_brazilian_stress"],
                         "UNSUPPORTED_LOADING_CONTACT")
        self.assertEqual(
            unsupported["reasons"]["brazilian_splitting_strength"],
            "UNSUPPORTED_LOADING_CONTACT")
        self.assertIsNone(unsupported["values"]["nominal_brazilian_stress_pa"])

        no_unit = _bts(load_unit=None)
        self.assertEqual(no_unit["reasons"]["peak_load"], "LOAD_UNIT_MISSING")
        self.assertEqual(
            no_unit["reasons"]["nominal_brazilian_stress"],
            "LOAD_UNIT_MISSING")
        self.assertIsNone(no_unit["values"]["nominal_brazilian_stress_pa"])
        self.assertRel(no_unit["values"]["peak_load_source_value"], 10000.0)

        negative_sign = _bts(loads=[-v for v in BTS_LOADS_N],
                             compression_sign="negative_is_compression")
        self.assertRel(negative_sign["values"]["nominal_brazilian_stress_pa"],
                       BTS_REFERENCE_PA)

        unknown_sign = _bts(compression_sign="ambiguous")
        self.assertEqual(unknown_sign["reasons"]["peak_load"],
                         "SIGN_CONVENTION_UNKNOWN")
        self.assertIsNone(unknown_sign["values"]["nominal_brazilian_stress_pa"])

        for bad_t in (0.0, -20.0, None):
            bad = _bts(thickness=bad_t)
            self.assertEqual(bad["status"]["peak_load"], "COMPUTED")
            self.assertEqual(bad["reasons"]["nominal_brazilian_stress"],
                             "INVALID_DIMENSION")
            self.assertIsNone(bad["values"]["nominal_brazilian_stress_pa"])
            self.assertIsNone(bad["values"]["brazilian_splitting_strength_pa"])


class CC04R1BoundaryRegressionTests(unittest.TestCase):
    """CC04-R1 regressions for Codex boundary counterexamples (synthetic only)."""

    def _ucs_curve(self, **overrides):
        kwargs = dict(
            frames=list(range(6)),
            loads=[0.0, 10.0, 20.0, 30.0, 40.0, 100.0],
            load_unit="kN",
            compression_sign="positive_is_compression",
            diameter=50.0, diameter_unit="mm",
            displacements=[0.0, 0.01, 0.02, 0.03, 0.04, 0.1],
            displacement_unit="mm",
            initial_height=100.0, height_unit="mm",
        )
        kwargs.update(overrides)
        return compute_ucs_metrics(**kwargs)

    def _bts_kwargs(self, **overrides):
        kwargs = dict(
            frames=[0, 1, 2], loads=[0.0, 100.0, 60.0], load_unit="kN",
            compression_sign="positive_is_compression",
            diameter=50.0, diameter_unit="mm",
            thickness=20.0, thickness_unit="mm",
            paired_loads=[0.0, 80.0, 60.0],
            contact_geometry="diametral_line",
            failure_evidence="splitting_along_loading_diameter",
        )
        kwargs.update(overrides)
        return kwargs

    def test_dual_platen_peak_uses_mean_series_and_is_swap_invariant(self):
        ucs_kw = dict(frames=[0, 1, 2], loads=[0.0, 100.0, 60.0],
                      load_unit="kN",
                      compression_sign="positive_is_compression",
                      diameter=50.0, diameter_unit="mm",
                      paired_loads=[0.0, 80.0, 60.0])
        for swapped in (False, True):
            kw = dict(ucs_kw)
            if swapped:
                kw["loads"], kw["paired_loads"] = (kw["paired_loads"],
                                                   kw["loads"])
            ucs = compute_ucs_metrics(**kw)
            values = ucs["values"]
            self.assertEqual(values["peak_frame"], 1)
            self.assertAlmostEqual(values["peak_load_N"], 90000.0)
            self.assertAlmostEqual(
                values["peak_nominal_stress_pa"],
                90000.0 / (math.pi * 0.05 ** 2 / 4.0))
            self.assertEqual(ucs["series"]["compression_load_N"],
                             [0.0, 90000.0, 60000.0])
            self.assertEqual(max(ucs["series"]["compression_load_N"]), 90000.0)
            # raw channel readings stay separate from the synthesized mean
            self.assertEqual(values["peak_load_synthesized_source_value"], 90.0)
            expected_raw = ({"channel_1": 80.0, "channel_2": 100.0}
                            if swapped else
                            {"channel_1": 100.0, "channel_2": 80.0})
            self.assertEqual(values["peak_load_raw_channel_values"],
                             expected_raw)
            self.assertEqual(
                ucs["records"]["peak_load"]["synthesized_source_value"], 90.0)
            expected_ch1 = ([0.0, 80.0, 60.0] if swapped
                            else [0.0, 100.0, 60.0])
            expected_ch2 = ([0.0, 100.0, 60.0] if swapped
                            else [0.0, 80.0, 60.0])
            self.assertEqual(ucs["series"]["raw_channel_1_source"],
                             expected_ch1)
            self.assertEqual(ucs["series"]["raw_channel_2_source"],
                             expected_ch2)
            self.assertEqual(
                ucs["series"]["synthesized_compression_source"],
                [0.0, 90.0, 60.0])

            bts = compute_bts_metrics(**self._bts_kwargs(
                loads=kw["loads"], paired_loads=kw["paired_loads"]))
            bv = bts["values"]
            self.assertEqual(bv["peak_frame"], 1)
            self.assertAlmostEqual(bv["peak_load_N"], 90000.0)
            expected_bts = 2.0 * 90000.0 / (math.pi * 0.05 * 0.02)
            self.assertAlmostEqual(bv["nominal_brazilian_stress_pa"],
                                   expected_bts)
            self.assertEqual(bv["nominal_brazilian_stress_pa"],
                             bv["brazilian_splitting_strength_pa"])
            self.assertEqual(max(bts["series"]["compression_load_N"]), 90000.0)
            self.assertEqual(bv["peak_load_synthesized_source_value"], 90.0)
            self.assertEqual(bv["peak_load_raw_channel_values"],
                             expected_raw)

    def test_paired_channel_sign_conflict_is_rejected_not_averaged(self):
        for fn, extras in (
                (compute_ucs_metrics, {}),
                (compute_bts_metrics, self._bts_kwargs())):
            if fn is compute_ucs_metrics:
                base = dict(frames=[0, 1, 2], loads=[0.0, 100.0, 60.0],
                            load_unit="kN",
                            compression_sign="positive_is_compression",
                            diameter=50.0, diameter_unit="mm")
            else:
                base = {k: v for k, v in extras.items()
                        if k not in ("frames", "loads", "load_unit",
                                     "compression_sign", "diameter",
                                     "diameter_unit")}
                base.update(frames=[0, 1, 2], loads=[0.0, 100.0, 60.0],
                            load_unit="kN",
                            compression_sign="positive_is_compression",
                            diameter=50.0, diameter_unit="mm")
            result = fn(**dict(base, paired_loads=[0.0, -80.0, -60.0]))
            values = result["values"]
            self.assertIsNone(values["peak_load_N"])
            self.assertEqual(result["reasons"]["peak_load"],
                             "INVALID_COMPRESSION_SIGN")
            self.assertIsNone(values["peak_nominal_stress_pa"]
                              if fn is compute_ucs_metrics else
                              values["nominal_brazilian_stress_pa"])
            if fn is compute_bts_metrics:
                self.assertIsNone(values["brazilian_splitting_strength_pa"])
            # raw readings are preserved even when the sign check rejects
            self.assertEqual(result["series"]["raw_channel_1_source"],
                             [0.0, 100.0, 60.0])
            self.assertEqual(result["series"]["raw_channel_2_source"],
                             [0.0, -80.0, -60.0])
            self.assertIsNone(result["series"]["compression_load_N"])

        # valid negative-is-compression convention on both channels
        ucs_neg = compute_ucs_metrics(
            frames=[0, 1, 2], loads=[0.0, -100.0, -60.0], load_unit="kN",
            compression_sign="negative_is_compression",
            diameter=50.0, diameter_unit="mm",
            paired_loads=[0.0, -80.0, -60.0])
        self.assertAlmostEqual(ucs_neg["values"]["peak_load_N"], 90000.0)
        self.assertEqual(ucs_neg["values"]["peak_frame"], 1)
        bts_neg = compute_bts_metrics(**self._bts_kwargs(
            loads=[0.0, -100.0, -60.0],
            compression_sign="negative_is_compression",
            paired_loads=[0.0, -80.0, -60.0]))
        self.assertAlmostEqual(bts_neg["values"]["peak_load_N"], 90000.0)
        self.assertAlmostEqual(
            bts_neg["values"]["brazilian_splitting_strength_pa"],
            2.0 * 90000.0 / (math.pi * 0.05 * 0.02))

    def test_missing_height_unit_keeps_peak_and_stress_but_not_strain(self):
        for height_unit in (None, ""):
            result = self._ucs_curve(height_unit=height_unit)
            values = result["values"]
            self.assertEqual(result["status"]["peak_load"], "COMPUTED")
            self.assertAlmostEqual(values["peak_load_N"], 100000.0)
            self.assertEqual(result["status"]["peak_nominal_stress"],
                             "COMPUTED")
            self.assertAlmostEqual(
                values["peak_nominal_stress_pa"],
                100000.0 / (math.pi * 0.05 ** 2 / 4.0))
            self.assertIsNone(values["peak_strain"])
            self.assertIsNone(values["modulus_pa"])
            self.assertEqual(result["reasons"]["peak_strain"],
                             "DIMENSION_UNIT_MISSING")
            self.assertEqual(result["reasons"]["modulus"],
                             "DIMENSION_UNIT_MISSING")
            self.assertAlmostEqual(values["peak_displacement_m"], 1.0e-4)

    def test_empty_records_and_missing_fit_interval_do_not_crash(self):
        empty = compute_ucs_metrics(
            frames=[], loads=[], load_unit="kN",
            compression_sign="positive_is_compression",
            diameter=50.0, diameter_unit="mm",
            displacements=[], displacement_unit="mm",
            initial_height=100.0, height_unit="mm")
        self.assertEqual(empty["n_records"], 0)
        self.assertIsNone(empty["values"]["peak_load_N"])
        self.assertIsNone(empty["values"]["peak_frame"])
        self.assertIsNone(empty["values"]["peak_nominal_stress_pa"])
        self.assertIsNone(empty["values"]["peak_strain"])
        self.assertIsNone(empty["values"]["modulus_pa"])
        self.assertEqual(empty["reasons"]["peak_load"], "NO_RECORDS")
        self.assertEqual(empty["reasons"]["peak_strain"], "NO_RECORDS")

        empty_disp = self._ucs_curve(displacements=[])
        self.assertEqual(empty_disp["status"]["peak_load"], "COMPUTED")
        self.assertEqual(empty_disp["status"]["peak_nominal_stress"],
                         "COMPUTED")
        self.assertEqual(empty_disp["reasons"]["peak_strain"],
                         "MISSING_DISPLACEMENT")
        self.assertIsNone(empty_disp["values"]["modulus_pa"])

        bts_empty = compute_bts_metrics(
            frames=[], loads=[], load_unit="kN",
            compression_sign="positive_is_compression",
            diameter=50.0, diameter_unit="mm",
            thickness=20.0, thickness_unit="mm",
            contact_geometry="diametral_line",
            failure_evidence="splitting_along_loading_diameter")
        self.assertEqual(bts_empty["n_records"], 0)
        self.assertEqual(bts_empty["reasons"]["peak_load"], "NO_RECORDS")
        self.assertIsNone(bts_empty["values"]["peak_load_N"])
        self.assertIsNone(bts_empty["values"]["nominal_brazilian_stress_pa"])
        self.assertIsNone(bts_empty["values"]["brazilian_splitting_strength_pa"])

        no_fit = self._ucs_curve(fit_interval=None)
        self.assertEqual(no_fit["status"]["peak_load"], "COMPUTED")
        self.assertEqual(no_fit["status"]["peak_nominal_stress"], "COMPUTED")
        self.assertEqual(no_fit["status"]["peak_strain"], "COMPUTED")
        self.assertIsNone(no_fit["values"]["modulus_pa"])
        self.assertEqual(no_fit["reasons"]["modulus"], "FIT_INTERVAL_MISSING")
        self.assertIsNone(no_fit["conventions"]["modulus_interval_of_peak"])
        self.assertIsNone(no_fit["records"]["modulus"]["fit_interval"])
        malformed = self._ucs_curve(fit_interval=(0.5,))
        self.assertIsNone(malformed["values"]["modulus_pa"])
        self.assertEqual(malformed["reasons"]["modulus"],
                         "INVALID_FIT_INTERVAL")
        self.assertAlmostEqual(malformed["values"]["peak_nominal_stress_pa"],
                               no_fit["values"]["peak_nominal_stress_pa"])

    def test_bts_contact_evidence_must_be_confirmed(self):
        base = self._bts_kwargs()
        base.pop("contact_geometry")
        cases = [
            (None, "CONTACT_GEOMETRY_NOT_DECLARED", "NOT_DECLARED"),
            ("", "CONTACT_GEOMETRY_NOT_DECLARED", "NOT_DECLARED"),
            ("unknown", "CONTACT_GEOMETRY_UNKNOWN", "UNKNOWN"),
            ("distributed_arc", "UNSUPPORTED_LOADING_CONTACT", "UNSUPPORTED"),
        ]
        for contact, reason, code_status in cases:
            kwargs = dict(base)
            if contact is not None:
                kwargs["contact_geometry"] = contact
            result = compute_bts_metrics(**kwargs)
            self.assertEqual(result["values"]["contact_status"], code_status)
            self.assertIsNone(result["values"]["nominal_brazilian_stress_pa"])
            self.assertIsNone(result["values"]["brazilian_splitting_strength_pa"])
            self.assertEqual(result["reasons"]["nominal_brazilian_stress"],
                             reason)
            self.assertEqual(
                result["reasons"]["brazilian_splitting_strength"], reason)
        confirmed = compute_bts_metrics(**base,
                                         contact_geometry="diametral_line")
        self.assertEqual(confirmed["values"]["contact_status"],
                         "CONFIRMED_DIAMETRAL_LINE")
        self.assertAlmostEqual(
            confirmed["values"]["nominal_brazilian_stress_pa"],
            2.0 * 90000.0 / (math.pi * 0.05 * 0.02))
        self.assertEqual(
            confirmed["values"]["brazilian_splitting_strength_pa"],
            confirmed["values"]["nominal_brazilian_stress_pa"])
        no_evidence = compute_bts_metrics(
            **dict(base, contact_geometry="diametral_line",
                   failure_evidence=None))
        self.assertIsNotNone(no_evidence["values"]["nominal_brazilian_stress_pa"])
        self.assertIsNone(
            no_evidence["values"]["brazilian_splitting_strength_pa"])
        self.assertEqual(
            no_evidence["reasons"]["brazilian_splitting_strength"],
            "INSUFFICIENT_FAILURE_EVIDENCE")

    def test_strain_zero_is_first_recorded_frame_not_absolute_datum(self):
        result = self._ucs_curve(
            frames=[0, 1, 2, 3],
            loads=[0.0, 10.0, 20.0, 30.0], load_unit="kN",
            displacements=[5.0, 5.02, 5.06, 5.10])
        self.assertEqual(result["status"]["peak_strain"], "COMPUTED")
        self.assertEqual(result["series"]["strain"][0], 0.0)
        self.assertAlmostEqual(result["series"]["strain"][1], 0.0002)
        self.assertAlmostEqual(result["series"]["strain"][3], 0.001)
        self.assertEqual(METHOD_VERSION, "cc04-1.1")


class PhysicalDiagnosticsTests(unittest.TestCase):
    """CC05: five diagnostic classes, synthetic controls and edge cases."""

    def _result(self, case_id: str):
        from analysis import physical_diagnostics as pd
        case = next(c for c in pd.synthetic_diagnostic_cases()
                    if c["case_id"] == case_id)
        return pd.run_diagnostics(case)

    def test_synthetic_table_matches_expected_and_covers_five_classes(self):
        from analysis import physical_diagnostics as pd
        cases = pd.synthetic_diagnostic_cases()
        report = pd.evaluate_cases(cases)
        self.assertGreaterEqual(report["n_inputs"], 10)
        self.assertEqual(report["n_inputs"], 19)
        self.assertEqual(report["n_match"], report["n_inputs"])
        self.assertEqual(report["n_false_positive"], 0)
        self.assertEqual(report["n_false_negative"], 0)
        self.assertGreaterEqual(report["n_unknown_cause"], 4)
        for cls in pd.CLASSES:
            rows = [r for r in report["rows"] if r["diagnostic_class"] == cls]
            self.assertTrue(any(r["expected_primary_status"] == "NO_ANOMALY_DETECTED"
                                for r in rows), cls)
            self.assertTrue(any(r["expected_primary_status"] in (
                "PHYSICAL_ANOMALY_SUSPECTED", "DATA_ISSUE_SUSPECTED")
                for r in rows), cls)
        by_id = {r["case_id"]: r for r in report["rows"]}
        self.assertEqual(by_id["inertia_missing_threshold_01"]
                         ["actual_primary_status"], "INSUFFICIENT_CRITERION")
        self.assertIn("NO_DECLARED_THRESHOLD",
                      by_id["inertia_missing_threshold_01"]["actual_codes"])
        self.assertIn("MISSING_CHANNEL",
                      by_id["reaction_missing_channel_01"]["actual_codes"])
        self.assertIn("MISSING_OBSERVATION_CHANNEL",
                      by_id["inertia_missing_channel_01"]["actual_codes"])
        compound = by_id["compound_data_first_01"]
        self.assertEqual(compound["actual_primary_status"], "DATA_ISSUE_FIRST")
        self.assertTrue(compound["actual_data_issue_first"])

    def test_every_diagnosis_has_required_evidence_fields_and_indicators(self):
        from analysis import physical_diagnostics as pd
        for case in pd.synthetic_diagnostic_cases():
            res = pd.run_diagnostics(case)
            self.assertTrue(res["synthetic_flag"] == "SYNTHETIC")
            self.assertTrue(res["does_not_change_permit_or_evidence_status"])
            self.assertTrue(res["raw_records_preserved"])
            self.assertEqual(
                set(res["affected_indicators"])
                & set(res["unaffected_indicators"]), set())
            self.assertEqual(
                set(res["limited_indicators"]) & set(res["unaffected_indicators"]),
                set())
            for d in res["diagnoses"]:
                for field in ("class", "status", "code", "associated_frames",
                              "channels", "observed", "criterion",
                              "supporting_evidence", "opposing_evidence",
                              "competing_explanations", "suggested_action",
                              "does_not_change_permit_or_evidence_status"):
                    self.assertIn(field, d, (case["case_id"], field))
                self.assertIn("rule", d["criterion"])
                self.assertIn("source", d["criterion"])
                action = d["suggested_action"]
                self.assertIn("auto_tuning", action)
                self.assertFalse(action["auto_tuning"])
                self.assertIn("single_change", action)
                self.assertIn("expected_change", action)
                for obs in d["observed"]:
                    self.assertIn("channel", obs)
                self.assertTrue(d["raw_records_preserved"])
        compound = self._result("compound_data_first_01")
        self.assertTrue(compound["data_issue_first"])
        self.assertFalse(compound["physical_attribution_allowed"])
        statuses = sorted(d["status"] for d in compound["diagnoses"])
        self.assertEqual(statuses,
                         ["DATA_ISSUE_SUSPECTED", "PHYSICAL_ANOMALY_SUSPECTED"])

    def test_unit_conflict_separates_reversible_conversion_from_contradiction(self):
        from analysis import physical_diagnostics as pd
        consistent = pd.diagnose_unit_conflict({
            "channels": [{"name": "disp", "column_unit": "mm",
                          "metadata_unit": "mm", "quantity": "displacement"}],
            "comparisons": [{"name": "mm_vs_m", "quantity": "displacement",
                             "a_unit": "mm", "b_unit": "m",
                             "a_values": [250.0], "b_values": [0.25]}]})
        self.assertEqual(consistent["status"], "NO_ANOMALY_DETECTED")
        self.assertTrue(consistent["reversible_conversion_only_is_not_anomaly"])
        self.assertEqual(consistent["affected_indicators"], [])
        contradiction = pd.diagnose_unit_conflict({
            "channels": [{"name": "disp", "column_unit": "mm",
                          "metadata_unit": "m", "quantity": "displacement"}]})
        self.assertEqual(contradiction["status"], "DATA_ISSUE_SUSPECTED")
        self.assertEqual(contradiction["code"], "UNIT_METADATA_CONTRADICTION")
        self.assertIn("peak_strain", contradiction["affected_indicators"])
        self.assertIn("peak_load", contradiction["unaffected_indicators"])
        unknown = pd.diagnose_unit_conflict({
            "channels": [{"name": "load", "column_unit": "furlong",
                          "metadata_unit": "furlong", "quantity": "force"}]})
        self.assertEqual(unknown["code"], "UNIT_UNKNOWN")

    def test_reaction_misalignment_suspends_physical_attribution(self):
        from analysis import physical_diagnostics as pd
        top = [0.0, 10.0, 30.0, 55.0, 80.0, 100.0, 60.0]
        frames = [0, 1, 2, 3, 4, 5, 6]
        misaligned = self._result("reaction_anomaly_timestamp_01")
        diag = misaligned["diagnoses"][0]
        self.assertEqual(diag["status"], "DATA_ISSUE_SUSPECTED")
        self.assertEqual(diag["code"], "TIMESTAMP_MISALIGNED")
        self.assertFalse(diag["physical_attribution_allowed"])
        self.assertFalse(misaligned["physical_attribution_allowed"])
        self.assertNotIn("REACTION_MISMATCH", [d["code"] for d in misaligned["diagnoses"]])
        no_tol = pd.diagnose_reaction_mismatch({
            "top_force": top, "bottom_force": [v * 0.8 for v in top],
            "frames_top": frames, "frames_bottom": frames,
            "top_unit": "kN", "bottom_unit": "kN",
            "sign_convention": "positive_is_compression",
            "axis_top": "z", "axis_bottom": "z"})
        self.assertEqual(no_tol["status"], "INSUFFICIENT_CRITERION")
        self.assertEqual(no_tol["code"], "NO_DECLARED_TOLERANCE")
        bad_sign = pd.diagnose_reaction_mismatch({
            "top_force": top, "bottom_force": top,
            "frames_top": frames, "frames_bottom": frames,
            "top_unit": "kN", "bottom_unit": "kN",
            "sign_convention": None,
            "tolerance": {"relative": 0.05, "source": "declared"}})
        self.assertEqual(bad_sign["code"], "SIGN_OR_DIRECTION_CONFLICT")
        self.assertEqual(bad_sign["status"], "DATA_ISSUE_SUSPECTED")

    def test_inertia_stage_threshold_and_control_suggestion(self):
        from analysis import physical_diagnostics as pd
        anomaly = self._result("inertia_anomaly_01")
        diag = anomaly["diagnoses"][0]
        self.assertEqual(diag["status"], "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertTrue(diag["suggested_action"]["requires_new_run"])
        self.assertTrue(diag["suggested_action"]["requires_separate_operation_permit"])
        self.assertIn("loading rate",
                      diag["suggested_action"]["single_change"].lower())
        self.assertIn("modulus", anomaly["affected_indicators"])
        # post-peak spike only is excluded from pre-peak inertia attribution
        post_only = pd.diagnose_pre_peak_inertia({
            "peak_frame": 5,
            "observations": [{"frame": 6, "metric": "kinetic_energy_fraction",
                              "value": 0.5, "unit": "1"}],
            "criterion": {"metric": "kinetic_energy_fraction",
                          "threshold": 0.05, "source": "declared_protocol_v1"}})
        self.assertEqual(post_only["code"], "NO_PRE_PEAK_OBSERVATION")
        self.assertEqual(post_only["status"], "INSUFFICIENT_EVIDENCE")
        missing_threshold = self._result("inertia_missing_threshold_01")
        self.assertTrue(missing_threshold["diagnoses"][0].get("unknown_cause"))
        self.assertEqual(missing_threshold["diagnoses"][0]["criterion"]["threshold"],
                         None)

    def test_postpeak_drop_criterion_and_location_limit(self):
        from analysis import physical_diagnostics as pd
        anomaly = self._result("postpeak_anomaly_01")
        diag = anomaly["diagnoses"][0]
        self.assertEqual(diag["status"], "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertEqual(diag["code"], "POST_PEAK_SUDDEN_FAILURE_OBSERVED")
        self.assertTrue(diag["location_interpretation_limited"])
        self.assertEqual(diag["stage"], "post_peak")
        self.assertIn("initiation_location", anomaly["limited_indicators"])
        self.assertNotIn("initiation_location", anomaly["affected_indicators"])
        self.assertIn("post_peak_response", anomaly["affected_indicators"])
        self.assertIn("modulus", anomaly["unaffected_indicators"])
        no_threshold = pd.diagnose_post_peak_fracture({
            "frames": [0, 1, 2], "force": [0.0, 100.0, 50.0],
            "force_unit": "kN", "drop_criterion": {"fraction": None,
                                                   "source": None}})
        self.assertEqual(no_threshold["status"], "INSUFFICIENT_CRITERION")
        self.assertEqual(no_threshold["code"], "NO_DECLARED_THRESHOLD")

    def test_missing_crack_events_limits_initiation_location(self):
        from analysis import physical_diagnostics as pd
        missing = self._result("cracks_missing_01")
        diag = missing["diagnoses"][0]
        self.assertEqual(diag["code"], "CRACK_EVENTS_NOT_CAPTURED")
        self.assertEqual(diag["status"], "INSUFFICIENT_EVIDENCE")
        self.assertTrue(diag["data_issue_first"])
        self.assertTrue(diag["data_gap"])
        self.assertEqual(diag["initiation_location_interpretation"], "LIMITED")
        self.assertIn("initiation_location", missing["limited_indicators"])
        self.assertIn("crack_event_count", missing["limited_indicators"])
        self.assertIn("peak_nominal_stress", missing["unaffected_indicators"])
        supported = self._result("loading_end_supported_01")["diagnoses"][0]
        self.assertEqual(supported["status"], "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertEqual(supported["code"], "LOADING_END_LOCAL_ANOMALY_SUPPORTED")
        unsupported = self._result("loading_end_unsupported_01")["diagnoses"][0]
        self.assertEqual(unsupported["status"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(unsupported["code"], "LOADING_END_ANOMALY_UNSUPPORTED")
        self.assertIn("initiation_location",
                      self._result("loading_end_unsupported_01")
                      ["limited_indicators"])

    def test_no_auto_tuning_no_permit_or_evidence_change_no_raw_deletion(self):
        from analysis import physical_diagnostics as pd
        for case in pd.synthetic_diagnostic_cases():
            for d in pd.run_diagnostics(case)["diagnoses"]:
                self.assertFalse(d["suggested_action"]["auto_tuning"])
                self.assertTrue(d["does_not_change_permit_or_evidence_status"])
                self.assertTrue(d["raw_records_preserved"])
                joined = " ".join(d["opposing_evidence"] +
                                  d["supporting_evidence"]).lower()
                self.assertNotIn("smooth", joined)
                self.assertNotIn("delete", joined)


class CC05R1BoundaryRegressionTests(unittest.TestCase):
    """CC05-R1: precondition checks before physical attribution (synthetic)."""

    @staticmethod
    def _cases():
        from analysis import physical_diagnostics as pd
        return {c["case_id"]: c for c in pd.synthetic_diagnostic_cases()}

    def _run_patched(self, case_id, patch=None, missing=()):
        import copy
        from analysis import physical_diagnostics as pd
        case = copy.deepcopy(self._cases()[case_id])
        if patch:
            case["input"].update(patch)
        for key in missing:
            case["input"].pop(key, None)
        return pd.run_diagnostics(case)

    def test_reaction_preconditions_block_physical_attribution(self):
        from analysis import physical_diagnostics as pd
        cases = self._cases()
        top = cases["reaction_control_01"]["input"]["top_force"]
        bottom = [v * 1000.0 * 1.01
                  for v in top]
        # positive control: reversible kN vs N unit conversion, declared sign
        ok = self._run_patched("reaction_control_01")
        self.assertEqual(ok["primary_status"], "NO_ANOMALY_DETECTED")
        self.assertTrue(ok["physical_attribution_allowed"])

        # valid negative-is-compression convention on both channels
        neg = pd.diagnose_reaction_mismatch(
            dict(top_force=[-v for v in top],
                 bottom_force=[-v for v in bottom],
                 frames_top=list(range(7)), frames_bottom=list(range(7)),
                 top_unit="kN", bottom_unit="N",
                 sign_convention="negative_is_compression",
                 axis_top="z", axis_bottom="z",
                 tolerance={"relative": 0.05, "source": "declared_protocol"}))
        self.assertEqual(neg["status"], "NO_ANOMALY_DETECTED")

        # still detects genuine physical mismatch when evidence is complete
        phys = pd.diagnose_reaction_mismatch(
            dict(top_force=top, bottom_force=[v * 0.8 for v in top],
                 frames_top=list(range(7)), frames_bottom=list(range(7)),
                 top_unit="kN", bottom_unit="kN",
                 sign_convention="positive_is_compression",
                 axis_top="z", axis_bottom="z",
                 tolerance={"relative": 0.05, "source": "declared_protocol"}))
        self.assertEqual(phys["status"], "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertEqual(phys["code"], "REACTION_MISMATCH")
        self.assertTrue(phys["physical_attribution_allowed"])

        negative_cases = [
            ("no_finite_pairs", dict(top_force=[None] * 7), (),
             "DATA_ISSUE_SUSPECTED", "NON_FINITE_FORCE_VALUES"),
            ("contradictory_sign",
             dict(bottom_force=[-n for n in cases["reaction_control_01"]
                                ["input"]["bottom_force"]]), (),
             "DATA_ISSUE_SUSPECTED", "SIGN_OR_DIRECTION_CONFLICT"),
            ("offset_times",
             dict(timestamps_top=list(range(7)),
                  timestamps_bottom=list(range(1, 8))), (),
             "DATA_ISSUE_SUSPECTED", "TIMESTAMP_MISALIGNED"),
            ("missing_units", {}, ("top_unit", "bottom_unit"),
             "DATA_ISSUE_SUSPECTED", "UNIT_MISSING"),
            ("missing_axes", {}, ("axis_top", "axis_bottom"),
             "DATA_ISSUE_SUSPECTED", "SIGN_OR_DIRECTION_CONFLICT"),
            ("sampling_mismatch",
             dict(sampling_interval_top=1.0, sampling_interval_bottom=2.0),
             (), "DATA_ISSUE_SUSPECTED", "SAMPLING_FREQUENCY_MISMATCH"),
            ("invalid_sampling",
             dict(sampling_interval_top=float("nan"),
                  sampling_interval_bottom=1.0),
             (), "DATA_ISSUE_SUSPECTED", "INVALID_SAMPLING_INTERVAL"),
            ("nan_threshold",
             dict(tolerance={"relative": float("nan"), "source": "declared"}),
             (), "INSUFFICIENT_CRITERION", "INVALID_DECLARED_TOLERANCE"),
            ("negative_threshold",
             dict(tolerance={"relative": -0.05, "source": "declared"}),
             (), "INSUFFICIENT_CRITERION", "INVALID_DECLARED_TOLERANCE"),
            ("threshold_without_source",
             dict(tolerance={"relative": 0.05}), (),
             "INSUFFICIENT_CRITERION", "NO_DECLARED_TOLERANCE"),
        ]
        for name, patch, missing, expected_status, expected_code in negative_cases:
            with self.subTest(name=name):
                case_id = ("reaction_anomaly_magnitude_01"
                           if name in ("invalid_sampling", "nan_threshold",
                                       "negative_threshold",
                                       "threshold_without_source")
                           else "reaction_control_01")
                res = self._run_patched(case_id, patch, missing)
                self.assertEqual(res["primary_status"], expected_status)
                self.assertFalse(res["physical_attribution_allowed"])
                self.assertEqual(res["diagnoses"][0]["code"], expected_code)
                self.assertFalse(res["diagnoses"][0]
                                 ["physical_attribution_allowed"])

    def test_inertia_dimension_and_attribution_guards(self):
        from analysis import physical_diagnostics as pd
        anomaly = self._run_patched("inertia_anomaly_01")
        self.assertEqual(anomaly["primary_status"],
                         "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertTrue(anomaly["physical_attribution_allowed"])
        control = self._run_patched("inertia_control_01")
        self.assertEqual(control["primary_status"], "NO_ANOMALY_DETECTED")
        self.assertTrue(control["physical_attribution_allowed"])

        wrong = self._run_patched(
            "inertia_anomaly_01",
            dict(observations=[dict(frame=2, metric="kinetic_energy_fraction",
                                    value=0.12, unit="MPa")]))
        self.assertEqual(wrong["primary_status"], "DATA_ISSUE_SUSPECTED")
        self.assertEqual(wrong["diagnoses"][0]["code"],
                         "INERTIA_METRIC_UNIT_CONFLICT")
        self.assertFalse(wrong["physical_attribution_allowed"])
        missing_unit = self._run_patched(
            "inertia_anomaly_01",
            dict(observations=[dict(frame=2, metric="kinetic_energy_fraction",
                                    value=0.12)]))
        self.assertEqual(missing_unit["primary_status"],
                         "DATA_ISSUE_SUSPECTED")
        self.assertFalse(missing_unit["physical_attribution_allowed"])
        nan_thr = self._run_patched(
            "inertia_anomaly_01",
            dict(criterion={"metric": "kinetic_energy_fraction",
                            "threshold": float("nan"),
                            "source": "declared"}))
        self.assertEqual(nan_thr["primary_status"], "INSUFFICIENT_CRITERION")
        self.assertEqual(nan_thr["diagnoses"][0]["code"],
                         "INVALID_DECLARED_THRESHOLD")
        self.assertFalse(nan_thr["physical_attribution_allowed"])
        for case_id in ("inertia_missing_threshold_01",
                        "inertia_missing_channel_01"):
            res = self._run_patched(case_id)
            self.assertFalse(res["physical_attribution_allowed"])
            self.assertFalse(res["diagnoses"][0]
                             ["physical_attribution_allowed"])

        compound = pd.run_diagnostics({
            "case_id": "compound-r1", "diagnostic_class": "compound",
            "synthetic_flag": "SYNTHETIC",
            "input": {"cases": [
                {"diagnostic_class": "pre_peak_inertia",
                 "input": {"peak_frame": 5, "observations": [
                     {"frame": 2, "metric": "kinetic_energy_fraction",
                      "value": 0.12, "unit": "MPa"}],
                     "criterion": {"metric": "kinetic_energy_fraction",
                                   "threshold": 0.05,
                                   "source": "declared_protocol_v1"}}},
                {"diagnostic_class": "pre_peak_inertia",
                 "input": {"peak_frame": 5, "observations": [
                     {"frame": 2, "metric": "kinetic_energy_fraction",
                      "value": 0.12, "unit": "1"}],
                     "criterion": {"metric": "kinetic_energy_fraction",
                                   "threshold": 0.05,
                                   "source": "declared_protocol_v1"}}},
            ]}})
        self.assertEqual(compound["primary_status"], "DATA_ISSUE_FIRST")
        self.assertTrue(compound["data_issue_first"])
        self.assertFalse(compound["physical_attribution_allowed"])
        self.assertEqual(compound["diagnostic_version"], "cc05-1.3")
        self.assertEqual(
            set(compound["affected_indicators"])
            & set(compound["unaffected_indicators"]), set())

    def test_loading_end_requires_loading_end_event_positions(self):
        from analysis import physical_diagnostics as pd
        supported = self._run_patched("loading_end_supported_01")
        self.assertEqual(supported["primary_status"],
                         "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertTrue(supported["physical_attribution_allowed"])
        middle = self._run_patched(
            "loading_end_supported_01",
            dict(crack_events=[dict(frame=6, mode="tension",
                                    location="mid_height")],
                 loading_end_context=dict(
                     self._cases()["loading_end_supported_01"]["input"]
                     ["loading_end_context"], event_locations=["mid_height"])))
        self.assertEqual(middle["primary_status"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(middle["diagnoses"][0]["code"],
                         "LOADING_END_ANOMALY_UNSUPPORTED")
        self.assertFalse(middle["physical_attribution_allowed"])
        mismatch = self._run_patched(
            "loading_end_supported_01",
            dict(loading_end_context=dict(
                self._cases()["loading_end_supported_01"]["input"]
                ["loading_end_context"], event_locations=["mid_height"])))
        self.assertEqual(mismatch["primary_status"], "INSUFFICIENT_EVIDENCE")
        self.assertFalse(mismatch["physical_attribution_allowed"])
        unsupported = self._run_patched("loading_end_unsupported_01")
        self.assertFalse(unsupported["physical_attribution_allowed"])


class CC05R2BoundaryRegressionTests(unittest.TestCase):
    """CC05-R2: full-sequence pairing, metric/frame checks, strict evidence."""

    @staticmethod
    def _cases():
        from analysis import physical_diagnostics as pd
        return {c["case_id"]: c for c in pd.synthetic_diagnostic_cases()}

    def _run_patched(self, case_id, patch=None):
        import copy
        from analysis import physical_diagnostics as pd
        case = copy.deepcopy(self._cases()[case_id])
        if patch:
            case["input"].update(patch)
        return pd.run_diagnostics(case)

    def test_r2_reaction_full_sequence_nan_empty_and_time_order(self):
        from analysis import physical_diagnostics as pd
        v = list(range(7))
        nan = float("nan")
        neg = [
            ("timestamp_nan", dict(timestamps_top=[0, 1, 2, nan, 4, 5, 6],
                                   timestamps_bottom=v),
             "INVALID_TIMESTAMP_SEQUENCE"),
            ("frame_nan", dict(frames_bottom=[0, 1, 2, nan, 4, 5, 6]),
             "INVALID_FRAME_SEQUENCE"),
            ("time_reverse",
             dict(timestamps_top=[0, 1, 2, 1, 4, 5, 6],
                  timestamps_bottom=[0, 1, 2, 1, 4, 5, 6]),
             "TIMESTAMP_ORDER_INVALID"),
            ("no_keys", dict(frames_top=[None] * 7, frames_bottom=[None] * 7),
             "INVALID_FRAME_SEQUENCE"),
            ("blank_axes", dict(axis_top=" ", axis_bottom=" "),
             "SIGN_OR_DIRECTION_CONFLICT"),
            ("irregular_time",
             dict(timestamps_top=[0, 1, 2, 4, 5, 6, 7],
                  timestamps_bottom=[0, 1, 2, 4, 5, 6, 7]),
             "IRREGULAR_SAMPLING_INTERVAL"),
        ]
        for name, patch, expected_code in neg:
            with self.subTest(name=name):
                res = self._run_patched("reaction_control_01", patch)
                self.assertNotEqual(res["primary_status"],
                                    "NO_ANOMALY_DETECTED")
                self.assertFalse(res["physical_attribution_allowed"])
                self.assertFalse(res["diagnoses"][0]
                                 ["physical_attribution_allowed"])
                self.assertEqual(res["diagnoses"][0]["code"], expected_code)
        # valid frames-only positive control remains accepted
        ok = self._run_patched("reaction_control_01")
        self.assertEqual(ok["primary_status"], "NO_ANOMALY_DETECTED")
        self.assertTrue(ok["physical_attribution_allowed"])
        # valid regular timestamps on both ends too
        timed = self._run_patched(
            "reaction_control_01",
            dict(timestamps_top=[0.1 * i for i in range(7)],
                 timestamps_bottom=[0.1 * i for i in range(7)]))
        self.assertEqual(timed["primary_status"], "NO_ANOMALY_DETECTED")
        self.assertTrue(timed["physical_attribution_allowed"])
        explicit_dt = self._run_patched(
            "reaction_control_01",
            dict(sampling_interval_top=0.001,
                 sampling_interval_bottom=0.001))
        self.assertEqual(explicit_dt["primary_status"], "NO_ANOMALY_DETECTED")
        self.assertTrue(explicit_dt["physical_attribution_allowed"])
        # non-finite force/axis whitespace still suspended
        bad_axis = pd.diagnose_reaction_mismatch(dict(
            top_force=[0.0, 1.0, 2.0], bottom_force=[0.0, 1.0, 2.0],
            frames_top=[0, 1, 2], frames_bottom=[0, 1, 2],
            top_unit="kN", bottom_unit="kN",
            sign_convention="positive_is_compression",
            axis_top=" ", axis_bottom=" ",
            tolerance={"relative": 0.1, "source": "declared"}))
        self.assertEqual(bad_axis["code"], "SIGN_OR_DIRECTION_CONFLICT")
        self.assertFalse(bad_axis["physical_attribution_allowed"])

    def test_r2_inertia_metric_dimension_and_frame_guards(self):
        from analysis import physical_diagnostics as pd
        anomaly = self._run_patched("inertia_anomaly_01")
        self.assertEqual(anomaly["primary_status"],
                         "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertTrue(anomaly["physical_attribution_allowed"])
        missing_metric = self._run_patched(
            "inertia_anomaly_01",
            dict(criterion=dict(threshold=0.05, source="declared"),
                 observations=[dict(frame=2,
                                    metric="kinetic_energy_fraction",
                                    value=0.12, unit="MPa")]))
        self.assertEqual(missing_metric["primary_status"],
                         "DATA_ISSUE_SUSPECTED")
        self.assertEqual(missing_metric["diagnoses"][0]["code"],
                         "INERTIA_METRIC_UNIT_CONFLICT")
        self.assertFalse(missing_metric["physical_attribution_allowed"])
        unknown = self._run_patched(
            "inertia_anomaly_01",
            dict(criterion=dict(metric="unknown", threshold=0.05,
                                source="declared"),
                 observations=[dict(frame=2, metric="unknown",
                                    value=0.12, unit="MPa")]))
        self.assertEqual(unknown["primary_status"], "DATA_ISSUE_SUSPECTED")
        self.assertEqual(unknown["diagnoses"][0]["code"],
                         "INERTIA_METRIC_UNKNOWN")
        self.assertFalse(unknown["physical_attribution_allowed"])
        bad_frame = self._run_patched(
            "inertia_anomaly_01",
            dict(observations=[dict(frame="unknown",
                                    metric="kinetic_energy_fraction",
                                    value=0.12, unit="1")]))
        self.assertEqual(bad_frame["primary_status"],
                         "DATA_ISSUE_SUSPECTED")
        self.assertEqual(bad_frame["diagnoses"][0]["code"],
                         "INVALID_OBSERVATION_FRAME")
        self.assertFalse(bad_frame["physical_attribution_allowed"])
        bad_peak = self._run_patched(
            "inertia_anomaly_01", dict(peak_frame=float("inf")))
        self.assertEqual(bad_peak["primary_status"],
                         "INSUFFICIENT_EVIDENCE")
        self.assertEqual(bad_peak["diagnoses"][0]["code"],
                         "INVALID_PEAK_FRAME")
        self.assertFalse(bad_peak["physical_attribution_allowed"])
        missing_criterion_metric = pd.diagnose_pre_peak_inertia({
            "peak_frame": 5,
            "observations": [{"frame": 2,
                              "metric": "kinetic_energy_fraction",
                              "value": 0.12, "unit": "1"}],
            "criterion": {"threshold": 0.05, "source": "declared"}})
        self.assertEqual(missing_criterion_metric["status"],
                         "INSUFFICIENT_CRITERION")
        self.assertEqual(missing_criterion_metric["code"],
                         "NO_DECLARED_METRIC")
        self.assertFalse(missing_criterion_metric
                         ["physical_attribution_allowed"])

    def test_r2_postpeak_threshold_guard_and_loading_end_labels(self):
        from analysis import physical_diagnostics as pd
        post = self._run_patched("postpeak_control_01")
        self.assertEqual(post["primary_status"], "NO_ANOMALY_DETECTED")
        self.assertTrue(post["physical_attribution_allowed"])
        for fraction, source, expected_code in (
                (float("nan"), "declared", "INVALID_DECLARED_THRESHOLD"),
                (float("inf"), "declared", "INVALID_DECLARED_THRESHOLD"),
                (-0.1, "declared", "INVALID_DECLARED_THRESHOLD"),
                (1.5, "declared", "INVALID_DECLARED_THRESHOLD"),
                (0.2, None, "NO_DECLARED_THRESHOLD")):
            with self.subTest(fraction=fraction, source=source):
                res = self._run_patched(
                    "postpeak_control_01",
                    dict(drop_criterion={"fraction": fraction,
                                         "source": source}))
                self.assertEqual(res["primary_status"],
                                 "INSUFFICIENT_CRITERION")
                self.assertEqual(res["diagnoses"][0]["code"],
                                 expected_code)
                self.assertFalse(res["physical_attribution_allowed"])
                self.assertFalse(res["diagnoses"][0]
                                 ["physical_attribution_allowed"])
        ctx = self._cases()["loading_end_supported_01"]["input"][
            "loading_end_context"]
        for name, patch, expected in (
                ("negated_label",
                 dict(crack_events=[dict(frame=6, mode="tension",
                                         location="not_loading_end")]),
                 "LOADING_END_ANOMALY_UNSUPPORTED"),
                ("opposite_end",
                 dict(crack_events=[dict(frame=6, mode="tension",
                                         location="bottom_loading_end")]),
                 "LOADING_END_ANOMALY_UNSUPPORTED"),
                ("geometry_false_string",
                 dict(loading_end_context=dict(
                     ctx, geometry_support="false")),
                 "LOADING_END_ANOMALY_UNSUPPORTED"),
                ("contact_false_string",
                 dict(loading_end_context=dict(
                     ctx, contact_force_concentration="false")),
                 "LOADING_END_ANOMALY_UNSUPPORTED")):
            with self.subTest(name=name):
                res = self._run_patched("loading_end_supported_01", patch)
                self.assertEqual(res["primary_status"],
                                 "INSUFFICIENT_EVIDENCE")
                self.assertEqual(res["diagnoses"][0]["code"], expected)
                self.assertFalse(res["physical_attribution_allowed"])
                self.assertFalse(res["diagnoses"][0]
                                 ["physical_attribution_allowed"])
        # explicit affirmative labels stay supported
        ok = self._run_patched("loading_end_supported_01")
        self.assertEqual(ok["primary_status"],
                         "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertTrue(ok["physical_attribution_allowed"])


class CC05R3BoundaryRegressionTests(unittest.TestCase):
    """CC05-R3: strict local observation states and post-peak event flags."""

    @staticmethod
    def _cases():
        from analysis import physical_diagnostics as pd
        return {c["case_id"]: c for c in pd.synthetic_diagnostic_cases()}

    def _run_patched(self, case_id, patch=None):
        import copy
        from analysis import physical_diagnostics as pd
        case = copy.deepcopy(self._cases()[case_id])
        if patch:
            case["input"].update(patch)
        return pd.run_diagnostics(case)

    def test_r3_local_deformation_missing_or_wrong_type_is_not_normal(self):
        base = self._cases()["loading_end_supported_01"]["input"][
            "loading_end_context"]
        for value, expected_status, expected_code in (
                (None, "INSUFFICIENT_EVIDENCE",
                 "MISSING_LOCAL_DEFORMATION_OBSERVATION"),
                ("omitted", "INSUFFICIENT_EVIDENCE",
                 "MISSING_LOCAL_DEFORMATION_OBSERVATION"),
                ("false", "DATA_ISSUE_SUSPECTED",
                 "INVALID_LOCAL_DEFORMATION_OBSERVATION"),
                ("true", "DATA_ISSUE_SUSPECTED",
                 "INVALID_LOCAL_DEFORMATION_OBSERVATION"),
                (0, "DATA_ISSUE_SUSPECTED",
                 "INVALID_LOCAL_DEFORMATION_OBSERVATION")):
            with self.subTest(value=value):
                ctx = dict(base, local_deformation_observed=value)
                if value == "omitted":
                    del ctx["local_deformation_observed"]
                res = self._run_patched(
                    "loading_end_supported_01",
                    dict(loading_end_context=ctx))
                self.assertEqual(res["primary_status"], expected_status)
                self.assertEqual(res["diagnoses"][0]["code"], expected_code)
                self.assertIs(res["physical_attribution_allowed"], False)
                self.assertIs(res["diagnoses"][0]
                              ["physical_attribution_allowed"], False)
                self.assertIn("initiation_location",
                              res["limited_indicators"])
        # explicit boolean False is a valid normal control
        normal = self._run_patched("cracks_control_01")
        self.assertEqual(normal["primary_status"], "NO_ANOMALY_DETECTED")
        self.assertIs(normal["physical_attribution_allowed"], True)
        # same-end positive and opposite-end rejection are unchanged
        positive = self._run_patched("loading_end_supported_01")
        self.assertEqual(positive["primary_status"],
                         "PHYSICAL_ANOMALY_SUSPECTED")
        self.assertTrue(positive["physical_attribution_allowed"])
        opposite = self._run_patched(
            "loading_end_supported_01",
            dict(crack_events=[dict(frame=6, mode="tension",
                                    location="bottom_loading_end")]))
        self.assertEqual(opposite["primary_status"], "INSUFFICIENT_EVIDENCE")
        self.assertIs(opposite["physical_attribution_allowed"], False)

    def test_r3_postpeak_location_limit_requires_strict_flag_and_events(self):
        from analysis import physical_diagnostics as pd
        event = {"frame": 6, "mode": "tension", "location": "top_end"}
        for flag in ("false", "true", 1, None, False):
            with self.subTest(flag=flag):
                res = self._run_patched(
                    "postpeak_anomaly_01",
                    dict(crack_events_available=flag,
                         crack_events=[event]))
                diag = res["diagnoses"][0]
                self.assertEqual(diag["code"],
                                 "POST_PEAK_SUDDEN_FAILURE_OBSERVED")
                self.assertEqual(res["primary_status"],
                                 "PHYSICAL_ANOMALY_SUSPECTED")
                self.assertIs(diag["location_interpretation_limited"], True)
                self.assertIn("initiation_location",
                              res["limited_indicators"])
                self.assertIn("post_peak_drop_fraction", diag)
        for bad_events in (None, [], ["not-a-mapping"]):
            with self.subTest(bad_events=bad_events):
                res = self._run_patched(
                    "postpeak_anomaly_01",
                    dict(crack_events_available=True,
                         crack_events=bad_events))
                self.assertEqual(res["diagnoses"][0]["code"],
                                 "POST_PEAK_SUDDEN_FAILURE_OBSERVED")
                self.assertIs(res["diagnoses"][0]
                              ["location_interpretation_limited"], True)
                self.assertIn("initiation_location",
                              res["limited_indicators"])
        valid = self._run_patched(
            "postpeak_anomaly_01",
            dict(crack_events_available=True, crack_events=[event]))
        self.assertEqual(valid["diagnoses"][0]["code"],
                         "POST_PEAK_SUDDEN_FAILURE_OBSERVED")
        self.assertIs(valid["diagnoses"][0]
                      ["location_interpretation_limited"], False)
        self.assertNotIn("initiation_location",
                         valid["limited_indicators"])
        # direct helper keeps the same strict rule
        direct = pd.diagnose_post_peak_fracture({
            "frames": [0, 1, 2], "force": [0.0, 100.0, 20.0],
            "force_unit": "kN",
            "drop_criterion": {"fraction": 0.2, "source": "declared"},
            "crack_events_available": "false",
            "crack_events": [event]})
        self.assertIs(direct["location_interpretation_limited"], True)


if __name__ == "__main__":
    unittest.main()
