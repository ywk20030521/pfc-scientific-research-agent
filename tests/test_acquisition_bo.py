from __future__ import annotations

import copy
import json
import sys
import tempfile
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
import run_pareto_benchmark  # noqa: E402
from pfc_calibration import pr0_audit  # noqa: E402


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


class BenchmarkSampleTests(unittest.TestCase):
    def test_numeric_target_order_and_distinct_limits(self) -> None:
        samples = _samples(12)[::-1]
        for module, indices in (
            (run_bo_benchmark, [0, 1, 3, 4, 6, 7, 9, 10]),
            (run_pareto_benchmark, [0, 2, 4, 6, 8, 10]),
        ):
            self.assertEqual(module._target_list([]), [])
            self.assertEqual(module._target_list(samples[:2]), samples[:2][::-1])
            self.assertEqual(
                [s.sample_id for s in module._target_list(samples)],
                ["s%d" % i for i in indices],
            )

    def test_near_duplicates_form_transitive_groups(self) -> None:
        samples = _samples(5)
        for sample, x in zip(samples, [0.0, 0.018, 0.009, 1.0, 1.0]):
            sample.features["x1"] = x
        report = pr0_audit.duplicate_groups(samples, ["x1"])
        self.assertEqual(report["groups"], [["s0", "s1", "s2"], ["s3", "s4"]])
        self.assertEqual(report["exact_duplicate_pairs"], 1)
        self.assertEqual(report["near_duplicate_pairs"], 2)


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


