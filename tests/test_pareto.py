from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pfc-calibration-validation"
sys.path.insert(0, str(SKILL / "scripts"))

from pfc_calibration import pareto as pt  # noqa: E402
from pfc_calibration.surrogate import TrainingSample, fit_surrogate  # noqa: E402


def _samples(n: int = 60) -> list[TrainingSample]:
    out = []
    for i in range(n):
        x1 = float(i) / (n - 1)
        x2 = float((i * 7) % n) / (n - 1)
        y1 = 2.0 * x1
        y2 = 0.5 * x2 + 0.3 * x1
        out.append(TrainingSample(
            "s%d" % i, {"x1": x1, "x2": x2}, {"a": y1, "b": y2},
            data_boundary="SYNTHETIC"))
    return out


class DominanceTests(unittest.TestCase):
    def test_dominance_minimization(self) -> None:
        self.assertTrue(pt.dominates([1.0, 2.0], [2.0, 2.0]))
        self.assertTrue(pt.dominates([1.0, 1.0], [2.0, 3.0]))
        self.assertFalse(pt.dominates([1.0, 2.0], [1.0, 2.0]))  # equal
        self.assertFalse(pt.dominates([2.0, 1.0], [1.0, 2.0]))  # crossing

    def test_nondominated_sort_fronts(self) -> None:
        objs = [[1.0, 5.0], [2.0, 3.0], [4.0, 1.0], [5.0, 5.0], [0.5, 6.0]]
        fronts = pt.nondominated_sort(objs)
        self.assertEqual(fronts[0], [0, 1, 2, 4])  # all nondominated
        self.assertEqual(fronts[1], [3])           # dominated by everything

    def test_crowding_distance_boundaries_are_inf(self) -> None:
        front = [[0.0, 1.0], [0.5, 0.5], [1.0, 0.0]]
        d = pt.crowding_distance(front)
        self.assertEqual(d[0], math.inf)
        self.assertEqual(d[2], math.inf)
        self.assertTrue(math.isfinite(d[1]))


class HypervolumeTests(unittest.TestCase):
    def test_2d_exact_known_value(self) -> None:
        # rectangles [1,3]x[1,3] and [2,3]x[0,3] w.r.t. ref (3,3)
        hv = pt.hypervolume([[1.0, 1.0], [2.0, 0.0]], [3.0, 3.0])
        # union: staircase front (1,1),(2,0): area = (2-1)*(3-1) + (3-2)*(3-0)
        self.assertAlmostEqual(hv, 1 * 2 + 1 * 3, places=9)

    def test_2d_point_outside_ref_ignored(self) -> None:
        hv = pt.hypervolume([[4.0, 1.0], [1.0, 1.0]], [3.0, 3.0])
        self.assertAlmostEqual(hv, (3 - 1) * (3 - 1), places=9)

    def test_3d_matches_manual_computation(self) -> None:
        pts = [[1.0, 1.0, 1.0], [2.0, 2.0, 0.5]]
        ref = [3.0, 3.0, 3.0]
        hv = pt.hypervolume(pts, ref)
        # box1: 2*2*2=8; box2: 1*1*2.5=2.5; overlap: x[2,3]y[2,3]z[1,3] -> 1*1*2=2
        self.assertAlmostEqual(hv, 8 + 2.5 - 2, places=9)

    def test_recomputation_identical_and_monotone_archive(self) -> None:
        pts = [[1.0, 2.0], [2.0, 1.0], [1.5, 1.5]]
        hv1 = pt.hypervolume(pts, [4.0, 4.0])
        hv2 = pt.hypervolume(list(reversed(pts)), [4.0, 4.0])
        self.assertEqual(hv1, hv2)
        archive = pt.NondominatedArchive()
        curve = []
        for p in pts:
            archive.add({"x": p[0]}, p)
            curve.append(pt.hypervolume(archive.objectives(), [4.0, 4.0]))
        self.assertTrue(all(curve[i] <= curve[i + 1] + 1e-12
                            for i in range(len(curve) - 1)))

    def test_reference_point_digest_stable(self) -> None:
        d1 = pt.reference_point_digest([1.5, 1.5, 1.5], ["a", "b", "c"],
                                       {"a": 0.5})
        d2 = pt.reference_point_digest([1.5, 1.5, 1.5], ["a", "b", "c"],
                                       {"a": 0.5})
        d3 = pt.reference_point_digest([2.0, 1.5, 1.5], ["a", "b", "c"],
                                       {"a": 0.5})
        self.assertEqual(d1, d2)
        self.assertNotEqual(d1, d3)


