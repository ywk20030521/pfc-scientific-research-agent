#!/usr/bin/env python3
"""CV-PR4 offline acquisition / Bayesian-optimisation benchmark.

Protocol (explicitly OFFLINE_PSEUDO_ORACLE):
  - group-aware 70/30 split of PFC300 (same group_id protocol as CV-PR2);
  - the forward surrogate is fitted on the training rows only;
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
import csv
import hashlib
import json
import math
import os
import random
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402
import train_surrogate_v2 as v2  # noqa: E402
from pfc_calibration import acquisition as acq  # noqa: E402
from pfc_calibration import bo  # noqa: E402
from pfc_calibration.surrogate import fit_surrogate  # noqa: E402

OUTDIR = os.path.join(t.ROOT, "assets", "reports")
META = os.path.join(t.ROOT, "training", "PFC300_metadata_v1_0.csv")
DEFAULT_DATE = "2026-12-16"
DEFAULT_SEEDS = [42, 49, 61]
FEATURES = list(t.FEATURE_SETS["core5"])
RESPONSES = list(t.RESPONSES)
BUDGET = 10
TOLERANCE = 1.0
MAX_TARGETS = 8
KAPPA = 1.96


def _sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _load_groups() -> Dict[str, str]:
    with open(META, "r", encoding="utf-8-sig", newline="") as fh:
        return {r["sample_id"]: r["group_id"] for r in csv.DictReader(fh)}


def _rmse_scale(model: Any, samples: Sequence[Any]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for r in RESPONSES:
        errs = [model.predict(s.features).responses[r] - s.responses[r] for s in samples]
        out[r] = max(math.sqrt(sum(e * e for e in errs) / max(1, len(errs))), 1e-6)
    return out


def _feature_key(features: Dict[str, float]) -> tuple:
    return tuple(round(float(features[f]), 10) for f in FEATURES)


def _target_list(test_samples: Sequence[Any]) -> List[Any]:
    ordered = sorted(test_samples, key=lambda s: int(s.sample_id[1:]))
    if len(ordered) <= MAX_TARGETS:
        return list(ordered)
    step = len(ordered) / MAX_TARGETS
    return [ordered[min(len(ordered) - 1, int(i * step))]
            for i in range(MAX_TARGETS)]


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
                           scales: Dict[str, float]) -> Dict[str, Any]:
    errors: List[float] = []
    reached_at: Optional[int] = None
    for pos, idx in enumerate(order, 1):
        resp = {r: float(pool[idx]["responses"][r]) for r in RESPONSES}
        err = acq.weighted_target_error(resp, targets, RESPONSES, scales=scales)
        errors.append(round(err, 8))
        if reached_at is None and err <= TOLERANCE:
            reached_at = pos
    return {
        "errors": errors,
        "best_error": min(errors) if errors else None,
        "calls_to_reach_tolerance": reached_at,
        "target_reached": reached_at is not None,
        "calls_used": len(errors),
    }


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
               baseline_key: str = "random") -> Dict[str, Any]:
    methods = sorted({m for c in cases for m in c["methods"]})
    summary: Dict[str, Any] = {}
    for m in methods:
        entries = [c["methods"][m] for c in cases]
        used = [e["calls_used"] for e in entries]
        best = [e["best_error"] for e in entries if e["best_error"] is not None]
        reach = [e["target_reached"] for e in entries]
        calls = [e["calls_to_reach_tolerance"] if e["calls_to_reach_tolerance"] is not None
                 else BUDGET + 1 for e in entries]
        summary[m] = {
            "mean_calls_used": round(sum(used) / max(1, len(used)), 4),
            "mean_best_error": round(sum(best) / max(1, len(best)), 6) if best else None,
            "reach_rate": round(sum(1 for x in reach if x) / max(1, len(reach)), 4),
            "mean_calls_to_reach_tolerance_censored": round(sum(calls) / max(1, len(calls)), 4),
            "per_case_calls_to_reach": calls,
        }
    if baseline_key in summary:
        base_calls = summary[baseline_key]["mean_calls_to_reach_tolerance_censored"]
        for m in methods:
            if m == baseline_key:
                continue
            ratios = []
            for c in cases:
                if m not in c["methods"] or baseline_key not in c["methods"]:
                    continue
                a = c["methods"][m]["calls_to_reach_tolerance"]
                b = c["methods"][baseline_key]["calls_to_reach_tolerance"]
                a = (a if a is not None else BUDGET + 1)
                b = (b if b is not None else BUDGET + 1)
                ratios.append(a / max(1, b))
            summary[m]["eta_vs_random"] = _bootstrap_eta(ratios)
            summary[m]["speedup_vs_random"] = _bootstrap_ratio(
                [1.0 / max(1e-12, r) for r in ratios],
                "speedup = calls(random baseline) / calls(method); higher is better; "
                "censored at budget+1",
                seed=43)
            summary[m]["eta_ratio_of_means"] = round(
                summary[m]["mean_calls_to_reach_tolerance_censored"] / max(1e-9, base_calls), 6)
            summary[m]["speedup_ratio_of_means"] = round(
                base_calls / max(1e-9, summary[m]["mean_calls_to_reach_tolerance_censored"]), 6)
    return summary

def run(date: str = DEFAULT_DATE,
        seeds: Optional[Sequence[int]] = None,
        budget: int = BUDGET,
        max_targets: int = MAX_TARGETS,
        out_path: Optional[str] = None) -> Dict[str, Any]:
    seed_list = list(seeds or DEFAULT_SEEDS)
    samples = t.load_samples()
    groups = _load_groups()
    group_list = v2.group_indices(samples, groups)
    cases: List[Dict[str, Any]] = []
    skipped_cases = 0
    for seed in seed_list:
        train_idx, test_idx = v2.split_groups(group_list, 0.30, seed)
        train = [samples[i] for i in train_idx]
        test = [samples[i] for i in test_idx]
        model = fit_surrogate(train, FEATURES, RESPONSES, data_boundary="REAL_PFC")
        scales = _rmse_scale(model, test)
        targets = _target_list(test)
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
            oracle_map = {_feature_key(p["features"]): p["responses"] for p in pool}
            oracle = lambda feats, _map=oracle_map: _map[_feature_key(feats)]
            # random and discrete-LHS baselines (same pool, same budget)
            rng = random.Random(int(seed) * 100003 + int(tgt.sample_id[1:]))
            rand_order = list(range(len(pool)))
            rng.shuffle(rand_order)
            rand_order = rand_order[:budget]
            lhs_order = _lhs_order(pool, budget, int(seed) * 100003 + int(tgt.sample_id[1:]) + 17)

            methods: Dict[str, Any] = {}
            methods["random"] = _trajectory_from_order(rand_order, pool, target_resp, scales)
            methods["lhs"] = _trajectory_from_order(lhs_order, pool, target_resp, scales)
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
                methods[acq_name] = {
                    "errors": [h["true_error"] for h in bo_res["history"]],
                    "best_error": bo_res["best_error"],
                    "calls_to_reach_tolerance": bo_res["calls_to_reach_tolerance"],
                    "target_reached": bo_res["target_reached"],
                    "calls_used": bo_res["calls_used"],
                    "stop_reason": bo_res["stop_reason"],
                    "trials": bo_res["history"],
                }
            cases.append({
                "seed": int(seed),
                "target_id": tgt.sample_id,
                "target_group": target_group,
                "pool_size": len(pool),
                "target_response": {r: round(target_resp[r], 6) for r in RESPONSES},
                "methods": methods,
            })

    per_method = _summarize(cases)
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
        "method_version": "bo-2.0.0",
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
                "same_seeds": seed_list,
                "same_pool": True,
            },
            "budget": int(budget),
            "target_tolerance": TOLERANCE,
            "max_targets_per_seed": int(max_targets),
            "acquisitions": ["interval_conservative", "interval_optimistic"],
            "baselines": ["random", "lhs"],
            "kappa": KAPPA,
            "candidate_pool": "held-out rows excluding the target's whole near-duplicate group",
            "n_cases": len(cases),
            "n_skipped_cases": skipped_cases,
        },
        "acquisition_checks": math_checks,
        "results": {
            "per_method": per_method,
            "comparison": comparison,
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
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    report = run(date=args.date, budget=args.budget,
                 max_targets=args.max_targets, out_path=args.out)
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