class LeakageIsolationTests(unittest.TestCase):
    """CC02: channel scale estimated only from outer-training OOF residuals."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.samples = run_bo_benchmark.t.load_samples()
        cls.groups = run_bo_benchmark._load_groups()
        cls.group_list = run_bo_benchmark.v2.group_indices(cls.samples, cls.groups)
        cls.seed = 42
        cls.train_idx, cls.test_idx = run_bo_benchmark.v2.split_groups(
            cls.group_list, 0.30, cls.seed)
        cls.train = [cls.samples[i] for i in cls.train_idx]
        cls.test = [cls.samples[i] for i in cls.test_idx]
        cls.model = fit_surrogate(
            cls.train, run_bo_benchmark.FEATURES, run_bo_benchmark.RESPONSES,
            data_boundary="REAL_PFC")
        cls.scale_info = run_bo_benchmark._rmse_scale_oof(
            cls.train, cls.groups, cls.seed)

    def _pool_for(self, target, samples=None):
        samples = samples if samples is not None else self.test
        target_group = self.groups[target.sample_id]
        seen, pool = set(), []
        for s in samples:
            if self.groups[s.sample_id] == target_group:
                continue
            feats = {f: float(s.features[f]) for f in run_bo_benchmark.FEATURES}
            key = run_bo_benchmark._feature_key(feats)
            if key in seen:
                continue
            seen.add(key)
            pool.append({
                "sample_id": s.sample_id,
                "features": feats,
                "responses": {r: float(s.responses[r])
                              for r in run_bo_benchmark.RESPONSES},
            })
        return pool

    def _run_case(self, pool, target_resp, scales, budget=3):
        oracle_map = {run_bo_benchmark._feature_key(p["features"]): p["responses"]
                      for p in pool}
        oracle = lambda feats, _m=oracle_map: _m[run_bo_benchmark._feature_key(feats)]  # noqa: E731
        return bo.run_bo(
            self.model, [p["features"] for p in pool], target_resp,
            oracle=oracle, budget=budget, channels=run_bo_benchmark.RESPONSES,
            scales=scales, acquisition="interval_conservative",
            kappa=run_bo_benchmark.KAPPA, batch_size=1, seed=self.seed,
            tolerance=run_bo_benchmark.TOLERANCE,
            oracle_label="OFFLINE_PSEUDO_ORACLE",
            oracle_is_pfc_verified=False, uncertainty_source="INTERVAL_BOUND")

    def test_outer_split_groups_disjoint(self) -> None:
        all_groups = {self.groups[s.sample_id] for s in self.samples}
        for seed in run_bo_benchmark.DEFAULT_SEEDS:
            tr, te = run_bo_benchmark.v2.split_groups(
                self.group_list, 0.30, seed)
            self.assertFalse(set(tr) & set(te))
            tr_g = {self.groups[self.samples[i].sample_id] for i in tr}
            te_g = {self.groups[self.samples[i].sample_id] for i in te}
            self.assertFalse(tr_g & te_g)
            self.assertEqual(tr_g | te_g, all_groups)
            self.assertEqual(len(tr) + len(te), len(self.samples))

    def test_inner_folds_are_group_disjoint_and_cover_outer_train(self) -> None:
        info = self.scale_info
        self.assertEqual(info["n_folds"], 5)
        self.assertFalse(info["uses_outer_test_responses"])
        train_groups = {self.groups[s.sample_id] for s in self.train}
        outer_test_groups = {self.groups[s.sample_id] for s in self.test}
        seen_groups, seen_ids = [], []
        for fold in info["folds"]:
            test_groups = set(fold["test_groups"])
            train_groups_fold = set(fold["train_groups"])
            self.assertFalse(test_groups & train_groups_fold)
            self.assertGreater(fold["n_test_samples"], 0)
            self.assertGreater(fold["n_train_samples"], 0)
            self.assertLess(fold["n_train_samples"], len(self.train))
            self.assertEqual(fold["n_test_samples"], len(fold["test_sample_ids"]))
            self.assertEqual(fold["n_test_groups"], len(fold["test_groups"]))
            for sid in fold["test_sample_ids"]:
                self.assertIn(self.groups[sid], test_groups)
            seen_groups.extend(fold["test_groups"])
            seen_ids.extend(fold["test_sample_ids"])
        self.assertEqual(len(seen_groups), len(set(seen_groups)))
        self.assertEqual(set(seen_groups), train_groups)
        self.assertFalse(set(seen_groups) & outer_test_groups)
        self.assertEqual(
            len({tuple(fold["train_groups"]) for fold in info["folds"]}),
            len(info["folds"]))

    def test_oof_predictions_cover_each_training_sample_once(self) -> None:
        info = self.scale_info
        cov = info["oof_coverage"]
        self.assertEqual(cov["n_outer_train_samples"], len(self.train))
        self.assertEqual(cov["n_oof_rows"], len(self.train))
        self.assertTrue(cov["each_sample_once"])
        for r in run_bo_benchmark.RESPONSES:
            self.assertEqual(cov["channels"][r], len(self.train))
        fold_ids = [sid for f in info["folds"] for sid in f["test_sample_ids"]]
        self.assertEqual(sorted(fold_ids),
                         sorted(s.sample_id for s in self.train))
        self.assertEqual(len(fold_ids), len(set(fold_ids)))

    def test_unqueried_candidate_response_does_not_change_scale_or_first_selection(self) -> None:
        target = run_bo_benchmark._target_list(self.test)[0]
        pool = self._pool_for(target)
        target_resp = {r: float(target.responses[r])
                       for r in run_bo_benchmark.RESPONSES}
        scales = self.scale_info["scales"]
        base = self._run_case(pool, target_resp, scales)
        queried = {run_bo_benchmark._feature_key(tr["features"])
                   for tr in base["history"]}
        first_key = run_bo_benchmark._feature_key(base["history"][0]["features"])
        unqueried = [i for i, p in enumerate(pool)
                     if run_bo_benchmark._feature_key(p["features"]) not in queried]
        self.assertTrue(unqueried, "pool needs an unqueried non-target candidate")
        idx = unqueried[-1]
        self.assertNotEqual(pool[idx]["sample_id"], target.sample_id)
        self.assertIn(pool[idx]["sample_id"],
                      {s.sample_id for s in self.test})
        perturbed_pool = [dict(p, responses=dict(p["responses"])) for p in pool]
        for r in run_bo_benchmark.RESPONSES:
            perturbed_pool[idx]["responses"][r] *= 2.0
        perturbed_info = run_bo_benchmark._rmse_scale_oof(
            self.train, self.groups, self.seed)
        self.assertEqual(perturbed_info["scales"], scales)
        after = self._run_case(perturbed_pool, target_resp,
                               perturbed_info["scales"])
        self.assertEqual(
            run_bo_benchmark._feature_key(after["history"][0]["features"]),
            first_key)
        self.assertEqual(after["history"][0]["features"],
                         base["history"][0]["features"])

    def test_seed_level_perturbation_leaves_scales_and_first_selections_unchanged(self) -> None:
        base_cases, base_skipped, base_scale = run_bo_benchmark._run_seed(
            self.samples, self.groups, self.seed, budget=3)
        target_ids = {s.sample_id
                      for s in run_bo_benchmark._target_list(self.test)}
        first_keys = set()
        for case in base_cases:
            for m in ("interval_conservative", "interval_optimistic"):
                first_keys.add(run_bo_benchmark._feature_key(
                    case["methods"][m]["trials"][0]["features"]))
        candidate = None
        for s in self.test:
            if s.sample_id in target_ids:
                continue
            key = tuple(round(float(s.features[f]), 10)
                        for f in run_bo_benchmark.FEATURES)
            if key in first_keys:
                continue
            candidate = s
            break
        self.assertIsNotNone(candidate)
        perturbed_samples = []
        for s in self.samples:
            if s.sample_id == candidate.sample_id:
                c = copy.deepcopy(s)
                c.responses = {r: float(v) * 2.0
                               for r, v in c.responses.items()}
                perturbed_samples.append(c)
            else:
                perturbed_samples.append(s)
        pert_cases, pert_skipped, pert_scale = run_bo_benchmark._run_seed(
            perturbed_samples, self.groups, self.seed, budget=3)
        self.assertEqual(pert_scale["scales"], base_scale["scales"])
        self.assertEqual(pert_scale["folds"], base_scale["folds"])
        self.assertEqual(pert_skipped, base_skipped)
        self.assertEqual(len(pert_cases), len(base_cases))
        for c0, c1 in zip(base_cases, pert_cases):
            self.assertEqual(c0["target_id"], c1["target_id"])
            for m in ("interval_conservative", "interval_optimistic"):
                self.assertEqual(c1["methods"][m]["trials"][0]["features"],
                                 c0["methods"][m]["trials"][0]["features"])

    def test_queried_response_is_observed_and_can_change_subsequent_selection(self) -> None:
        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        pool = [{"x1": float(i) / 10.0, "x2": float(j) / 10.0}
                for i in range(1, 10) for j in range(1, 10)]
        target = {"y": 1.5}
        oracle_base = lambda f: {"y": 2.0 * f["x1"] + f["x2"]}  # noqa: E731
        base = bo.run_bo(
            model, pool, target, oracle=oracle_base, budget=4,
            channels=["y"], acquisition="interval_conservative",
            tolerance=0.2, seed=7, oracle_label="OFFLINE_PSEUDO_ORACLE",
            uncertainty_source="INTERVAL_BOUND")
        first_feat = base["history"][0]["features"]
        oracle_hit = lambda f: ({"y": 1.5} if f == first_feat  # noqa: E731
                                else oracle_base(f))
        hit = bo.run_bo(
            model, pool, target, oracle=oracle_hit, budget=4,
            channels=["y"], acquisition="interval_conservative",
            tolerance=0.2, seed=7, oracle_label="OFFLINE_PSEUDO_ORACLE",
            uncertainty_source="INTERVAL_BOUND")
        oracle_far = lambda f: ({"y": 100.0} if f == first_feat  # noqa: E731
                                else oracle_base(f))
        far = bo.run_bo(
            model, pool, target, oracle=oracle_far, budget=4,
            channels=["y"], acquisition="interval_conservative",
            tolerance=0.2, seed=7, oracle_label="OFFLINE_PSEUDO_ORACLE",
            uncertainty_source="INTERVAL_BOUND")
        self.assertEqual(hit["history"][0]["features"], first_feat)
        self.assertEqual(far["history"][0]["features"], first_feat)
        self.assertEqual(hit["calls_used"], 1)
        self.assertTrue(hit["target_reached"])
        self.assertEqual(hit["stop_reason"], "target_reached")
        self.assertGreaterEqual(far["calls_used"], 2)
        self.assertNotEqual(far["history"][1]["features"], first_feat)
        self.assertNotEqual(hit["calls_used"], far["calls_used"])

    def test_fixed_seed_reproducibility(self) -> None:
        a = run_bo_benchmark._rmse_scale_oof(self.train, self.groups, self.seed)
        b = run_bo_benchmark._rmse_scale_oof(self.train, self.groups, self.seed)
        self.assertEqual(a["scales"], b["scales"])
        self.assertEqual(a["rmse_by_channel"], b["rmse_by_channel"])
        self.assertEqual(a["folds"], b["folds"])
        target = run_bo_benchmark._target_list(self.test)[0]
        pool = self._pool_for(target)
        target_resp = {r: float(target.responses[r])
                       for r in run_bo_benchmark.RESPONSES}
        r1 = self._run_case(pool, target_resp, a["scales"])
        r2 = self._run_case(pool, target_resp, b["scales"])
        self.assertEqual([tr["features"] for tr in r1["history"]],
                         [tr["features"] for tr in r2["history"]])
        self.assertEqual([tr["true_error"] for tr in r1["history"]],
                         [tr["true_error"] for tr in r2["history"]])

    def test_insufficient_training_groups_raises_explicit_reason(self) -> None:
        single_group = {s.sample_id: "g0" for s in self.train}
        with self.assertRaises(run_bo_benchmark.ScaleEstimationError) as ctx:
            run_bo_benchmark._rmse_scale_oof(
                self.train, single_group, self.seed)
        self.assertIn("insufficient_training_groups", str(ctx.exception))
        four = {s.sample_id: "g%d" % (i % 4)
                for i, s in enumerate(self.train)}
        with self.assertRaises(run_bo_benchmark.ScaleEstimationError) as ctx2:
            run_bo_benchmark._rmse_scale_oof(self.train, four, self.seed)
        self.assertIn("insufficient_training_groups", str(ctx2.exception))

    def test_abnormal_or_missing_training_response_raises_explicit_reason(self) -> None:
        bad = [copy.deepcopy(s) for s in self.train]
        bad[0].responses["E_GPa"] = float("nan")
        with self.assertRaises(run_bo_benchmark.ScaleEstimationError) as ctx:
            run_bo_benchmark._rmse_scale_oof(bad, self.groups, self.seed)
        self.assertIn("non_finite_training_response", str(ctx.exception))
        missing = [copy.deepcopy(s) for s in self.train]
        del missing[0].responses["E_GPa"]
        with self.assertRaises(run_bo_benchmark.ScaleEstimationError) as ctx2:
            run_bo_benchmark._rmse_scale_oof(missing, self.groups, self.seed)
        self.assertIn("missing_response", str(ctx2.exception))

    def test_unfittable_inner_fold_raises_explicit_reason(self) -> None:
        subset = self.train[:20]
        groups = {s.sample_id: "g%d" % (i % 5)
                  for i, s in enumerate(subset)}
        with self.assertRaises(run_bo_benchmark.ScaleEstimationError) as ctx:
            run_bo_benchmark._rmse_scale_oof(subset, groups, self.seed)
        self.assertIn("inner_fold_fit_failed", str(ctx.exception))


class CC03ProtocolTests(unittest.TestCase):
    """CC03: budget/targets, uniform first-hit stop, scoring and reachability."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.samples = run_bo_benchmark.t.load_samples()
        cls.groups = run_bo_benchmark._load_groups()

    @staticmethod
    def _method_entry(reached, calls_used, calls_to_reach, best, stop):
        return {"target_reached": reached, "calls_used": calls_used,
                "calls_to_reach_tolerance": calls_to_reach,
                "best_error": best, "stop_reason": stop}

    def test_non_default_budget_and_max_targets_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "probe.json"
            report = run_bo_benchmark.run(
                seeds=[42, 49, 61], budget=3, max_targets=2,
                out_path=str(out))
            saved = json.loads(out.read_text(encoding="utf-8"))
        cases = report["results"]["cases"]
        self.assertLessEqual(len(cases), 6)
        self.assertEqual(len(cases), 6)
        self.assertEqual(saved["protocol"]["n_cases"], 6)
        self.assertEqual(saved["protocol"]["budget"], 3)
        self.assertEqual(saved["protocol"]["max_targets_per_seed"], 2)
        per_seed = {}
        for case in cases:
            per_seed[case["seed"]] = per_seed.get(case["seed"], 0) + 1
            for m in ("random", "lhs", "interval_conservative",
                      "interval_optimistic"):
                entry = case["methods"][m]
                self.assertLessEqual(entry["calls_used"], 3)
                self.assertIn(entry["stop_reason"],
                              ("target_reached", "budget_exhausted",
                               "no_candidates", "no_in_domain_candidates"))
                self.assertIn("first_selection", entry)
                self.assertIsNotNone(entry["first_selection"])
                self.assertEqual(len(entry["selected_sample_ids"]),
                                 entry["calls_used"])
                self.assertEqual(len(entry["steps"]), entry["calls_used"])
                if entry["target_reached"]:
                    self.assertEqual(entry["stop_reason"], "target_reached")
                    self.assertEqual(entry["calls_to_reach_tolerance"],
                                     entry["calls_used"])
                else:
                    self.assertIsNone(entry["calls_to_reach_tolerance"])
        self.assertEqual(per_seed, {42: 2, 49: 2, 61: 2})
        # censoring score uses runtime budget + 1 = 4
        for m, block in report["results"]["per_method"].items():
            expected_score = [
                (c["methods"][m]["calls_to_reach_tolerance"]
                 if c["methods"][m]["calls_to_reach_tolerance"] is not None
                 else 4)
                for c in cases]
            self.assertEqual(block["per_case_calls_to_reach"], expected_score)
            self.assertEqual(
                block["mean_calls_to_reach_tolerance_censored"],
                round(sum(expected_score) / len(expected_score), 4))
        # independent recomputation of summary from per-case table
        for m, block in report["results"]["per_method"].items():
            hits = sum(1 for c in cases
                       if c["methods"][m]["target_reached"])
            used = [c["methods"][m]["calls_used"] for c in cases]
            best = [c["methods"][m]["best_error"] for c in cases
                    if c["methods"][m]["best_error"] is not None]
            self.assertEqual(block["hits"], hits)
            self.assertEqual(block["mean_calls_used"],
                             round(sum(used) / len(used), 4))
            self.assertEqual(block["mean_best_error"],
                             round(sum(best) / len(best), 6))

    def test_default_target_count_and_protocol_matches_actual(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "seed42.json"
            report = run_bo_benchmark.run(
                seeds=[42], budget=10, max_targets=8, out_path=str(out))
        self.assertEqual(len(report["results"]["cases"]), 8)
        self.assertEqual(report["protocol"]["max_targets_per_seed"], 8)
        self.assertEqual(report["protocol"]["n_cases"], 8)
        self.assertEqual(report["protocol"]["budget"], 10)
        self.assertIn("benchmark_protocol_version", report)
        self.assertNotEqual(report["benchmark_protocol_version"], "")
        for case in report["results"]["cases"]:
            for m in ("random", "lhs", "interval_conservative",
                      "interval_optimistic"):
                self.assertLessEqual(case["methods"][m]["calls_used"], 10)

    def test_target_list_respects_runtime_limit(self) -> None:
        samples = _samples(12)[::-1]
        self.assertEqual(len(run_bo_benchmark._target_list(samples, 2)), 2)
        self.assertEqual(
            [s.sample_id for s in run_bo_benchmark._target_list(samples, 2)],
            ["s0", "s6"])
        self.assertEqual(
            [s.sample_id for s in run_bo_benchmark._target_list(samples)],
            ["s0", "s1", "s3", "s4", "s6", "s7", "s9", "s10"])

    def test_summarize_uses_runtime_budget_and_derived_stats(self) -> None:
        cases = [{"methods": {
            "random": self._method_entry(False, 3, None, 5.0,
                                         "budget_exhausted"),
            "lhs": self._method_entry(False, 3, None, 6.0,
                                      "budget_exhausted"),
            "interval_conservative": self._method_entry(True, 1, 1, 0.4,
                                                        "target_reached"),
            "interval_optimistic": self._method_entry(False, 3, None, 2.0,
                                                      "budget_exhausted"),
        }}]
        s = run_bo_benchmark._summarize(cases, budget=3)
        self.assertEqual(s["random"]["per_case_calls_to_reach"], [4])
        self.assertEqual(
            s["random"]["mean_calls_to_reach_tolerance_censored"], 4.0)
        self.assertEqual(s["random"]["mean_calls_used"], 3.0)
        self.assertEqual(s["random"]["hits"], 0)
        self.assertEqual(s["random"]["stop_reason_counts"],
                         {"budget_exhausted": 1})
        self.assertEqual(
            s["interval_conservative"]["per_case_calls_to_reach"], [1])
        self.assertEqual(s["interval_conservative"]["hits"], 1)
        self.assertEqual(
            s["interval_conservative"]["eta_vs_random"]["value"], 0.25)

    def test_first_hit_stops_trajectory_and_records_steps(self) -> None:
        pool = [
            {"sample_id": "a", "features": {"x": 0.0},
             "responses": {"y": 0.0}},
            {"sample_id": "b", "features": {"x": 1.0},
             "responses": {"y": 10.0}},
            {"sample_id": "c", "features": {"x": 2.0},
             "responses": {"y": 20.0}},
        ]
        res = run_bo_benchmark._trajectory_from_order(
            [0, 1, 2], pool, {"y": 0.0}, {"y": 1.0}, budget=3,
            tolerance=1.0, channels=["y"])
        self.assertEqual(res["calls_used"], 1)
        self.assertEqual(len(res["errors"]), 1)
        self.assertTrue(res["target_reached"])
        self.assertEqual(res["calls_to_reach_tolerance"], 1)
        self.assertEqual(res["stop_reason"], "target_reached")
        self.assertEqual(res["first_selection"]["sample_id"], "a")
        self.assertEqual(res["selected_sample_ids"], ["a"])
        self.assertEqual(len(res["steps"]), 1)

    def test_budget_exhausted_and_candidate_exhaustion_distinguished(self) -> None:
        pool = [
            {"sample_id": "a", "features": {"x": 0.0},
             "responses": {"y": 5.0}},
            {"sample_id": "b", "features": {"x": 1.0},
             "responses": {"y": 6.0}},
            {"sample_id": "c", "features": {"x": 2.0},
             "responses": {"y": 7.0}},
        ]
        short = run_bo_benchmark._trajectory_from_order(
            [0, 1], pool, {"y": 0.0}, {"y": 1.0}, budget=5, tolerance=0.5,
            channels=["y"])
        self.assertEqual(short["calls_used"], 2)
        self.assertFalse(short["target_reached"])
        self.assertEqual(short["stop_reason"], "no_candidates")
        full = run_bo_benchmark._trajectory_from_order(
            [0, 1], pool, {"y": 0.0}, {"y": 1.0}, budget=2, tolerance=0.5,
            channels=["y"])
        self.assertEqual(full["calls_used"], 2)
        self.assertEqual(full["stop_reason"], "budget_exhausted")

        samples = _samples()
        model = fit_surrogate(samples, ["x1", "x2"], ["y"])
        candidates = [{"x1": 0.2, "x2": 0.2}, {"x1": 0.8, "x2": 0.8}]
        common = dict(
            model=model, candidates=candidates, targets={"y": 100.0},
            oracle=lambda f: {"y": 0.0}, budget=5, channels=["y"],
            acquisition="interval_conservative", tolerance=1e-9, seed=7,
            oracle_label="OFFLINE_PSEUDO_ORACLE",
            uncertainty_source="INTERVAL_BOUND")
        no_cand = bo.run_bo(**common)
        self.assertEqual(no_cand["calls_used"], 2)
        self.assertEqual(no_cand["stop_reason"], "no_candidates")
        exhausted = bo.run_bo(**dict(common, budget=2))
        self.assertEqual(exhausted["calls_used"], 2)
        self.assertEqual(exhausted["stop_reason"], "budget_exhausted")

    def test_full_pool_unsolvable_and_zero_denominator_reachability(self) -> None:
        pool = [
            {"sample_id": "a", "features": {"x": 0.0},
             "responses": {"y": 5.0}},
            {"sample_id": "b", "features": {"x": 1.0},
             "responses": {"y": 6.0}},
        ]
        audit = run_bo_benchmark._exhaustive_pool_audit(
            pool, {"y": 0.0}, {"y": 1.0}, tolerance=0.5, channels=["y"])
        self.assertEqual(audit["n_candidates"], 2)
        self.assertEqual(audit["n_within_tolerance"], 0)
        self.assertFalse(audit["reachable"])
        self.assertEqual(audit["min_error"], 5.0)
        self.assertTrue(audit["used_for_selection"] is False)

        reachable = run_bo_benchmark._exhaustive_pool_audit(
            pool + [{"sample_id": "c", "features": {"x": 2.0},
                     "responses": {"y": 0.2}}],
            {"y": 0.0}, {"y": 1.0}, tolerance=0.5, channels=["y"])
        self.assertEqual(reachable["n_within_tolerance"], 1)
        self.assertTrue(reachable["reachable"])
        self.assertEqual(reachable["within_tolerance_sample_ids"], ["c"])

        cases = [{"reachability": {"reachable": False},
                  "methods": {"random": {"target_reached": False}}}]
        r = run_bo_benchmark._reachability_summary(cases, budget=3)
        self.assertEqual(r["evaluated_targets"], 1)
        self.assertEqual(r["reachable_targets"], 0)
        self.assertEqual(r["reach_rate"], 0.0)
        block = r["per_method"]["random"]
        self.assertIsNone(block["reachable_target_hit_rate"])
        self.assertIn("no_reachable_targets",
                      block["reachable_target_hit_rate_denominator_zero_reason"])
        empty = run_bo_benchmark._reachability_summary([], budget=3)
        self.assertIsNone(empty["reach_rate"])
        self.assertIn("no_evaluated_targets",
                      empty["reach_rate_denominator_zero_reason"])

        mix = [
            {"reachability": {"reachable": True},
             "methods": {"random": {"target_reached": True},
                         "lhs": {"target_reached": False}}},
            {"reachability": {"reachable": True},
             "methods": {"random": {"target_reached": False},
                         "lhs": {"target_reached": True}}},
            {"reachability": {"reachable": False},
             "methods": {"random": {"target_reached": False},
                         "lhs": {"target_reached": False}}},
        ]
        m = run_bo_benchmark._reachability_summary(mix, budget=3)
        self.assertEqual(m["reachable_targets"], 2)
        self.assertAlmostEqual(m["reach_rate"], 0.666667, places=6)
        rb = m["per_method"]["random"]
        self.assertEqual(rb["hits"], 1)
        self.assertEqual(rb["hits_on_reachable_targets"], 1)
        self.assertEqual(rb["hits_on_unreachable_targets"], 0)
        self.assertAlmostEqual(rb["reachable_target_hit_rate"], 0.5)

    def test_domain_filter_disclosed_and_common_pool_reported(self) -> None:
        cases, skipped, _ = run_bo_benchmark._run_seed(
            self.samples, self.groups, 42, budget=3, max_targets=1)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(cases), 1)
        case = cases[0]
        audit = case["domain_audit"]
        self.assertEqual(audit["domain_status_counts"]["HIGH_EXTRAPOLATION"], 2)
        excluded = audit["method_pool_filters"]["interval_conservative"][
            "excluded_sample_ids"]
        self.assertEqual(excluded, ["s27", "s29"])
        self.assertEqual(
            audit["method_pool_filters"]["random"]["excluded_count"], 0)
        self.assertEqual(
            audit["method_pool_filters"]["lhs"]["excluded_count"], 0)
        common = case["common_pool"]
        self.assertEqual(common["pool_size"], case["pool_size"] - 2)
        self.assertEqual(set(common["methods"].keys()),
                         {"random", "lhs", "interval_conservative",
                          "interval_optimistic"})
        self.assertEqual(len(audit["common_comparable_pool"]["excluded_sample_ids"]),
                         2)
        # BO never selects HIGH_EXTRAPOLATION candidates; common pool matches
        bo_ids = set(case["methods"]["interval_conservative"]
                     ["selected_sample_ids"])
        self.assertFalse(bo_ids & set(excluded))
        for m, entry in common["methods"].items():
            self.assertTrue(set(entry["selected_sample_ids"])
                            <= set(common["pool_sample_ids"]))
        self.assertTrue(set(case["methods"]["random"]["selected_sample_ids"])
                        <= set(case["pool_sample_ids"]))
        self.assertEqual(case["reachability"]["n_candidates"],
                         case["pool_size"])
        self.assertTrue(case["reachability"]["used_for_selection"] is False)
        self.assertEqual(common["reachability"]["n_candidates"],
                         common["pool_size"])

    def test_run_without_out_path_refuses_to_overwrite_history(self) -> None:
        import unittest.mock as mock
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td)
            history = fake / ("bo_benchmark_%s.json"
                              % run_bo_benchmark.DEFAULT_DATE)
            history.write_text("{\"sentinel\": true}\n", encoding="utf-8")
            before = history.read_bytes()
            with mock.patch.object(run_bo_benchmark, "OUTDIR", str(fake)):
                with self.assertRaises(FileExistsError):
                    run_bo_benchmark.run(seeds=[42], budget=1, max_targets=1)
            self.assertEqual(history.read_bytes(), before)