class ArchiveTests(unittest.TestCase):
    def test_archive_keeps_historical_nondominated(self) -> None:
        archive = pt.NondominatedArchive()
        r1 = archive.add({"x": 1.0}, [1.0, 2.0])
        r2 = archive.add({"x": 2.0}, [2.0, 1.0])
        self.assertTrue(r1["accepted"] and r2["accepted"])
        # dominated newcomer must not remove anything
        r3 = archive.add({"x": 3.0}, [3.0, 3.0])
        self.assertFalse(r3["accepted"])
        self.assertEqual(len(archive), 2)
        # dominating newcomer removes exactly the dominated members
        r4 = archive.add({"x": 0.0}, [0.5, 0.5])
        self.assertTrue(r4["accepted"])
        self.assertEqual(r4["removed_dominated"], 2)
        self.assertEqual(len(archive), 1)

    def test_duplicate_candidate_not_double_counted(self) -> None:
        archive = pt.NondominatedArchive()
        archive.add({"x": 1.0}, [1.0, 1.0])
        dup = archive.add({"x": 1.0}, [1.0, 1.0])
        self.assertFalse(dup["accepted"])
        self.assertEqual(dup["reason"], "duplicate_candidate")


class FeasibilityTests(unittest.TestCase):
    def test_hard_constraint_separated_from_soft_objectives(self) -> None:
        # tiny overall weighted error but violating hard E cap -> infeasible
        errors = {"a": 0.004, "b": 0.004}
        feas = pt.evaluate_feasibility(errors, hard_channel_caps={"a": 0.003})
        self.assertFalse(feas["feasible"])
        self.assertEqual(feas["label"], "INFEASIBLE_HARD_CONSTRAINT")
        self.assertEqual(feas["violations"][0]["channel"], "a")
        # a small weighted total score would have hidden this violation
        soft_sum = errors["a"] + errors["b"]
        self.assertLess(soft_sum, 0.01)

    def test_extra_constraints_reported(self) -> None:
        feas = pt.evaluate_feasibility(
            {"a": 0.1}, hard_channel_caps=None,
            extra_constraints=lambda f: ["my_rule_violated"],
            features={"x": 1.0})
        self.assertFalse(feas["feasible"])
        self.assertEqual(feas["violations"][0]["type"], "EXTRA_CONSTRAINT")


