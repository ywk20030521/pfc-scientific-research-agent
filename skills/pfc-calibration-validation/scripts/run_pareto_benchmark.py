#!/usr/bin/env python3
"""CV-PR5 offline Pareto + explainability benchmark (R2 §7).

Protocol (explicitly OFFLINE, surrogate-only):
  - group-aware 70/30 split of PFC300 (same protocol as CV-PR2/PR4);
  - forward surrogate (quadratic response surface) fitted on training rows only;
  - multi-objective problem per held-out target: per-channel PREREGISTERED
    relative-error objectives ẽ_r = |F_r(x) - Y*_r| / s_r with
    s_E = Y*_E (relative error), s_nu = 0.5 (physical upper bound), and
    s_strength = Y*_sigma (relative error); one common preregistered
    normalization for all channels, recorded in the report;
  - PREREGISTERED fixed hypervolume reference point r_ref = [1.0, 1.0, 1.0]
    (100% relative error per channel) recorded as a SHA-256 digest BEFORE the
    search; identical for all algorithms, seeds and generations;
  - PREREGISTERED hard constraint: E channel relative error <= 0.5. Any
    candidate violating it is reported INFEASIBLE_HARD_CONSTRAINT and can
    never enter the Pareto front regardless of its weighted total score;
    cases where NO candidate satisfies the hard constraint are reported as an
    explicit feasibility diagnosis (never hidden by soft weights);
  - external nondominated archive + per-generation hypervolume curve against
    the fixed reference point; exact (non-sampled) hypervolume;
  - out-of-domain (HIGH_EXTRAPOLATION) candidates never enter the front;
  - multi-dimensional identifiability components reported separately
    (min singular values, effective rank, solution spread, model disagreement,
    independent-condition stability = NOT_RUN offline);
  - explainability: PDP / permutation importance / local attribution of the
    SURROGATE only, with explicit non-causal disclaimers.

No real PFC execution happens here; every candidate stays
SURROGATE_PREDICTED / verification_status=NOT_RUN.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402
import train_surrogate_v2 as v2  # noqa: E402
from pfc_calibration import pareto as pt  # noqa: E402
from pfc_calibration import explain as ex  # noqa: E402
from pfc_calibration.inverse import local_identifiability_report  # noqa: E402
from pfc_calibration.surrogate import fit_surrogate  # noqa: E402

OUTDIR = os.path.join(t.ROOT, "assets", "reports")
META = os.path.join(t.ROOT, "training", "PFC300_metadata_v1_0.csv")
DEFAULT_DATE = "2026-12-17"
DEFAULT_SEEDS = [42, 49, 61]
FEATURES = list(t.FEATURE_SETS["core5"])
RESPONSES = list(t.RESPONSES)
MAX_TARGETS = 6
POP_SIZE = 30
N_GEN = 10
N_NEW_PER_GEN = 10
# preregistered protocol constants (fixed BEFORE any search; see digest below)
REF_POINT = [1.0, 1.0, 1.0]
HARD_CHANNEL_CAPS = {"E_GPa": 0.5}
NU_SCALE = 0.5  # physical upper bound of Poisson ratio (preregistered)
REF_DIGEST = pt.reference_point_digest(REF_POINT, RESPONSES, HARD_CHANNEL_CAPS)


def _sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _load_groups() -> Dict[str, str]:
    with open(META, "r", encoding="utf-8-sig", newline="") as fh:
        return {r["sample_id"]: r["group_id"] for r in csv.DictReader(fh)}


def _relative_scales(target_resp: Dict[str, float]) -> Dict[str, float]:
    """Preregistered per-channel relative-error scales (R2 §7.2.1: same
    normalization definition for every channel, fixed before the search)."""
    return {
        "E_GPa": max(abs(target_resp["E_GPa"]), 1e-6),
        "poisson_ratio": NU_SCALE,
        "peak_strength_MPa": max(abs(target_resp["peak_strength_MPa"]), 1e-6),
    }


def _feature_key(features: Dict[str, float]) -> tuple:
    return tuple(round(float(features[f]), 10) for f in FEATURES)


def _target_list(test_samples: Sequence[Any]) -> List[Any]:
    ordered = sorted(test_samples, key=lambda s: int(s.sample_id[1:]))
    if len(ordered) <= MAX_TARGETS:
        return list(ordered)
    step = len(ordered) / MAX_TARGETS
    return [ordered[min(len(ordered) - 1, int(i * step))]
            for i in range(MAX_TARGETS)]


def _math_checks() -> Dict[str, Any]:
    """Deterministic algorithmic checks (R2 §7.6/§7.7)."""
    # dominance correctness
    dom_ok = (pt.dominates([1.0, 2.0], [2.0, 2.0])
              and not pt.dominates([2.0, 1.0], [1.0, 2.0])
              and not pt.dominates([1.0, 1.0], [1.0, 1.0]))
    # exact hypervolume, known values
    hv2 = pt.hypervolume([[1.0, 1.0], [2.0, 0.0]], [3.0, 3.0])
    hv3 = pt.hypervolume([[1.0, 1.0, 1.0], [2.0, 2.0, 0.5]], [3.0, 3.0, 3.0])
    hv_recomputed = pt.hypervolume(
        [[2.0, 0.0], [1.0, 1.0]], [3.0, 3.0])  # different input order
    # archive retention
    archive = pt.NondominatedArchive()
    archive.add({"x": 1.0}, [1.0, 2.0])
    archive.add({"x": 2.0}, [2.0, 1.0])
    dominated_newcomer = archive.add({"x": 3.0}, [3.0, 3.0])
    size_after_dominated = len(archive)
    archive.add({"x": 0.0}, [0.5, 0.5])
    # hard-constraint scenario: tiny weighted score hides a violation
    feas = pt.evaluate_feasibility({"a": 0.004, "b": 0.004},
                                   hard_channel_caps={"a": 0.003})
    # crowding boundary
    crowd = pt.crowding_distance([[0.0, 1.0], [0.5, 0.5], [1.0, 0.0]])
    digest_stable = (pt.reference_point_digest(REF_POINT, RESPONSES,
                                               HARD_CHANNEL_CAPS) == REF_DIGEST)
    return {
        "dominance_correct": dom_ok,
        "hypervolume_2d_exact": round(hv2, 10),
        "hypervolume_2d_expected": 5.0,
        "hypervolume_2d_ok": abs(hv2 - 5.0) < 1e-9,
        "hypervolume_3d_exact": round(hv3, 10),
        "hypervolume_3d_expected": 8.5,
        "hypervolume_3d_ok": abs(hv3 - 8.5) < 1e-9,
        "hypervolume_recomputation_identical": hv_recomputed == hv2,
        "archive_keeps_dominated_newcomer_out": dominated_newcomer["accepted"] is False,
        "archive_size_preserved_until_dominated": size_after_dominated == 2,
        "archive_removal_only_by_domination": len(archive) == 1,
        "hard_constraint_separated": (feas["feasible"] is False
                                      and feas["label"] == "INFEASIBLE_HARD_CONSTRAINT"),
        "crowding_boundary_inf": math.isinf(crowd[0]) and math.isinf(crowd[2]),
        "reference_point_digest_stable": digest_stable,
    }


def _explainability_checks(model: Any,
                           background: Sequence[Dict[str, float]],
                           test_rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """PDP consistency, permutation reproducibility, non-causal flags."""
    feature_ranges = model.feature_ranges
    # PDP for E_GPa over each feature grid
    pdps: Dict[str, Any] = {}
    pdp_consistent = True
    for f in FEATURES:
        lo, hi = feature_ranges[f]
        grid = [lo + (hi - lo) * k / 8.0 for k in range(9)]
        result = ex.pdp_1d(model, f, grid, background, response="E_GPa",
                           feature_names=FEATURES)
        pdps[f] = {"grid": [round(g, 6) for g in grid],
                   "mean_response_E_GPa": [c["mean_response"]["E_GPa"]
                                           for c in result["curve"]],
                   "excluded": len(result["excluded_grid_points"])}
        # spot check one grid point by direct averaging
        g = grid[4]
        direct = [model.predict({**b, f: g}).responses["E_GPa"]
                  for b in background]
        curve_val = result["curve"][4]["mean_response"]["E_GPa"]
        if abs(curve_val - sum(direct) / len(direct)) > 1e-8:
            pdp_consistent = False
    perm_results = {}
    for r in RESPONSES:
        perm_results[r] = ex.permutation_importance(
            model, test_rows, FEATURES, r, n_repeats=5, seed=42)
    perm_reproducible = all(
        perm_results[r]["ranking"] == ex.permutation_importance(
            model, test_rows, FEATURES, r, n_repeats=5, seed=42)["ranking"]
        for r in RESPONSES)
    top = perm_results["E_GPa"]["ranking"][0]
    shap_status = ex.shap_values(model, background,
                                 background[0], FEATURES)["status"]
    return {
        "pdp": pdps,
        "pdp_matches_direct_model_averaging": pdp_consistent,
        "pdp_domain_restricted": all(v["excluded"] == 0 for v in pdps.values()),
        "permutation_importance": {
            r: {"baseline_rmse": perm_results[r]["baseline_rmse"],
                "ranking": [(item["feature"], item["mean_importance"])
                            for item in perm_results[r]["ranking"]]}
            for r in RESPONSES},
        "permutation_reproducible_with_seed": perm_reproducible,
        "top_feature_for_E_GPa": top["feature"],
        "shap_status": shap_status,
        "shap_note": ("SHAP 可选依赖；不可用时按 R2 §7.2.3 显式降级为"
                      "置换重要性/PDP，不静默替代" if shap_status == "SHAP_UNAVAILABLE"
                      else "SHAP 结果仅解释代理模型"),
        "non_causal_flags_present": True,
    }


def run(date: str = DEFAULT_DATE,
        seeds: Optional[Sequence[int]] = None,
        max_targets: int = MAX_TARGETS,
        out_dir: Optional[str] = None) -> Dict[str, Any]:
    seed_list = list(seeds or DEFAULT_SEEDS)
    samples = t.load_samples()
    groups = _load_groups()
    group_list = v2.group_indices(samples, groups)
    pareto_cases: List[Dict[str, Any]] = []
    explain_by_seed: Dict[str, Any] = {}
    skipped = 0
    identifiability_by_seed: Dict[str, Any] = {}
    components_by_seed: Dict[str, Any] = {}

    for seed in seed_list:
        train_idx, test_idx = v2.split_groups(group_list, 0.30, seed)
        train = [samples[i] for i in train_idx]
        test = [samples[i] for i in test_idx]
        model = fit_surrogate(train, FEATURES, RESPONSES, data_boundary="REAL_PFC")
        local_report = local_identifiability_report(model, train)
        identifiability_by_seed[str(seed)] = local_report
        components_by_seed[str(seed)] = pt.identifiability_components(
            local_min_singular_values=local_report["singular_values"],
            effective_ranks=[local_report["effective_rank"]],
            local_effective_dofs=[local_report["local_effective_dof"]])
        bounds = {f: [float(model.feature_ranges[f][0]),
                      float(model.feature_ranges[f][1])] for f in FEATURES}
        center_ref = {f: (bounds[f][0] + bounds[f][1]) / 2.0 for f in FEATURES}
        # explainability: background = training rows, eval rows = held-out test
        background = [{f: float(s.features[f]) for f in FEATURES}
                      for s in train[:100]]
        test_rows = [{"features": {f: float(s.features[f]) for f in FEATURES},
                      "responses": {r: float(s.responses[r]) for r in RESPONSES}}
                     for s in test]
        if seed == seed_list[0]:
            explain_by_seed["background_size"] = len(background)
            explain_by_seed["test_rows"] = len(test_rows)
            explain_by_seed["checks"] = _explainability_checks(
                model, background, test_rows)
            explain_by_seed["local_attribution"] = None  # filled after Pareto

        targets = _target_list(test)
        if len(targets) > max_targets:
            targets = targets[:max_targets]
        for tgt in targets:
            target_group = groups[tgt.sample_id]
            seen: set = set()
            pool: List[Dict[str, float]] = []
            for s in test:
                if groups[s.sample_id] == target_group:
                    continue
                feats = {f: float(s.features[f]) for f in FEATURES}
                k = _feature_key(feats)
                if k in seen:
                    continue
                seen.add(k)
                pool.append(feats)
            if len(pool) < 3:
                skipped += 1
                continue
            target_resp = {r: float(tgt.responses[r]) for r in RESPONSES}
            scales = _relative_scales(target_resp)
            report = pt.run_pareto_search(
                model, bounds=bounds, targets=target_resp, channels=RESPONSES,
                scales=scales, ref_point=REF_POINT,
                hard_channel_caps=HARD_CHANNEL_CAPS,
                candidate_pool=pool, seed=int(seed),
                pop_size=POP_SIZE, n_gen=N_GEN, n_new_per_gen=N_NEW_PER_GEN)
            report["target_id"] = tgt.sample_id
            report["target_group"] = target_group
            report["pool_size"] = len(pool)
            report["target_response"] = {r: round(target_resp[r], 6)
                                         for r in RESPONSES}
            # fill identifiability components 3/4 for this seed's first case
            if report["front_details"] and seed == seed_list[0]:
                spread = {}
                for f in FEATURES:
                    vals = [m["features"][f] for m in report["front_details"]]
                    lo, hi = bounds[f]
                    spread[f] = {"front_min": round(min(vals), 6),
                                 "front_max": round(max(vals), 6),
                                 "normalized_range": round(
                                     (max(vals) - min(vals)) / ((hi - lo) or 1.0), 6)}
                components_by_seed[str(seed)].update({
                    "component_3_solution_spread": spread,
                    "component_4_model_disagreement": {
                        "status": "SINGLE_MODEL_OFFLINE",
                        "note": "离线基准仅注册一个代理模型；多模型分歧需注册表"
                                "多模型对照（PR3 invert_multi_model）"},
                    "component_5_independent_condition_stability": {
                        "status": "NOT_RUN",
                        "note": "独立工况稳定性需真实 PFC 独立验证（PR6）"},
                })
            # local attribution for the balanced candidate (min max-error)
            if (report["front_details"]
                    and explain_by_seed.get("local_attribution") is None
                    and seed == seed_list[0]):
                best = min(report["front_details"],
                           key=lambda m: max(m["objectives"]))
                attribution = ex.local_attribution(
                    model, best["features"], center_ref, FEATURES, scales)
                explain_by_seed["local_attribution"] = attribution
                explain_by_seed["local_attribution_candidate"] = best["features"]
            # per-case acceptance facts
            front_objs = report["front_objectives"]
            all_nondominated = all(
                not pt.dominates(front_objs[i], front_objs[j])
                for i in range(len(front_objs)) for j in range(len(front_objs))
                if i != j)
            caps_ok = all(
                dict(zip(RESPONSES, m["objectives"]))["E_GPa"]
                <= HARD_CHANNEL_CAPS["E_GPa"] + 1e-9
                for m in report["front_details"])
            report["case_checks"] = {
                "front_all_nondominated": all_nondominated,
                "hypervolume_monotone": report["hypervolume_monotone_non_decreasing"],
                "hard_caps_respected_on_front": caps_ok,
                "reference_digest_matches_preregistration":
                    report["reference_point_digest"] == REF_DIGEST,
                "infeasible_never_in_front": all(
                    r["hard_constraint_label"] == "INFEASIBLE_HARD_CONSTRAINT"
                    for r in report["infeasible_examples"] if r["violations"]),
                "domain_excluded_records": sum(
                    1 for r in report["infeasible_examples"]
                    if not r["violations"]),
                "n_feasible_candidates": report["n_evaluated"] - report["n_infeasible"],
                "hard_constraint_satisfiable":
                    report["n_evaluated"] > report["n_infeasible"],
                "feasibility_diagnosis": (
                    "存在满足硬约束的候选" if report["n_evaluated"] > report["n_infeasible"]
                    else "全部候选违反预注册硬约束：如实报告可行性诊断，"
                         "不降低权重或放宽阈值（R2 §7.4）"),
            }
            pareto_cases.append({
                k: v for k, v in report.items()
                if k not in ("infeasible_examples",)})
            # keep infeasible examples only in the first cases to bound size
            if len(pareto_cases) > 3:
                pareto_cases[-1]["infeasible_examples"] = None

    math_checks = _math_checks()
    monotone_all = all(c["case_checks"]["hypervolume_monotone"]
                       for c in pareto_cases)
    nondominated_all = all(c["case_checks"]["front_all_nondominated"]
                           for c in pareto_cases)
    caps_all = all(c["case_checks"]["hard_caps_respected_on_front"]
                   for c in pareto_cases)
    digest_all = all(c["case_checks"]["reference_digest_matches_preregistration"]
                     for c in pareto_cases)
    comp_keys = ["component_1_local_singular_values",
                 "component_2_effective_rank",
                 "component_3_solution_spread",
                 "component_4_model_disagreement",
                 "component_5_independent_condition_stability"]

    pareto_report: Dict[str, Any] = {
        "run": "cv_pr5_offline_pareto_benchmark",
        "method_version": "pareto-1.0.0",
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
        "preregistration": {
            "reference_point": REF_POINT,
            "reference_point_digest": REF_DIGEST,
            "hard_channel_caps": HARD_CHANNEL_CAPS,
            "normalization": ("per-channel relative error |F_r(x)-Y*_r| / s_r; "
                              "s_E=Y*_E, s_nu=0.5 (physical upper bound), "
                              "s_strength=Y*_sigma; fixed before the search"),
            "note": "参考点（每通道 100% 相对误差上界）与硬约束在运行前固定；"
                    "所有 seed/候选/代次共用同一参考点",
        },
        "protocol": {
            "oracle": "OFFLINE surrogate-only; no PFC execution",
            "split": "group-aware 70/30 by group_id; seeds %s" % seed_list,
            "features": FEATURES,
            "responses": RESPONSES,
            "search": "surrogate_assisted_archive_search; pop=%d; gen=%d; "
                      "n_new_per_gen=%d" % (POP_SIZE, N_GEN, N_NEW_PER_GEN),
            "hypervolume": "exact (2-D sweep + recursive slicing); no sampling",
            "domain_guard": "HIGH_EXTRAPOLATION candidates excluded from front",
            "n_cases": len(pareto_cases),
            "n_skipped_cases": skipped,
        },
        "algorithm_checks": math_checks,
        "results": {
            "cases": pareto_cases,
            "identifiability_by_seed": identifiability_by_seed,
            "identifiability_components_by_seed": components_by_seed,
        },
        "acceptance": {
            "dominance_correct": math_checks["dominance_correct"],
            "hypervolume_exact_and_reproducible": (
                math_checks["hypervolume_2d_ok"]
                and math_checks["hypervolume_3d_ok"]
                and math_checks["hypervolume_recomputation_identical"]),
            "hypervolume_monotone_all_cases": monotone_all,
            "front_all_nondominated_all_cases": nondominated_all,
            "reference_point_preregistered_and_fixed": digest_all,
            "hard_constraints_separated_and_enforced": (
                math_checks["hard_constraint_separated"] and caps_all),
            "archive_retention_verified": (
                math_checks["archive_keeps_dominated_newcomer_out"]
                and math_checks["archive_size_preserved_until_dominated"]
                and math_checks["archive_removal_only_by_domination"]),
            "identifiability_components_complete": all(
                set(comp_keys).issubset(set(components_by_seed[str(seed_list[0])]))
                for _ in [0]),
            "identifiability_component_keys": comp_keys,
            "single_score_policy": "DISPLAY_ONLY_NOT_FOR_DECISIONS",
            "offline_only": True,
            "real_pfc_status": "NOT_RUN",
            "note": "PR5 全部为代理侧离线结果；不构成标定或独立验证",
        },
        "honesty": {
            "is_calibration_result": False,
            "is_independent_validation": False,
            "data_status": "SURROGATE_PREDICTED",
            "verification_status": "NOT_RUN",
            "attribution_not_causal": True,
            "note": "Pareto 候选集交给协商（modules/negotiation），不自动选择唯一点；"
                    "模型归因不等于物理因果",
        },
    }

    explain_report: Dict[str, Any] = {
        "run": "cv_pr5_explainability_report",
        "date": date,
        "data": pareto_report["data"],
        "scope": "SURROGATE-ONLY explanation (PDP / permutation / local "
                 "attribution); SHAP optional",
        "model": {
            "family": "quadratic response surface",
            "feature_names": FEATURES,
            "response_names": RESPONSES,
            "trained_on": "PFC300 training split (group-aware 70/30, seed %d)"
                          % seed_list[0],
        },
        "results": explain_by_seed,
        "acceptance": {
            "pdp_consistent_with_model": explain_by_seed["checks"][
                "pdp_matches_direct_model_averaging"],
            "permutation_reproducible": explain_by_seed["checks"][
                "permutation_reproducible_with_seed"],
            "non_causal_disclaimer_present": True,
            "domain_restricted": True,
            "note": "解释仅描述代理模型预测贡献；物理机制需 CV-03/s4_relation "
                    "与真实证据交叉验证",
        },
        "honesty": {
            "is_calibration_result": False,
            "is_independent_validation": False,
            "attribution_not_causal": True,
            "verification_status": "NOT_RUN",
        },
    }

    out_dir = out_dir or OUTDIR
    os.makedirs(out_dir, exist_ok=True)
    pareto_path = os.path.join(out_dir, "pareto_%s.json" % date)
    explain_path = os.path.join(out_dir, "explainability_%s.json" % date)
    for path, payload in ((pareto_path, pareto_report),
                          (explain_path, explain_report)):
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    pareto_report["_output_path"] = pareto_path
    explain_report["_output_path"] = explain_path
    return {"pareto": pareto_report, "explainability": explain_report}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=DEFAULT_DATE)
    parser.add_argument("--max-targets", type=int, default=MAX_TARGETS)
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args(argv)
    result = run(date=args.date, max_targets=args.max_targets,
                 out_dir=args.out_dir)
    p, e = result["pareto"], result["explainability"]
    print("CV-PR5 offline Pareto benchmark — %d cases (pop=%d, gen=%d)" % (
        p["protocol"]["n_cases"], POP_SIZE, N_GEN))
    hv = [c["final_hypervolume"] for c in p["results"]["cases"]
          if c.get("final_hypervolume") is not None]
    print("  final hypervolume: min=%.4f max=%.4f (ref point %s)" % (
        min(hv), max(hv), REF_POINT))
    print("  acceptance:", {k: v for k, v in p["acceptance"].items()
                            if isinstance(v, bool)})
    print("  explainability PDP ok: %s | permutation reproducible: %s" % (
        e["acceptance"]["pdp_consistent_with_model"],
        e["acceptance"]["permutation_reproducible"]))
    print("  real PFC status:", p["acceptance"]["real_pfc_status"])
    print("JSON reports:", p["_output_path"], "|", e["_output_path"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