class CC03R1BoundaryTests(unittest.TestCase):
    """CC03-R1: unrounded tolerance judgement, ratio of means, param bounds."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.samples = run_bo_benchmark.t.load_samples()
        cls.groups = run_bo_benchmark._load_groups()
        F, R = run_bo_benchmark.FEATURES, run_bo_benchmark.RESPONSES
        tr, te = run_bo_benchmark.v2.split_groups(
            run_bo_benchmark.v2.group_indices(cls.samples, cls.groups),
            0.30, 42)
        cls.model = fit_surrogate([cls.samples[i] for i in tr], F, R,
                                  data_boundary="REAL_PFC")
        cls.test = [cls.samples[i] for i in te]
        cls.pool = [
            {"features": {f: s.features[f] for f in F},
             "sample_id": s.sample_id}
            for s in cls.test
            if run_bo_benchmark._domain_status(
                cls.model, {f: s.features[f] for f in F})
            != "HIGH_EXTRAPOLATION"][:3]
        cls.target = {r: 0.0 for r in R}
        cls.scales = {r: 1.0 for r in R}

    def _set_pool_responses(self, values) -> None:
        for p, value in zip(self.pool, values):
            p["responses"] = {r: value for r in run_bo_benchmark.RESPONSES}

    def test_tolerance_boundary_judged_on_unrounded_error(self) -> None:
        for x in (0.999999999, 1.0, 1.000000001, 1.00000001):
            self._set_pool_responses([x] * len(self.pool))
            results = run_bo_benchmark._evaluate_methods(
                self.pool, self.model, self.target, self.scales,
                42, self.test[-1], 3)
            reach = run_bo_benchmark._exhaustive_pool_audit(
                self.pool, self.target, self.scales)
            expected = x <= 1.0
            self.assertEqual(reach["reachable"], expected, x)
            self.assertEqual(len(results), 4)
            for m, entry in results.items():
                self.assertEqual(entry["target_reached"], expected, (x, m))
                self.assertEqual(entry["calls_used"],
                                 1 if expected else 3, (x, m))
                self.assertEqual(
                    [t["reached_tolerance"] for t in entry["steps"]],
                    [expected] * len(entry["steps"]), (x, m))
            if x == 1.000000001:
                # display rounds to 1.0, but judgement must stay unreached
                self.assertEqual(reach["min_error"], 1.0)
                for m in ("interval_conservative", "interval_optimistic"):
                    step = results[m]["steps"][0]
                    self.assertEqual(step["error"], 1.0, m)
                    self.assertFalse(step["reached_tolerance"], m)

    def test_first_step_above_second_step_exact_hit(self) -> None:
        pool = [
            {"sample_id": "a", "features": {"x": 0.0},
             "responses": {"y": 1.000000001}},
            {"sample_id": "b", "features": {"x": 1.0},
             "responses": {"y": 1.0}},
            {"sample_id": "c", "features": {"x": 2.0},
             "responses": {"y": 1.00000001}},
        ]
        res = run_bo_benchmark._trajectory_from_order(
            [0, 1, 2], pool, {"y": 0.0}, {"y": 1.0}, budget=3,
            tolerance=1.0, channels=["y"])
        self.assertEqual(res["selected_sample_ids"], ["a", "b"])
        self.assertEqual(res["calls_used"], 2)
        self.assertEqual([t["reached_tolerance"] for t in res["steps"]],
                         [False, True])
        self.assertEqual(res["steps"][0]["error"], 1.0)
        self.assertTrue(res["target_reached"])
        self.assertEqual(res["calls_to_reach_tolerance"], 2)
        self.assertEqual(res["stop_reason"], "target_reached")

        # BO: order is feature-driven, so determine it with all-above
        # responses, then set first above and second exactly on tolerance
        self._set_pool_responses([1.000000001] * len(self.pool))
        probe = run_bo_benchmark._evaluate_methods(
            self.pool, self.model, self.target, self.scales,
            42, self.test[-1], 3)
        for m in ("interval_conservative", "interval_optimistic"):
            order = probe[m]["selected_sample_ids"]
            self.assertEqual(len(order), 3, m)
            by_id = {p["sample_id"]: p for p in self.pool}
            by_id[order[0]]["responses"] = {
                r: 1.000000001 for r in run_bo_benchmark.RESPONSES}
            by_id[order[1]]["responses"] = {
                r: 1.0 for r in run_bo_benchmark.RESPONSES}
            by_id[order[2]]["responses"] = {
                r: 1.00000001 for r in run_bo_benchmark.RESPONSES}
            entry = run_bo_benchmark._evaluate_methods(
                self.pool, self.model, self.target, self.scales,
                42, self.test[-1], 3)[m]
            self.assertEqual(entry["selected_sample_ids"],
                             [order[0], order[1]], m)
            self.assertEqual(entry["calls_used"], 2, m)
            self.assertEqual(
                [t["reached_tolerance"] for t in entry["steps"]],
                [False, True], m)
            self.assertTrue(entry["target_reached"], m)
            self.assertEqual(entry["calls_to_reach_tolerance"], 2, m)
            self.assertEqual(entry["stop_reason"], "target_reached", m)

    def test_ratio_of_means_uses_raw_censored_scores(self) -> None:
        def entry(reached, calls_used, ctr):
            return {"target_reached": reached, "calls_used": calls_used,
                    "calls_to_reach_tolerance": ctr, "best_error": 0.5,
                    "stop_reason": ("target_reached" if reached
                                    else "budget_exhausted")}
        cases = [
            {"methods": {"random": entry(True, 1, 1),
                         "lhs": entry(True, 1, 1),
                         "interval_conservative": entry(True, 1, 1)}},
            {"methods": {"random": entry(False, 10, None),
                         "lhs": entry(True, 1, 1),
                         "interval_conservative": entry(True, 1, 1)}},
            {"methods": {"random": entry(False, 10, None),
                         "lhs": entry(False, 10, None),
                         "interval_conservative": entry(False, 10, None)}},
        ]
        s = run_bo_benchmark._summarize(cases, budget=10)
        # random censored scores [1, 11, 11] sum 23; lhs [1, 1, 11] sum 13
        self.assertEqual(s["lhs"]["eta_ratio_of_means"], round(13 / 23, 6))
        self.assertEqual(s["lhs"]["speedup_ratio_of_means"],
                         round(23 / 13, 6))
        self.assertEqual(
            s["lhs"]["eta_vs_random"]["value"],
            round((1.0 + 1.0 / 11.0 + 1.0) / 3.0, 6))
        self.assertNotEqual(s["lhs"]["eta_vs_random"]["value"],
                            s["lhs"]["eta_ratio_of_means"])
        self.assertEqual(s["interval_conservative"]
                         ["eta_ratio_of_means"], round(13 / 23, 6))

    def test_max_targets_zero_reports_parameter_error(self) -> None:
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "zero.json"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = run_bo_benchmark.main(
                    ["--max-targets", "0", "--out", str(out)])
            self.assertEqual(code, 2)
            self.assertIn("PARAMETER_ERROR", err.getvalue())
            self.assertFalse(out.exists())
            for bad in (0, -1):
                with self.assertRaises(ValueError):
                    run_bo_benchmark.run(seeds=[42], max_targets=bad,
                                         out_path=str(out))
            self.assertFalse(out.exists())
        self.assertEqual(
            len(run_bo_benchmark._target_list(_samples(12)[::-1], 1)), 1)


if __name__ == "__main__":
    unittest.main()