class ParetoSearchTests(unittest.TestCase):
    def _run(self, seed: int = 42) -> dict:
        model = fit_surrogate(_samples(), ["x1", "x2"], ["a", "b"])
        return pt.run_pareto_search(
            model,
            bounds={"x1": [0.0, 1.0], "x2": [0.0, 1.0]},
            targets={"a": 1.4, "b": 0.6},
            channels=["a", "b"],
            scales={"a": 1.0, "b": 1.0},
            ref_point=[1.5, 1.5],
            seed=seed, pop_size=16, n_gen=6, n_new_per_gen=6)

    def test_front_all_nondominated_and_labels(self) -> None:
        report = self._run()
        objs = report["front_objectives"]
        self.assertGreater(len(objs), 0)
        for i in range(len(objs)):
            for j in range(len(objs)):
                if i != j:
                    self.assertFalse(pt.dominates(objs[i], objs[j]))
        self.assertTrue(report["hypervolume_monotone_non_decreasing"])
        self.assertEqual(report["final_hypervolume"],
                         pt.hypervolume(objs, report["reference_point"]))
        for member in report["front_details"]:
            self.assertEqual(member["honesty"]["data_status"],
                             "SURROGATE_PREDICTED")
            self.assertFalse(member["honesty"]["is_calibration_result"])
            self.assertEqual(member["honesty"]["verification_status"], "NOT_RUN")

    def test_fixed_reference_point_reproducible(self) -> None:
        r1 = self._run(seed=42)
        r2 = self._run(seed=42)
        self.assertEqual(r1["final_hypervolume"], r2["final_hypervolume"])
        self.assertEqual(r1["hypervolume_curve"], r2["hypervolume_curve"])
        self.assertEqual(r1["reference_point_digest"],
                         r2["reference_point_digest"])

    def test_hard_constraint_excludes_infeasible_from_front(self) -> None:
        model = fit_surrogate(_samples(), ["x1", "x2"], ["a", "b"])
        report = pt.run_pareto_search(
            model, bounds={"x1": [0.0, 1.0], "x2": [0.0, 1.0]},
            targets={"a": 1.4, "b": 0.6}, channels=["a", "b"],
            scales={"a": 1.0, "b": 1.0}, ref_point=[1.5, 1.5],
            hard_channel_caps={"a": 0.05},
            seed=7, pop_size=20, n_gen=6, n_new_per_gen=8)
        for member in report["front_details"]:
            errs = dict(zip(report["channels"], member["objectives"]))
            self.assertLessEqual(errs["a"], 0.05 + 1e-9)
        self.assertGreater(report["n_infeasible"], 0)
        self.assertTrue(all(r["hard_constraint_label"] == "INFEASIBLE_HARD_CONSTRAINT"
                            for r in report["infeasible_examples"]
                            if r["violations"]))

    def test_identifiability_components_not_a_single_score(self) -> None:
        comps = pt.identifiability_components(
            local_min_singular_values=[0.9, 0.05],
            effective_ranks=[1],
            local_effective_dofs=[4],
            solution_spread={"pb_E": [0.1, 0.9]},
            model_disagreement={"status": "CONSISTENT_RANGES"})
        self.assertIn("component_1_local_singular_values", comps)
        self.assertIn("component_5_independent_condition_stability", comps)
        self.assertEqual(comps["component_5_independent_condition_stability"]["status"],
                         "NOT_RUN")
        self.assertEqual(comps["summary_score_policy"],
                         "DISPLAY_ONLY_NOT_FOR_DECISIONS")


class BenchmarkChecksTests(unittest.TestCase):
    def test_pareto_benchmark_math_checks_pass(self) -> None:
        import run_pareto_benchmark as rpb  # noqa: E402
        checks = rpb._math_checks()
        self.assertTrue(checks["dominance_correct"])
        self.assertTrue(checks["hypervolume_2d_ok"])
        self.assertTrue(checks["hypervolume_3d_ok"])
        self.assertTrue(checks["hypervolume_recomputation_identical"])
        self.assertTrue(checks["archive_keeps_dominated_newcomer_out"])
        self.assertTrue(checks["archive_size_preserved_until_dominated"])
        self.assertTrue(checks["archive_removal_only_by_domination"])
        self.assertTrue(checks["hard_constraint_separated"])
        self.assertTrue(checks["crowding_boundary_inf"])
        self.assertTrue(checks["reference_point_digest_stable"])

    def test_preregistered_constants_are_stable(self) -> None:
        import run_pareto_benchmark as rpb  # noqa: E402
        self.assertEqual(rpb.REF_POINT, [1.0, 1.0, 1.0])
        self.assertEqual(rpb.HARD_CHANNEL_CAPS, {"E_GPa": 0.5})
        self.assertEqual(
            rpb.REF_DIGEST,
            pt.reference_point_digest(rpb.REF_POINT, rpb.RESPONSES,
                                      rpb.HARD_CHANNEL_CAPS))


if __name__ == "__main__":
    unittest.main()
