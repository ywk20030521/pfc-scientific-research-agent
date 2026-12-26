#!/usr/bin/env python3
"""CV-PR4 offline acquisition / Bayesian-optimisation benchmark.

Protocol (explicitly OFFLINE_PSEUDO_ORACLE):
  - group-aware 70/30 split of PFC300 (same group_id protocol as CV-PR2);
  - the forward surrogate is fitted on the training rows only;
  - the channel scale used to weight the objective error is estimated ONLY
    from the outer-training split: inner group-aware 5-fold CV refits the
    surrogate per fold and aggregates out-of-fold RMSE per response channel
    (each training row contributes exactly one OOF residual); held-out test
    responses never enter the scale;
  - each pseudo-oracle target is a held-out PFC300 row; its whole near-duplicate
    group is excluded from the candidate pool;
  - candidate pool = other held-out parameter vectors; calling the pseudo
    oracle returns their already-measured PFC300 responses;
  - the surrogate's uncertainty is a residual/leverage INTERVAL bound, not a
    calibrated probabilistic predictive distribution; therefore the R2
    acquisition applicability guard forbids EI/PI/UCB on it and the benchmark
    uses interval_conservative / interval_optimistic interval strategies;
  - random and discrete-LHS baselines use the same pool, budget, tolerance,
    stopping rule and seeds;
  - eta (calls(method)/calls(random), lower better) and speedup
    (calls(random)/calls(method), higher better) are both reported.

Offline efficiency is labelled OFFLINE_PSEUDO_ORACLE_EFFICIENCY. Real PFC call
efficiency remains REAL_PFC_CALL_EFFICIENCY=NOT_RUN until CV-PR6 closes the
loop. No real PFC execution is performed by this script.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
from typing import Any, Dict, List, Optional, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402
import train_surrogate_v2 as v2  # noqa: E402
from pfc_calibration import acquisition as acq  # noqa: E402
from pfc_calibration import bo  # noqa: E402
from pfc_calibration.surrogate import fit_surrogate  # noqa: E402

OUTDIR = os.path.join(t.ROOT, "assets", "reports")
META = v2.META
DEFAULT_DATE = "2026-12-16"
DEFAULT_SEEDS = [42, 49, 61]
FEATURES = list(t.FEATURE_SETS["core5"])
RESPONSES = list(t.RESPONSES)
BUDGET = 10
TOLERANCE = 1.0
MAX_TARGETS = 8
KAPPA = 1.96
INNER_FOLDS = 5
SCALE_FLOOR = 1e-6
FOLD_SEED_OFFSET = 1000


class ScaleEstimationError(ValueError):
    """Channel scale could not be estimated from outer-training OOF residuals.

    Raised instead of falling back to outer-test responses (no silent leak).
    """


class ParameterError(ValueError):
    """Invalid runtime benchmark parameter (reported as PARAMETER_ERROR)."""


# Shared helpers owned by train_surrogate_v2 (single implementation).
_sha256 = v2._sha256
_load_groups = v2.load_groups


def _inner_group_folds(train: Sequence[Any], groups: Dict[str, str], seed: int,
                       n_folds: int = INNER_FOLDS) -> List[Dict[str, Any]]:
    """Group-disjoint inner folds built from the outer-training split only."""
    group_ids = sorted({groups[s.sample_id] for s in train})
    if len(group_ids) < n_folds:
        raise ScaleEstimationError(
            "insufficient_training_groups: inner %d-fold CV needs at least %d "
            "groups in the outer training split, got %d"
            % (n_folds, n_folds, len(group_ids)))
    rng = random.Random(int(seed) + FOLD_SEED_OFFSET)
    order = list(group_ids)
    rng.shuffle(order)
    buckets: List[List[str]] = [[] for _ in range(n_folds)]
    for k, gid in enumerate(order):
        buckets[k % n_folds].append(gid)
    folds: List[Dict[str, Any]] = []
    for k in range(n_folds):
        test_groups = sorted(buckets[k])
        test_set = set(test_groups)
        test_ids = [s.sample_id for s in train
                    if groups[s.sample_id] in test_set]
        train_groups = sorted({groups[s.sample_id] for s in train
                               if groups[s.sample_id] not in test_set})
        folds.append({
            "fold": k,
            "test_groups": test_groups,
            "n_test_groups": len(test_groups),
            "test_sample_ids": test_ids,
            "n_test_samples": len(test_ids),
            "n_train_samples": len(train) - len(test_ids),
            "train_groups": train_groups,
        })
    return folds


def _rmse_scale_oof(train: Sequence[Any], groups: Dict[str, str], seed: int,
                    n_folds: int = INNER_FOLDS) -> Dict[str, Any]:
    """Estimate channel scales from outer-training OOF residuals only.

    Inner group-aware k-fold CV inside the outer training split: every fold
    refits the surrogate on the other folds, predicts its held-out fold, and
    each outer-training row contributes exactly one out-of-fold residual per
    channel. Scales are sqrt(mean(oof_residual^2)) per channel (floored at
    SCALE_FLOOR). Outer test/target responses are never accepted as input.
    """
    if not train:
        raise ScaleEstimationError("empty_training_split")
    for s in train:
        for r in RESPONSES:
            if r not in s.responses:
                raise ScaleEstimationError(
                    "missing_response: sample=%s channel=%s" % (s.sample_id, r))
            value = float(s.responses[r])
            if not math.isfinite(value):
                raise ScaleEstimationError(
                    "non_finite_training_response: sample=%s channel=%s value=%r"
                    % (s.sample_id, r, value))
    folds = _inner_group_folds(train, groups, seed, n_folds)
    by_id = {s.sample_id: s for s in train}
    oof: Dict[str, List[float]] = {r: [] for r in RESPONSES}
    seen: List[str] = []
    for fold in folds:
        test_ids = fold["test_sample_ids"]
        test_set = set(test_ids)
        fold_train = [s for s in train if s.sample_id not in test_set]
        fold_test = [by_id[sid] for sid in test_ids]
        if not fold_train or not fold_test:
            raise ScaleEstimationError(
                "empty_inner_fold: fold=%d train=%d test=%d"
                % (fold["fold"], len(fold_train), len(fold_test)))
        try:
            fold_model = fit_surrogate(
                fold_train, FEATURES, RESPONSES, data_boundary="REAL_PFC")
        except Exception as exc:  # explicit reason, never fall back to test data
            raise ScaleEstimationError(
                "inner_fold_fit_failed: fold=%d %s: %s"
                % (fold["fold"], type(exc).__name__, exc)) from exc
        for s in fold_test:
            try:
                prediction = fold_model.predict(dict(s.features))
                predicted = (prediction.responses
                             if hasattr(prediction, "responses")
                             else prediction)
                residual = {r: float(predicted[r]) - float(s.responses[r])
                            for r in RESPONSES}
            except Exception as exc:
                raise ScaleEstimationError(
                    "inner_fold_predict_failed: fold=%d sample=%s %s: %s"
                    % (fold["fold"], s.sample_id, type(exc).__name__, exc)
                ) from exc
            for r in RESPONSES:
                err = residual[r]
                if not math.isfinite(err):
                    raise ScaleEstimationError(
                        "non_finite_oof_residual: sample=%s channel=%s value=%r"
                        % (s.sample_id, r, err))
                oof[r].append(err)
            seen.append(s.sample_id)
    expected = sorted(s.sample_id for s in train)
    if sorted(seen) != expected or len(seen) != len(set(seen)):
        raise ScaleEstimationError(
            "oof_coverage_violation: expected=%d observed=%d unique=%d"
            % (len(expected), len(seen), len(set(seen))))
    scales: Dict[str, float] = {}
    rmse_raw: Dict[str, float] = {}
    floor_applied: Dict[str, bool] = {}
    for r in RESPONSES:
        errs = oof[r]
        if len(errs) != len(train):
            raise ScaleEstimationError(
                "oof_channel_coverage_violation: channel=%s rows=%d expected=%d"
                % (r, len(errs), len(train)))
        rmse = math.sqrt(sum(e * e for e in errs) / len(errs))
        if not math.isfinite(rmse):
            raise ScaleEstimationError(
                "non_finite_scale: channel=%s value=%r" % (r, rmse))
        rmse_raw[r] = rmse
        floor_applied[r] = bool(rmse < SCALE_FLOOR)
        scales[r] = max(rmse, SCALE_FLOOR)
    return {
        "scales": scales,
        "rmse_by_channel": rmse_raw,
        "scale_floor": SCALE_FLOOR,
        "floor_applied": floor_applied,
        "n_outer_train_samples": len(train),
        "n_outer_train_groups": len({groups[s.sample_id] for s in train}),
        "n_folds": int(n_folds),
        "fold_rule": (
            "outer-training group_ids sorted, shuffled with "
            "random.Random(seed + %d), assigned round-robin to %d folds; each "
            "fold refits fit_surrogate on the other folds and predicts its "
            "held-out fold; scales = sqrt(mean(oof_residual^2)) per channel "
            "over all outer-training rows (each row contributes exactly one "
            "OOF residual); floor %.0e"
            % (FOLD_SEED_OFFSET, n_folds, SCALE_FLOOR)),
        "fold_assignment_seed": int(seed) + FOLD_SEED_OFFSET,
        "folds": folds,
        "oof_coverage": {
            "n_outer_train_samples": len(train),
            "n_oof_rows": len(seen),
            "each_sample_once": len(seen) == len(set(seen)) == len(train),
            "channels": {r: len(oof[r]) for r in RESPONSES},
        },
        "uses_outer_test_responses": False,
        "uses_target_responses_for_scale": False,
        "fallback_to_outer_test": False,
    }


def _feature_key(features: Dict[str, float]) -> tuple:
    return tuple(round(float(features[f]), 10) for f in FEATURES)


def _target_list(test_samples: Sequence[Any],
                 limit: int = MAX_TARGETS) -> List[Any]:
    return v2.benchmark_targets(test_samples, int(limit))


def _lhs_order(pool: Sequence[Dict[str, Any]], k: int, seed: int) -> List[int]:
    """Deterministic discrete Latin-hypercube selection order for a pool."""
    n = len(pool)
    k = min(int(k), n)
    if k <= 0:
        return []
    rng = random.Random(int(seed))
    d = len(FEATURES)
    ranges = []
    for f in FEATURES:
        vals = [float(p["features"][f]) for p in pool]
        lo, hi = min(vals), max(vals)
        ranges.append((lo, (hi - lo) or 1.0))
    vecs = [[(float(p["features"][f]) - ranges[j][0]) / ranges[j][1]
             for j, f in enumerate(FEATURES)] for p in pool]
    strata = []
    for j in range(d):
        order = list(range(k))
        rng.shuffle(order)
        strata.append([(order[s] + rng.random()) / k for s in range(k)])
    remaining = list(range(n))
    chosen: List[int] = []
    for s in range(k):
        point = [strata[j][s] for j in range(d)]
        best_idx = min(remaining, key=lambda idx: (
            sum((vecs[idx][j] - point[j]) ** 2 for j in range(d)), idx))
        chosen.append(best_idx)
        remaining.remove(best_idx)
    return chosen


def _trajectory_from_order(order: Sequence[int],
                           pool: Sequence[Dict[str, Any]],
                           targets: Dict[str, float],
                           scales: Dict[str, float],
                           budget: Optional[int] = None,
                           tolerance: float = TOLERANCE,
                           channels: Optional[Sequence[str]] = None
                           ) -> Dict[str, Any]:
    """Stopping-rule baseline trajectory (random / discrete LHS).

    All four methods use the same first-hit stopping rule: stop at the first
    candidate whose weighted error <= tolerance. Otherwise the run ends with
    ``budget_exhausted`` or ``no_candidates`` (explicitly distinguished).
    """
    chans = list(channels or RESPONSES)
    raw_errors: List[float] = []
    errors: List[float] = []
    steps: List[Dict[str, Any]] = []
    reached_at: Optional[int] = None
    for pos, idx in enumerate(order, 1):
        if budget is not None and len(steps) >= int(budget):
            break
        resp = {r: float(pool[idx]["responses"][r]) for r in chans}
        err = acq.weighted_target_error(resp, targets, chans, scales=scales)
        raw_errors.append(err)
        errors.append(round(err, 8))
        hit = err <= tolerance
        steps.append({
            "step": pos - 1,
            "sample_id": pool[idx]["sample_id"],
            "features": dict(pool[idx]["features"]),
            "error": round(err, 8),
            "reached_tolerance": bool(hit),
        })
        if hit:
            reached_at = pos
            break
    calls_used = len(steps)
    reached = reached_at is not None
    if reached:
        stop_reason = "target_reached"
    elif budget is not None and calls_used < int(budget):
        stop_reason = "no_candidates"
    elif budget is None and not order:
        stop_reason = "no_candidates"
    else:
        stop_reason = "budget_exhausted"
    return {
        "errors": errors,
        "best_error": round(min(raw_errors), 8) if raw_errors else None,
        "calls_to_reach_tolerance": reached_at,
        "target_reached": reached,
        "calls_used": calls_used,
        "stop_reason": stop_reason,
        "first_selection": (
            {"sample_id": steps[0]["sample_id"],
             "features": steps[0]["features"]} if steps else None),
        "selected_sample_ids": [s["sample_id"] for s in steps],
        "steps": steps,
    }


def _exhaustive_pool_audit(pool: Sequence[Dict[str, Any]],
                           targets: Dict[str, float],
                           scales: Dict[str, float],
                           tolerance: float = TOLERANCE,
                           channels: Optional[Sequence[str]] = None
                           ) -> Dict[str, Any]:
    """Post-hoc exhaustive audit over the frozen deduplicated pool.

    Computed only AFTER all method selection histories are frozen; the result
    is never passed back into any selector, model or oracle.
    """
    chans = list(channels or RESPONSES)
    errors: List[float] = []
    within: List[str] = []
    for p in pool:
        resp = {r: float(p["responses"][r]) for r in chans}
        err = acq.weighted_target_error(resp, targets, chans, scales=scales)
        errors.append(err)
        if err <= tolerance:
            within.append(p["sample_id"])
    return {
        "n_candidates": len(pool),
        "min_error": round(min(errors), 8) if errors else None,
        "n_within_tolerance": len(within),
        "reachable": len(within) > 0,
        "within_tolerance_sample_ids": within,
        "tolerance": tolerance,
        "post_hoc_audit_only": True,
        "used_for_selection": False,
        "note": ("exhaustive over the frozen deduplicated pool using the CC02 "
                 "training-only OOF scales; never fed to selectors"),
    }


def _reachability_summary(cases: Sequence[Dict[str, Any]],
                          budget: int = BUDGET) -> Dict[str, Any]:
    """Reachable-target rates and hit rates restricted to reachable targets.

    reach_rate = reachable targets / evaluated targets
    reachable_target_hit_rate = hits on reachable targets / reachable targets
    Zero denominators yield null with an explicit reason.
    """
    methods = sorted({m for c in cases for m in c["methods"]})
    evaluated = len(cases)
    reachable_flags = [bool(c["reachability"]["reachable"]) for c in cases]
    reachable_targets = sum(1 for x in reachable_flags if x)
    out: Dict[str, Any] = {
        "evaluated_targets": evaluated,
        "reachable_targets": reachable_targets,
        "unreachable_targets": evaluated - reachable_targets,
        "reach_rate": (round(reachable_targets / evaluated, 6)
                       if evaluated else None),
        "reach_rate_denominator_zero_reason": (
            None if evaluated else "no_evaluated_targets"),
        "budget": int(budget),
        "per_method": {},
    }
    for m in methods:
        hits = [bool(c["methods"][m].get("target_reached")) for c in cases]
        hits_on_reachable = sum(
            1 for c in cases
            if c["reachability"]["reachable"]
            and c["methods"][m].get("target_reached"))
        hits_on_unreachable = sum(
            1 for c in cases
            if not c["reachability"]["reachable"]
            and c["methods"][m].get("target_reached"))
        out["per_method"][m] = {
            "hits": sum(1 for x in hits if x),
            "hit_rate": (round(sum(1 for x in hits if x) / evaluated, 6)
                         if evaluated else None),
            "hits_on_reachable_targets": hits_on_reachable,
            "hits_on_unreachable_targets": hits_on_unreachable,
            "reachable_target_hit_rate": (
                round(hits_on_reachable / reachable_targets, 6)
                if reachable_targets else None),
            "reachable_target_hit_rate_denominator_zero_reason": (
                None if reachable_targets else "no_reachable_targets"),
        }
    return out


def _math_checks() -> Dict[str, Any]:
    mean, sigma, incumbent = 0.5, 0.2, 0.6
    closed = acq.expected_improvement(mean, sigma, incumbent)
    mc = acq.expected_improvement_monte_carlo(
        mean, sigma, incumbent, draws=30000, seed=123)
    rel_gap = abs(closed - mc) / max(mc, 1e-12)
    # monotonicity in sigma for fixed mean < incumbent: EI increases with sigma
    ei_sigma = [acq.expected_improvement(0.4, s, 0.6) for s in (0.01, 0.1, 0.2, 0.5)]
    monotone_sigma = all(ei_sigma[i] <= ei_sigma[i + 1] + 1e-12
                         for i in range(len(ei_sigma) - 1))
    bounds_ok = all(acq.expected_improvement(m, s, 0.6) >= 0.0
                    for m in (-0.5, 0.0, 0.5, 1.0) for s in (0.0, 0.1, 1.0))
    # sigma -> 0 boundary
    zero_ei = acq.expected_improvement(0.4, 0.0, 0.6)
    zero_pi_improve = acq.probability_of_improvement(0.4, 0.0, 0.6)
    zero_pi_no = acq.probability_of_improvement(0.8, 0.0, 0.6)
    zero_ucb = acq.upper_confidence_bound(0.4, 0.0, kappa=1.96)
    out_of_domain_ok = True
    try:
        # batch selection must exclude HIGH_EXTRAPOLATION
        scored = [
            {"features": {"x": 0.5}, "acquisition": 2.0,
             "objective_mean": 0.1, "domain_status": "IN_DOMAIN",
             "ranking_allowed": True},
            {"features": {"x": 99.0}, "acquisition": 9.0,
             "objective_mean": 0.0, "domain_status": "HIGH_EXTRAPOLATION",
             "ranking_allowed": False},
        ]
        batch = acq.batch_select(scored, batch_size=1)
        out_of_domain_ok = (len(batch["selected"]) == 1
                            and batch["selected"][0]["domain_status"] == "IN_DOMAIN"
                            and len(batch["excluded"]) == 1)
    except Exception:
        out_of_domain_ok = False
    guard_ok = True
    try:
        acq.validate_acquisition_applicability("ei", "CONFORMAL_INTERVAL")
        guard_ok = False
    except ValueError:
        pass
    try:
        acq.validate_acquisition_applicability("interval_conservative", "INTERVAL_BOUND")
    except ValueError:
        guard_ok = False
    interval_ok = True
    try:
        upper = acq.weighted_interval_error(
            {"y": 1.0}, {"y": 0.0}, {"y": 0.2}, ["y"], bound="upper")
        lower = acq.weighted_interval_error(
            {"y": 1.0}, {"y": 0.0}, {"y": 0.2}, ["y"], bound="lower")
        interval_ok = abs(upper - 1.2) < 1e-12 and abs(lower - 0.8) < 1e-12
    except Exception:
        interval_ok = False
    return {
        "uncertainty_source_guard_ok": guard_ok,
        "interval_bound_ok": interval_ok,
        "ei_closed_form": round(closed, 8),
        "ei_monte_carlo": round(mc, 8),
        "ei_closed_vs_mc_relative_gap": round(rel_gap, 6),
        "ei_closed_vs_mc_ok": rel_gap <= 0.01,
        "ei_non_negative_and_bounded": bounds_ok,
        "ei_monotone_in_sigma": monotone_sigma,
        "sigma_zero_boundary": {
            "ei": round(zero_ei, 8),
            "pi_improve": zero_pi_improve,
            "pi_no_improve": zero_pi_no,
            "ucb": zero_ucb,
            "ok": (abs(zero_ei - 0.2) < 1e-12 and zero_pi_improve == 1.0
                   and zero_pi_no == 0.0 and abs(zero_ucb - 0.4) < 1e-12),
        },
        "out_of_domain_excluded": out_of_domain_ok,
    }


def _bootstrap_ratio(ratios: Sequence[float], definition: str,
                     n_boot: int = 500, seed: int = 42) -> Dict[str, Any]:
    clean = [float(r) for r in ratios if r is not None and math.isfinite(r)]
    if not clean:
        return {"value": None, "ci90": None, "status": "NO_DATA",
                "definition": definition}
    mean = sum(clean) / len(clean)
    rng = random.Random(seed)
    draws = []
    for _ in range(n_boot):
        sample = [clean[rng.randrange(len(clean))] for _ in range(len(clean))]
        draws.append(sum(sample) / len(sample))
    draws.sort()
    def q(p: float) -> float:
        pos = (len(draws) - 1) * p
        lo, hi = int(math.floor(pos)), int(math.ceil(pos))
        if lo == hi:
            return draws[lo]
        return draws[lo] + (draws[hi] - draws[lo]) * (pos - lo)
    return {
        "value": round(mean, 6),
        "ci90": [round(q(0.05), 6), round(q(0.95), 6)],
        "n_cases": len(clean),
        "definition": definition,
    }


def _bootstrap_eta(ratios: Sequence[float], n_boot: int = 500,
                   seed: int = 42) -> Dict[str, Any]:
    return _bootstrap_ratio(
        ratios,
        "eta = calls(method) / calls(random baseline); lower is fewer calls; censored at budget+1",
        n_boot=n_boot, seed=seed)


def _summarize(cases: Sequence[Dict[str, Any]],
               baseline_key: str = "random",
               budget: int = BUDGET) -> Dict[str, Any]:
    """Summary with actual call counts kept separate from censored scoring.

    The censoring score for a miss is runtime ``budget + 1`` (not the module
    default constant). All derived ratios use the same runtime budget.
    """
    censor = int(budget) + 1
    methods = sorted({m for c in cases for m in c["methods"]})
    summary: Dict[str, Any] = {}
    for m in methods:
        entries = [c["methods"][m] for c in cases]
        used = [e["calls_used"] for e in entries]
        best = [e["best_error"] for e in entries if e["best_error"] is not None]
        reach = [e["target_reached"] for e in entries]
        calls = [e["calls_to_reach_tolerance"] if e["calls_to_reach_tolerance"] is not None
                 else censor for e in entries]
        stop_counts: Dict[str, int] = {}
        for e in entries:
            reason = e.get("stop_reason") or "MISSING"
            stop_counts[reason] = stop_counts.get(reason, 0) + 1
        summary[m] = {
            "hits": sum(1 for x in reach if x),
            "hit_rate": round(sum(1 for x in reach if x) / max(1, len(reach)), 4),
            "reach_rate": round(sum(1 for x in reach if x) / max(1, len(reach)), 4),
            "mean_calls_used": round(sum(used) / max(1, len(used)), 4),
            "mean_best_error": round(sum(best) / max(1, len(best)), 6) if best else None,
            "censored_score_value": censor,
            "mean_calls_to_reach_tolerance_censored": round(sum(calls) / max(1, len(calls)), 4),
            "per_case_calls_to_reach": calls,
            "per_case_calls_used": used,
            "stop_reason_counts": stop_counts,
        }
    if baseline_key in summary:
        # ratio of means: sums of the raw per-case integer censored scores
        # (never the 4-decimal displayed means); rounded to 6 decimals only here
        base_sum = sum(summary[baseline_key]["per_case_calls_to_reach"])
        for m in methods:
            if m == baseline_key:
                continue
            ratios = []
            for c in cases:
                if m not in c["methods"] or baseline_key not in c["methods"]:
                    continue
                a = c["methods"][m]["calls_to_reach_tolerance"]
                b = c["methods"][baseline_key]["calls_to_reach_tolerance"]
                a = (a if a is not None else censor)
                b = (b if b is not None else censor)
                ratios.append(a / max(1, b))
            summary[m]["eta_vs_random"] = _bootstrap_eta(ratios)
            summary[m]["speedup_vs_random"] = _bootstrap_ratio(
                [1.0 / max(1e-12, r) for r in ratios],
                "speedup = calls(random baseline) / calls(method); higher is better; "
                "censored at budget+1",
                seed=43)
            method_sum = sum(summary[m]["per_case_calls_to_reach"])
            summary[m]["eta_ratio_of_means"] = round(
                method_sum / max(1, base_sum), 6)
            summary[m]["speedup_ratio_of_means"] = round(
                base_sum / max(1, method_sum), 6)
    return summary

def _domain_status(model: Any, features: Dict[str, float]) -> str:
    return bo._predict(model, features)["domain_status"]


def _evaluate_methods(pool: Sequence[Dict[str, Any]],
                      model: Any,
                      target_resp: Dict[str, float],
                      scales: Dict[str, float],
                      seed: int,
                      target: Any,
                      budget: int) -> Dict[str, Any]:
    """Run all four methods on one frozen pool with shared budget/tolerance."""
    oracle_map = {_feature_key(p["features"]): p["responses"] for p in pool}
    oracle = lambda feats, _map=oracle_map: _map[_feature_key(feats)]
    id_by_key = {_feature_key(p["features"]): p["sample_id"] for p in pool}
    rng = random.Random(int(seed) * 100003 + int(target.sample_id[1:]))
    rand_order = list(range(len(pool)))
    rng.shuffle(rand_order)
    rand_order = rand_order[:budget]
    lhs_order = _lhs_order(
        pool, budget, int(seed) * 100003 + int(target.sample_id[1:]) + 17)
    methods: Dict[str, Any] = {}
    methods["random"] = _trajectory_from_order(
        rand_order, pool, target_resp, scales, budget=budget,
        tolerance=TOLERANCE)
    methods["lhs"] = _trajectory_from_order(
        lhs_order, pool, target_resp, scales, budget=budget,
        tolerance=TOLERANCE)
    for acq_name in ("interval_conservative", "interval_optimistic"):
        bo_res = bo.run_bo(
            model, [p["features"] for p in pool], target_resp,
            oracle=oracle, budget=budget, channels=RESPONSES,
            scales=scales, acquisition=acq_name, kappa=KAPPA,
            batch_size=1, seed=int(seed), tolerance=TOLERANCE,
            oracle_label="OFFLINE_PSEUDO_ORACLE",
            oracle_is_pfc_verified=False,
            uncertainty_source="INTERVAL_BOUND",
        )
        trials = [dict(h, sample_id=id_by_key.get(_feature_key(h["features"])))
                  for h in bo_res["history"]]
        methods[acq_name] = {
            "errors": [h["true_error"] for h in trials],
            "best_error": bo_res["best_error"],
            "calls_to_reach_tolerance": bo_res["calls_to_reach_tolerance"],
            "target_reached": bo_res["target_reached"],
            "calls_used": bo_res["calls_used"],
            "stop_reason": bo_res["stop_reason"],
            "first_selection": (
                {"sample_id": trials[0]["sample_id"],
                 "features": trials[0]["features"]} if trials else None),
            "selected_sample_ids": [tr["sample_id"] for tr in trials],
            "steps": [
                {"step": tr["step"], "sample_id": tr["sample_id"],
                 "features": tr["features"], "error": tr["true_error"],
                 "reached_tolerance": bool(
                     tr["true_error_raw"] <= TOLERANCE)}
                for tr in trials],
            "trials": trials,
        }
    return methods


def _empty_methods() -> Dict[str, Any]:
    def one() -> Dict[str, Any]:
        return {
            "errors": [], "best_error": None,
            "calls_to_reach_tolerance": None, "target_reached": False,
            "calls_used": 0, "stop_reason": "no_candidates",
            "first_selection": None, "selected_sample_ids": [],
            "steps": [], "trials": [],
        }
    return {m: one() for m in ("random", "lhs", "interval_conservative",
                               "interval_optimistic")}


def _run_seed(samples: Sequence[Any], groups: Dict[str, str], seed: int,
              budget: int = BUDGET, max_targets: int = MAX_TARGETS
              ) -> tuple[List[Dict[str, Any]], int, Dict[str, Any]]:
    """One outer seed: training-only OOF scale, final model, all target cases."""
    group_list = v2.group_indices(samples, groups)
    train_idx, test_idx = v2.split_groups(group_list, 0.30, seed)
    train = [samples[i] for i in train_idx]
    test = [samples[i] for i in test_idx]
    # scale from outer-training OOF residuals only, then fit the final
    # surrogate on all outer-training rows (no outer-test responses used)
    scale_info = _rmse_scale_oof(train, groups, seed)
    scales = scale_info["scales"]
    model = fit_surrogate(train, FEATURES, RESPONSES, data_boundary="REAL_PFC")
    targets = _target_list(test, max_targets)
    cases: List[Dict[str, Any]] = []
    skipped_cases = 0
    for tgt in targets:
        target_group = groups[tgt.sample_id]
        pool_raw = [s for s in test if groups[s.sample_id] != target_group]
        # deduplicate by exact feature key (groups already keep near-dups together)
        seen: set = set()
        pool: List[Dict[str, Any]] = []
        for s in pool_raw:
            feats = {f: float(s.features[f]) for f in FEATURES}
            key = _feature_key(feats)
            if key in seen:
                continue
            seen.add(key)
            pool.append({
                "sample_id": s.sample_id,
                "features": feats,
                "responses": {r: float(s.responses[r]) for r in RESPONSES},
            })
        if len(pool) < 3:
            skipped_cases += 1
            continue
        target_resp = {r: float(tgt.responses[r]) for r in RESPONSES}
        statuses = {p["sample_id"]: _domain_status(model, p["features"])
                    for p in pool}
        domain_counts: Dict[str, int] = {}
        for status in statuses.values():
            domain_counts[status] = domain_counts.get(status, 0) + 1
        excluded_ids = [p["sample_id"] for p in pool
                        if statuses[p["sample_id"]] == "HIGH_EXTRAPOLATION"]
        common_pool = [p for p in pool
                       if statuses[p["sample_id"]] != "HIGH_EXTRAPOLATION"]

        # 1) freeze selection histories on the primary deduplicated pool
        methods = _evaluate_methods(pool, model, target_resp, scales,
                                    int(seed), tgt, budget)
        # 2) common comparable-pool view: identical pool for all four methods
        common_methods = (_evaluate_methods(common_pool, model, target_resp,
                                            scales, int(seed), tgt, budget)
                          if common_pool else _empty_methods())
        # 3) post-hoc reachability audit only after all histories are frozen
        reachability = _exhaustive_pool_audit(pool, target_resp, scales)
        common_reachability = _exhaustive_pool_audit(
            common_pool, target_resp, scales)
        bo_filter = {
            "excluded_count": len(excluded_ids),
            "excluded_sample_ids": excluded_ids,
            "policy": ("acquisition scoring marks HIGH_EXTRAPOLATION as "
                       "ranking_allowed=false; acq.batch_select does not "
                       "select them"),
        }
        cases.append({
            "seed": int(seed),
            "target_id": tgt.sample_id,
            "target_group": target_group,
            "pool_size": len(pool),
            "pool_sample_ids": [p["sample_id"] for p in pool],
            "channel_scales": {r: scales[r] for r in RESPONSES},
            "target_response": {r: round(target_resp[r], 6) for r in RESPONSES},
            "domain_audit": {
                "domain_status_counts": domain_counts,
                "method_pool_filters": {
                    "random": {
                        "excluded_count": 0, "excluded_sample_ids": [],
                        "policy": ("selects from the full deduplicated pool "
                                   "(no domain filter)"),
                    },
                    "lhs": {
                        "excluded_count": 0, "excluded_sample_ids": [],
                        "policy": ("selects from the full deduplicated pool "
                                   "(no domain filter)"),
                    },
                    "interval_conservative": dict(bo_filter),
                    "interval_optimistic": dict(bo_filter),
                },
                "common_comparable_pool": {
                    "definition": ("deduplicated pool restricted to "
                                   "domain_status != HIGH_EXTRAPOLATION; all "
                                   "four methods use this identical pool"),
                    "pool_size": len(common_pool),
                    "excluded_count": len(excluded_ids),
                    "excluded_sample_ids": excluded_ids,
                },
            },
            "methods": methods,
            "common_pool": {
                "pool_size": len(common_pool),
                "pool_sample_ids": [p["sample_id"] for p in common_pool],
                "methods": common_methods,
                "reachability": common_reachability,
            },
            "reachability": reachability,
        })
    return cases, skipped_cases, scale_info


def run(date: str = DEFAULT_DATE,
        seeds: Optional[Sequence[int]] = None,
        budget: int = BUDGET,
        max_targets: int = MAX_TARGETS,
        out_path: Optional[str] = None) -> Dict[str, Any]:
    if int(max_targets) < 1:
        raise ParameterError(
            "max_targets must be a positive integer, got %r" % (max_targets,))
    if out_path is None:
        out_path = os.path.join(OUTDIR, "bo_benchmark_%s.json" % date)
        if os.path.exists(out_path):
            raise FileExistsError(
                "refusing to overwrite existing report %s; pass an explicit "
                "new out_path" % out_path)
    seed_list = list(seeds or DEFAULT_SEEDS)
    samples = t.load_samples()
    groups = _load_groups()
    group_list = v2.group_indices(samples, groups)
    cases: List[Dict[str, Any]] = []
    skipped_cases = 0
    scale_per_seed: List[Dict[str, Any]] = []
    for seed in seed_list:
        seed_cases, seed_skipped, scale_info = _run_seed(
            samples, groups, seed, budget, max_targets)
        cases.extend(seed_cases)
        skipped_cases += seed_skipped
        scale_per_seed.append(dict(scale_info, seed=int(seed)))

    per_method = _summarize(cases, budget=budget)
    reachability_summary = _reachability_summary(cases, budget=budget)
    common_cases = [
        {"reachability": c["common_pool"]["reachability"],
         "methods": c["common_pool"]["methods"]}
        for c in cases]
    common_per_method = _summarize(common_cases, budget=budget)
    common_reachability_summary = _reachability_summary(
        common_cases, budget=budget)
    math_checks = _math_checks()
    # Compare EI/UCB average final error against random/LHS (honest, no forced pass)
    def mean_best(method: str) -> Optional[float]:
        block = per_method.get(method)
        return block.get("mean_best_error") if block else None
    comparison = {
        "interval_conservative_not_worse_than_random_best_error": (
            mean_best("interval_conservative") is not None
            and mean_best("random") is not None
            and mean_best("interval_conservative") <= mean_best("random") + 1e-12),
        "interval_optimistic_not_worse_than_random_best_error": (
            mean_best("interval_optimistic") is not None
            and mean_best("random") is not None
            and mean_best("interval_optimistic") <= mean_best("random") + 1e-12),
        "interval_conservative_eta_vs_random": per_method.get(
            "interval_conservative", {}).get("eta_vs_random"),
        "interval_optimistic_eta_vs_random": per_method.get(
            "interval_optimistic", {}).get("eta_vs_random"),
        "interval_conservative_speedup_vs_random": per_method.get(
            "interval_conservative", {}).get("speedup_vs_random"),
        "note": "离线伪 oracle 仅作协议内效率估计；真实 PFC 调用效率必须等 CV-PR6 闭环后实测",
    }
    report: Dict[str, Any] = {
        "run": "cv_pr4_offline_bo_benchmark",
        "benchmark_protocol_version": "cc03-r1-1.0",
        "benchmark_script_sha256": _sha256(os.path.abspath(__file__)),
        "method_version": "bo-2.0.1",
        "date": date,
        "data": {
            "dataset_id": "PFC300",
            "path": "training/PFC300.csv",
            "source": t.SOURCE,
            "n_samples": len(samples),
            "sha256": _sha256(t.DATA),
            "metadata_sha256": _sha256(META),
            "n_groups": len(group_list),
            "fidelity": "NUMERICAL_PFC_SCAN",
            "data_boundary": "REAL_PFC",
        },
        "protocol": {
            "oracle": "OFFLINE_PSEUDO_ORACLE: held-out measured PFC300 responses; not real PFC verification",
            "split": "group-aware 70/30 by group_id; seeds %s" % seed_list,
            "features": FEATURES,
            "responses": RESPONSES,
            "surrogate": "quadratic response surface fitted on training split only",
            "uncertainty_source": "INTERVAL_BOUND (residual/leverage half-width; NOT calibrated probabilistic GP)",
            "acquisition_applicability": {
                "allowed": ["interval_conservative", "interval_optimistic"],
                "excluded_probabilistic": {
                    "names": ["ei", "pi", "ucb"],
                    "reason": "conformal/interval-only uncertainty must not be used as Gaussian sigma",
                },
            },
            "fair_protocol": {
                "same_initial_samples": True,
                "same_oracle_budget": int(budget),
                "same_tolerance": TOLERANCE,
                "same_stopping_rule": True,
                "stopping_rule": ("all four methods stop at the first candidate "
                                  "whose weighted target error <= tolerance; "
                                  "otherwise budget_exhausted or no_candidates"),
                "same_seeds": seed_list,
                "same_pool_primary_view": False,
                "same_pool_common_view": True,
                "pool_note": ("all four methods draw from the same deduplicated "
                              "candidate pool; primary view: BO interval "
                              "selectors exclude HIGH_EXTRAPOLATION via "
                              "acq.batch_select while random/lhs have no "
                              "domain filter (exclusions disclosed per case in "
                              "domain_audit); results.common_pool reruns all "
                              "four methods on the identical domain-eligible "
                              "pool"),
            },
            "budget": int(budget),
            "censored_miss_score": int(budget) + 1,
            "target_tolerance": TOLERANCE,
            "tolerance_judgement": ("reached iff unrounded weighted error <= "
                                    "tolerance; 8-decimal rounding is display "
                                    "only and never enters hit/best/stop "
                                    "decisions"),
            "max_targets_per_seed": int(max_targets),
            "targets_per_seed": {
                str(seed): sum(1 for c in cases if c["seed"] == int(seed))
                for seed in seed_list},
            "max_calls_per_case_observed": max(
                (c["methods"][m]["calls_used"]
                 for c in cases for m in c["methods"]), default=0),
            "acquisitions": ["interval_conservative", "interval_optimistic"],
            "baselines": ["random", "lhs"],
            "kappa": KAPPA,
            "candidate_pool": "held-out rows excluding the target's whole near-duplicate group",
            "n_cases": len(cases),
            "n_skipped_cases": skipped_cases,
        },
        "acquisition_checks": math_checks,
        "scale_protocol": {
            "method": "inner group-aware 5-fold OOF RMSE on outer training split only",
            "uses_outer_test_responses": False,
            "uses_target_responses_for_scale": False,
            "fallback_to_outer_test": False,
            "final_surrogate_fit": "all outer-training rows (after scale estimation)",
            "per_seed": scale_per_seed,
        },
        "results": {
            "per_method": per_method,
            "comparison": comparison,
            "reachability_summary": reachability_summary,
            "common_pool": {
                "definition": ("all four methods rerun on the identical "
                               "deduplicated domain-eligible pool "
                               "(domain_status != HIGH_EXTRAPOLATION)"),
                "per_method": common_per_method,
                "reachability_summary": common_reachability_summary,
                "per_case_location": "results.cases[*].common_pool",
            },
            "cases": cases,
        },
        "acceptance": {
            "acquisition_math_ok": bool(
                math_checks["ei_closed_vs_mc_ok"]
                and math_checks["ei_non_negative_and_bounded"]
                and math_checks["ei_monotone_in_sigma"]
                and math_checks["sigma_zero_boundary"]["ok"]),
            "uncertainty_source_guard_ok": bool(
                math_checks["uncertainty_source_guard_ok"]
                and math_checks["interval_bound_ok"]),
            "out_of_domain_excluded": bool(math_checks["out_of_domain_excluded"]),
            "offline_benchmark_completed": len(cases) > 0,
            "speedup_reported": all(
                "speedup_vs_random" in block
                for m, block in per_method.items() if m != "random"),
            "target_count_respects_max_targets": (
                len(cases) <= len(seed_list) * max(1, int(max_targets))),
            "calls_within_budget": all(
                c["methods"][m]["calls_used"] <= int(budget)
                for c in cases for m in c["methods"]),
            "stopping_rule_uniform": all(
                (c["methods"][m]["stop_reason"] == "target_reached"
                 and c["methods"][m]["calls_to_reach_tolerance"]
                 == c["methods"][m]["calls_used"])
                if c["methods"][m]["target_reached"] else
                c["methods"][m]["stop_reason"] in
                ("budget_exhausted", "no_candidates",
                 "no_in_domain_candidates")
                for c in cases for m in c["methods"]),
            "reachability_audit_reported": all(
                "reachability" in c and "n_candidates" in c["reachability"]
                for c in cases),
            "common_pool_reported": all(
                "common_pool" in c and "methods" in c["common_pool"]
                for c in cases),
            "offline_efficiency_label": "OFFLINE_PSEUDO_ORACLE_EFFICIENCY",
            "real_pfc_efficiency_status": "NOT_RUN",
            "real_pfc_efficiency_label": "REAL_PFC_CALL_EFFICIENCY",
            "note": "离线伪 oracle 只报告协议内结果；不把离线 eta/speedup 声称为真实 PFC 调用下降",
        },
        "honesty": {
            "is_calibration_result": False,
            "is_independent_validation": False,
            "is_offline_pseudo_oracle": True,
            "offline_efficiency_label": "OFFLINE_PSEUDO_ORACLE_EFFICIENCY",
            "real_pfc_efficiency_label": "REAL_PFC_CALL_EFFICIENCY",
            "real_pfc_efficiency": None,
            "note": "OFFLINE_PSEUDO_ORACLE 评估代理辅助选点的离线效率；真实 PFC 效率待 PR6 闭环实测。",
        },
        "real_pfc_efficiency": {
            "status": "NOT_RUN",
            "value": None,
            "reason": "requires CV-PR6 authorized real PFC closed loop",
        },
    }
    if out_path is None:
        out_path = os.path.join(OUTDIR, "bo_benchmark_%s.json" % date)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    report["_output_path"] = out_path
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=DEFAULT_DATE)
    parser.add_argument("--budget", type=int, default=BUDGET)
    parser.add_argument("--max-targets", type=int, default=MAX_TARGETS)
    parser.add_argument("--out", default=None,
                        help="explicit new output path (existing files are never overwritten)")
    args = parser.parse_args(argv)
    try:
        report = run(date=args.date, budget=args.budget,
                     max_targets=args.max_targets, out_path=args.out)
    except ScaleEstimationError as exc:
        print("SCALE_ESTIMATION_ERROR: %s" % exc, file=sys.stderr)
        return 2
    except ParameterError as exc:
        print("PARAMETER_ERROR: %s" % exc, file=sys.stderr)
        return 2
    except FileExistsError as exc:
        print("OUTPUT_EXISTS_ERROR: %s" % exc, file=sys.stderr)
        return 2
    print("CV-PR4 offline BO benchmark — %d cases, budget=%d" % (
        report["protocol"]["n_cases"], report["protocol"]["budget"]))
    for method, block in report["results"]["per_method"].items():
        print("  %-6s mean_best_error=%-10s reach=%.2f calls_to_reach=%.2f %s" % (
            method, block.get("mean_best_error"), block.get("reach_rate", 0),
            block.get("mean_calls_to_reach_tolerance_censored", 0),
            ("eta=%s" % block["eta_vs_random"]["value"])
            if block.get("eta_vs_random") else ""))
    print("acceptance:", report["acceptance"])
    print("real PFC efficiency:", report["real_pfc_efficiency"])
    print("JSON report:", report["_output_path"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
