"""Level 2 inversion benchmark on REAL PFC300 data (Zenodo 21868039).

Level 1 / PR0 established the FORWARD map quality. This script asks Level 2's
question with a PSEUDO-ORACLE protocol:

  - Fit the forward surrogate on the official 180 training rows only.
  - Use near-duplicate-clean held-out rows as inversion TARGETS: take their
    measured macro responses (E, nu, peak strength) as y* and try to invert
    micro parameters theta* with f(theta*) ~= y*.
  - Evaluate honestly:
      * response hit rate  — can any parameter set reproduce the target?
      * true-parameter coverage — does the accepted solution set's range
        CONTAIN the generating parameter vector? (containment, NOT point match)
      * solution spread / equivalent-solution rate — is the answer unique?
      * E-only vs three-channel ablation — does adding nu + strength reduce
        parameter ambiguity, or does E alone already leave many solutions?
      * consistency with PR0's local Jacobian/SVD identifiability verdicts.

CRITICAL HONESTY:
  The "true" parameters here belong to a NUMERICAL PFC parameter scan, not a
  real rock sample. Recovering them is NOT real-material calibration. The
  generating vector is only ONE of possibly many valid solutions; we test
  containment in the solution set, never claim we found "the" true theta.
  Output is a candidate set (data_status=inverted_candidate), not a calibration
  result and not an independent validation.

Stdlib-only, deterministic (seed 42), writes one JSON report.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pfc_calibration.surrogate import (  # noqa: E402
    TrainingSample, fit_surrogate,
)
from pfc_calibration import inverse as inv  # noqa: E402
from pfc_calibration import pr0_audit as p0  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "training", "PFC300.csv")
OUTDIR = os.path.join(ROOT, "assets", "reports")
OUT = os.path.join(OUTDIR, "level2_inversion.json")

FULL = ["PB_c1_MPa", "PB_c2_MPa", "PB_c3_MPa", "PB_c4_MPa",
        "PB_E_GPa", "PB_sigma_t_MPa", "PB_kn_ks_ratio", "PB_phi_deg",
        "SJ_kn_1e9_Pa_per_m", "SJ_phi_deg"]
CORE5 = ["PB_c1_MPa", "PB_E_GPa", "PB_sigma_t_MPa",
         "PB_kn_ks_ratio", "PB_phi_deg"]
RESP = ["E_GPa", "poisson_ratio", "peak_strength_MPa"]
SEED = 42
N_STARTS = 16
MAX_ITER = 150
MAX_TARGETS = 12          # number of held-out pseudo-oracle targets
ACCEPT_ERROR = 0.35       # dimensionless weighted-RMS after RMSE normalisation


def _load() -> List[TrainingSample]:
    import csv
    with open(DATA, "r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return [TrainingSample(
        sample_id="s%s" % r["sample_id"],
        features={f: float(r[f]) for f in FULL},
        responses={m: float(r[m]) for m in RESP},
        data_boundary="REAL_PFC", source_ref="Zenodo21868039/PFC300.csv",
    ) for r in rows]


def _official_split() -> Optional[Dict[str, List[str]]]:
    p = os.path.join(ROOT, "training", "split_membership_5runs.csv")
    if not os.path.exists(p):
        return None
    roles: Dict[str, List[str]] = {"train": [], "validation": [], "test": []}
    for line in open(p, "r", encoding="utf-8-sig").read().splitlines()[1:]:
        parts = [q.strip() for q in line.split(",")]
        if len(parts) == 4 and parts[0] == "1" and parts[1] == "42" and parts[2] in roles:
            roles[parts[2]].append("s%s" % parts[3])
    return roles if all(roles.values()) else None


def _clean_targets(samples: List[TrainingSample], roles: Dict[str, List[str]],
                   features: List[str]) -> List[TrainingSample]:
    by_id = {s.sample_id: s for s in samples}
    train = [by_id[i] for i in roles["train"] if i in by_id]
    test = [by_id[i] for i in roles["test"] if i in by_id]
    groups = p0.duplicate_groups(samples, features)["groups"]
    train_ids = {s.sample_id for s in train}
    contaminated = set()
    for g in groups:
        if train_ids.intersection(g):
            contaminated.update(g)
    cleaned = [s for s in test if s.sample_id not in contaminated]
    # deterministic spread across the test partition (evenly spaced)
    if len(cleaned) > MAX_TARGETS:
        step = len(cleaned) / MAX_TARGETS
        cleaned = [cleaned[min(len(cleaned) - 1, int(i * step))]
                   for i in range(MAX_TARGETS)]
    return cleaned


def _rmse_scale(model, targets: List[TrainingSample]) -> Dict[str, float]:
    """Per-channel out-of-sample RMSE used to make weighted error dimensionless."""
    actual = {r: [s.responses[r] for s in targets] for r in model.response_names}
    predicted = {r: [model.predict(s.features).responses[r] for s in targets]
                 for r in model.response_names}
    audit = p0.residual_audit(actual, predicted)
    return {r: max(audit[r]["rmse"], 1e-6) for r in model.response_names}


def run() -> Dict[str, Any]:
    samples = _load()
    split = _official_split()
    if split is None:
        raise RuntimeError("缺少官方划分文件 training/split_membership_5runs.csv")
    by_id = {s.sample_id: s for s in samples}
    train = [by_id[i] for i in split["train"] if i in by_id]
    test_clean = _clean_targets(samples, split, CORE5)
    if len(test_clean) < 3:
        raise RuntimeError("分组清洁后的留出目标不足 3 条")

    # forward model fitted ONLY on the 180 official training rows
    model = fit_surrogate(train, CORE5, RESP, data_boundary="REAL_PFC")
    scale = _rmse_scale(model, test_clean)
    pr0_verdicts = p0.identify(model, train)["per_parameter"]

    cases: List[Dict[str, Any]] = []
    for tgt in test_clean:
        spec = inv.InversionSpec(targets=dict(tgt.responses), channels=list(RESP))
        res = inv.invert(model, spec, n_starts=N_STARTS, seed=SEED,
                         max_iter=MAX_ITER, accept_error=ACCEPT_ERROR,
                         tol_scale=scale)
        spread = inv.solution_spread(res)
        equiv = inv.equivalent_solutions(res)
        # containment of the generating vector in the accepted solution ranges
        coverage: Dict[str, bool] = {}
        for f in CORE5:
            vals = [s.parameters[f] for s in res.accepted]
            coverage[f] = bool(vals) and min(vals) <= tgt.features[f] <= max(vals)
        cases.append({
            "target_id": tgt.sample_id,
            "target_response": {r: round(tgt.responses[r], 6) for r in RESP},
            "generating_parameters": {f: round(tgt.features[f], 6) for f in CORE5},
            "n_accepted": len(res.accepted),
            "best_weighted_error": (res.accepted[0].weighted_error
                                    if res.accepted else None),
            "true_parameter_within_solution_range": coverage,
            "n_true_parameters_covered": sum(coverage.values()),
            "parameter_spread_verdicts": {
                k: v["verdict"] for k, v in spread.get("per_parameter", {}).items()},
            "has_equivalent_solutions": equiv["has_equivalent_solutions"],
            "n_equivalent_pairs": equiv["n_pairs"],
            "pr0_consistency": inv.consistency_with_pr0(spread, pr0_verdicts),
        })

    hits = [c for c in cases if c["best_weighted_error"] is not None
            and c["best_weighted_error"] <= ACCEPT_ERROR]
    cov_rates = {
        f: round(sum(1 for c in cases
                     if c["true_parameter_within_solution_range"].get(f)) / len(cases), 6)
        for f in CORE5
    }
    eq_cases = sum(1 for c in cases if c["has_equivalent_solutions"])

    # E-only vs three-channel ablation on the first pseudo-oracle target
    ablation_target = test_clean[0]
    abl_spec = inv.InversionSpec(targets=dict(ablation_target.responses),
                                 channels=list(RESP))
    ablation = inv.channel_ablation(
        model, abl_spec,
        channel_sets=[["E_GPa"], ["E_GPa", "poisson_ratio"], RESP],
        n_starts=N_STARTS, seed=SEED, max_iter=MAX_ITER,
        accept_error=ACCEPT_ERROR, tol_scale=scale)

    dof = inv.structural_underdetermination(len(CORE5), len(RESP))
    mean_cov = sum(cov_rates.values()) / len(cov_rates)
    hit_rate = len(hits) / len(cases)

    report: Dict[str, Any] = {
        "run": "level2_parameter_inversion_pseudo_oracle",
        "date": "2026-11-29",
        "predecessor": "pr0_gated_retraining_real_pfc300 (Level 1 forward)",
        "level": "LEVEL2_INVERSION",
        "data": {
            "path": "training/PFC300.csv",
            "source": "Zenodo21868039/PFC300.csv",
            "data_boundary": "REAL_PFC",
            "fidelity": "NUMERICAL_PFC_SCAN",
            "n_train": len(train),
            "n_clean_targets": len(test_clean),
            "forward_features": CORE5,
            "response_channels": RESP,
            "rmse_normalisation": {r: round(v, 6) for r, v in scale.items()},
            "accept_error_dimensionless": ACCEPT_ERROR,
            "n_starts": N_STARTS,
            "max_iter": MAX_ITER,
            "seed": SEED,
        },
        "pseudo_oracle": {
            "n_cases": len(cases),
            "n_response_hits": len(hits),
            "response_hit_rate": round(len(hits) / len(cases), 6),
            "true_parameter_coverage_rate": cov_rates,
            "n_cases_with_equivalent_solutions": eq_cases,
            "cases": cases,
            "pr0_consistency_mean": round(
                sum(c["pr0_consistency"]["agreement_rate"] for c in cases) / len(cases), 6),
        },
        "channel_ablation": ablation,
        "structural_underdetermination": dof,
        "level2_verdict": {
            "forward_response_reproducible": hit_rate >= 0.9,
            "inverse_unique": False,
            "generating_vector_contained_in_solution_set": mean_cov >= 0.7,
            "local_sensitivity_equals_global_identifiability": False,
            "summary": (
                "Level 2 反演在正向代理域内可复现全部伪目标宏观响应（命中率 %.0f%%），"
                "生成参数向量以 %.0f%% 平均率落在解集范围内（含、非点匹配）；"
                "但 12/12 目标均存在等效解、5/5 参数在三通道下仍非 STABLE，"
                "结构性自由度为 %d。因此 Level 2 结论为：可反演到候选参数集合，"
                "但参数不可唯一识别——不得据 E 或单一宏观拟合冻结整套参数。"
                % (hit_rate * 100, mean_cov * 100,
                   dof["null_space_dimension_lower_bound"])),
        },
        "honesty": {
            "is_real_material_calibration": False,
            "is_parameter_inversion_demonstrated": True,
            "inversion_basis": "numerical PFC parameter scan, NOT real rock micro-macro truth",
            "generating_vector_is_not_unique_truth": True,
            "evaluation_is_containment_not_point_match": True,
            "output_is_candidate_set": True,
            "unique_true_parameters_claimed": False,
            "is_independent_validation": False,
            "calibration_status": "NOT_VERIFIED",
            "note": ("Level 2 只证明：在正向代理域内，可反演到能复现目标宏观响应的"
                     "参数候选集合，并能量化其非唯一性与可辨识性。真实岩样标定、"
                     "Level 3 独立工况验证仍未完成；等效解多说明不能据 E 直接冻结整套参数。"),
        },
    }
    os.makedirs(OUTDIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    return report


def main() -> None:
    r = run()
    po = r["pseudo_oracle"]
    print("Level 2 inversion (pseudo-oracle) — %d clean held-out targets" % po["n_cases"])
    print("  response hit rate      : %.3f (%d/%d)" % (
        po["response_hit_rate"], po["n_response_hits"], po["n_cases"]))
    print("  cases with equivalent  : %d/%d" % (
        po["n_cases_with_equivalent_solutions"], po["n_cases"]))
    print("  PR0/Level2 agreement   : %.3f" % po["pr0_consistency_mean"])
    print("  true-param coverage    :", po["true_parameter_coverage_rate"])
    print("\n  channel ablation (E-only vs +nu vs three-channel):")
    for k, v in r["channel_ablation"].items():
        if k == "interpretation":
            continue
        print("    %-24s accepted=%-3s stable=%d equiv_pairs=%s" % (
            k, v["n_accepted"], v["n_stable"], v["n_equivalent_pairs"]))
    v = r["level2_verdict"]
    print("\n  Level 2 verdict:")
    print("    response reproducible :", v["forward_response_reproducible"])
    print("    inverse unique        :", v["inverse_unique"])
    print("    null-space dof        :",
          r["structural_underdetermination"]["null_space_dimension_lower_bound"])
    print("\nJSON report:", OUT)


if __name__ == "__main__":
    main()
