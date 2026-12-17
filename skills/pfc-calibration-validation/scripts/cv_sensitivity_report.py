#!/usr/bin/env python3
"""CV-PR1 executable acceptance: global sensitivity report on PFC300.

Runs three separated analysis spaces inside PR1 (R2 revision) for core5/full10
using the existing quadratic surrogate as the forward model:

  - independent parameter space: Morris + Saltelli/Jansen Sobol (first, total,
    true second-order) with raw estimates, bootstrap CI and convergence;
  - correlated parameter space: empirical conditional sensitivity + Shapley
    effects on the observed joint sample (standard Sobol is NOT applied there);
  - inverse identifiability space: PR0 Jacobian/SVD cross-check table.

Also writes collinearity diagnostics (VIF, PCA effective rank, max |r|). It
does NOT claim calibration or independent validation; PFC300 is a numerical
scan and the surrogate is only a model-based sensitivity surface.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402
from pfc_calibration import pr0_audit as p0  # noqa: E402
from pfc_calibration import sensitivity as sens  # noqa: E402
from pfc_calibration.surrogate import fit_surrogate  # noqa: E402

OUTDIR = os.path.join(t.ROOT, "assets", "reports")
META = os.path.join(t.ROOT, "training", "PFC300_metadata_v1_0.csv")
DEFAULT_DATE = "2026-12-16"
DEFAULT_SEEDS = [42, 49, 61]
RESPONSES = t.RESPONSES
INPUT_MODES = ["uniform_box", "observed_distribution"]


def _sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _load_groups() -> Dict[str, str]:
    if not os.path.exists(META):
        raise FileNotFoundError("缺少分组元数据: %s" % META)
    with open(META, "r", encoding="utf-8-sig", newline="") as fh:
        return {r["sample_id"]: r["group_id"] for r in csv.DictReader(fh)}


def _morris_stability(seed_results: Dict[str, Dict[str, Any]],
                      response_names: List[str]) -> Dict[str, Any]:
    """Kendall tau of mu* rankings/values across seeds, per response."""
    seeds = sorted(seed_results)
    if len(seeds) < 2:
        return {"seeds": seeds, "per_response": {}, "min_tau": None,
                "status": "INSUFFICIENT_SEEDS"}
    per_response: Dict[str, Any] = {}
    all_taus: List[float] = []
    for r in response_names:
        taus: List[float] = []
        features = seed_results[seeds[0]]["feature_names"]
        for i in range(len(seeds)):
            for j in range(i + 1, len(seeds)):
                a = seed_results[seeds[i]]["responses"][r]["mu_star"]
                b = seed_results[seeds[j]]["responses"][r]["mu_star"]
                tau = sens.kendall_tau([a[f] for f in features], [b[f] for f in features])
                taus.append(tau)
                all_taus.append(tau)
        per_response[r] = {
            "pairwise_tau": [round(v, 4) for v in taus],
            "min_tau": round(min(taus), 4) if taus else None,
            "mean_tau": round(sum(taus) / len(taus), 4) if taus else None,
            "pass_080": all(v >= 0.8 for v in taus) if taus else False,
        }
    min_tau = min(all_taus) if all_taus else None
    return {
        "seeds": seeds,
        "per_response": per_response,
        "min_tau": round(min_tau, 4) if min_tau is not None else None,
        "status": "PASS" if (min_tau is not None and min_tau >= 0.8) else "WARNING",
        "note": ("所有响应两两 seed 的 mu* 排序 Kendall tau >= 0.8"
                 if (min_tau is not None and min_tau >= 0.8)
                 else "部分响应的 Morris 排序对 seed 敏感；需扩大轨迹数或解释不稳定性"),
    }


def _variant_summary(result: Dict[str, Any], cross: Dict[str, Any],
                     metric_key: str, label: str) -> Dict[str, Any]:
    features = result["feature_names"]
    responses = result["response_names"]
    mean_metric: Dict[str, float] = {}
    for f in features:
        mean_metric[f] = round(
            sum(float(result["responses"][r][metric_key][f]) for r in responses)
            / len(responses), 6)
    cross_table = cross.get("cross_table", {})
    max_metric = max(mean_metric.values(), default=0.0)
    threshold = 0.05 if metric_key == "total_order" else max(0.05, 0.8 * max_metric)
    high = [f for f in features if mean_metric[f] >= threshold]
    recommended = [f for f in high
                   if cross_table.get(f, {}).get("pr0_verdict") != "UNIDENTIFIABLE"]
    if not recommended:
        recommended = sorted(features, key=lambda f: mean_metric[f], reverse=True)[
            :min(3, len(features))]
    sensitive_not_identifiable = [
        f for f in features
        if cross_table.get(f, {}).get("status") == "SENSITIVE_BUT_NOT_IDENTIFIABLE"
    ]
    return {
        "metric": metric_key,
        "analysis_label": label,
        f"mean_{metric_key}": mean_metric,
        "high_sensitivity_parameters": high,
        "recommended_calibration_subset": recommended,
        "sensitive_but_not_identifiable": sensitive_not_identifiable,
        "selection_rule": ("平均 %s >= %.3f 为高敏感；排除 PR0 判定为 "
                           "UNIDENTIFIABLE 的参数；若为空取前 3 名"
                           % (metric_key, threshold)),
        "note": "推荐子集只供标定参数子集/约束设计参考，不是标定结论",
    }


def run(dataset: str = "PFC300",
        date: str = DEFAULT_DATE,
        seeds: Optional[List[int]] = None,
        n_trajectories: int = 12,
        levels: int = 4,
        n_base_samples: int = 512,
        n_bootstrap: int = 50,
        out_path: Optional[str] = None) -> Dict[str, Any]:
    if dataset != "PFC300":
        raise ValueError("当前第一迭代仅支持 PFC300 数据集")
    seed_list = list(seeds or DEFAULT_SEEDS)
    samples = t.load_samples()
    groups = _load_groups()
    report: Dict[str, Any] = {
        "run": "cv_pr1_global_sensitivity_pfc300",
        "method_version": sens._METHOD_VERSION,
        "date": date,
        "data": {
            "dataset_id": "PFC300",
            "path": "training/PFC300.csv",
            "source": t.SOURCE,
            "n_samples": len(samples),
            "sha256": _sha256(t.DATA),
            "metadata_path": "training/PFC300_metadata_v1_0.csv",
            "metadata_sha256": _sha256(META),
            "n_groups": len(set(groups.values())),
            "fidelity": "NUMERICAL_PFC_SCAN",
            "data_boundary": "REAL_PFC",
            "groups_complete": all(s.sample_id in groups for s in samples),
        },
        "protocol": {
            "input_modes": INPUT_MODES,
            "analysis_spaces": {
                "independent_parameter_space": "Morris + Saltelli/Jansen Sobol (first, total, true second-order)",
                "correlated_parameter_space": "empirical conditional sensitivity + Shapley effects (kNN conditional expectation)",
                "inverse_identifiability": "PR0 Jacobian/SVD cross-check",
            },
            "standard_sobol_rejected_in_correlated_mode": True,
            "morris": {
                "n_trajectories": n_trajectories,
                "levels": levels,
                "seeds": seed_list,
            },
            "sobol": {
                "n_base_samples": n_base_samples,
                "n_bootstrap": n_bootstrap,
                "seed": seed_list[0],
            },
            "responses": list(RESPONSES),
            "feature_sets": list(t.FEATURE_SETS),
            "determinism": "fixed seed; standard-library random.Random",
        },
        "variants": {},
        "acceptance": {},
        "honesty": {
            "is_calibration": False,
            "is_inverse_identifiability": False,
            "is_independent_validation": False,
            "is_model_based_sensitivity": True,
            "is_causal_claim": False,
            "data_fidelity": "NUMERICAL_PFC_SCAN",
            "reason": ("全局敏感性基于 PFC300 上拟合的二次代理模型；"
                       "它描述声明输入分布下代理曲面的基本效应/方差分解，"
                       "不是真实材料标定、不是参数可辨识性证明，也不是因果结论。"),
        },
    }
    all_invariants_ok = True
    collinearity_documented = True
    svd_cross_present = True
    stability_records: List[Dict[str, Any]] = []
    determinism_checked = False

    for fs_name, feats in t.FEATURE_SETS.items():
        model = fit_surrogate(samples, list(feats), list(RESPONSES),
                              data_boundary="REAL_PFC")
        collinearity = sens.collinearity_diagnostics(samples, list(feats))
        variant: Dict[str, Any] = {
            "features": list(feats),
            "n_features": len(feats),
            "model_id": model.model_id,
            "training_data_hash": model.training_data_hash,
            "model_version": model.model_version,
            "feature_ranges": {k: list(v) for k, v in model.feature_ranges.items()},
            "collinearity": collinearity,
            "analysis_spaces": {
                "independent_parameter_space": ["morris", "sobol", "interactions"],
                "correlated_parameter_space": ["conditional_sensitivity",
                                               "shapley_effects"],
                "inverse_identifiability": ["identifiability_cross_check"],
            },
            "morris": {},
            "sobol": {},
            "interactions": {},
            "correlated_observed": {},
            "identifiability_cross_check": {},
            "recommended_subset": {},
        }
        # ---- independent parameter space: Morris + Sobol ----
        morris_by_seed: Dict[str, Dict[str, Any]] = {}
        for seed in seed_list:
            morris_by_seed[str(seed)] = sens.morris_screen(
                model, model.feature_ranges,
                n_trajectories=n_trajectories, levels=levels, seed=seed,
                input_mode="uniform_box", observed_samples=samples,
                responses=list(RESPONSES),
            )
        stability = _morris_stability(morris_by_seed, list(RESPONSES))
        stability_records.append({"variant": fs_name, "input_mode": "uniform_box",
                                  **stability})
        variant["morris"] = {
            "input_mode": "uniform_box",
            "primary": morris_by_seed[str(seed_list[0])],
            "stability": stability,
            "seed_results_summary": {
                s: {r: {"mu_star": block["responses"][r]["mu_star"],
                        "ranking": block["responses"][r]["ranking"]}
                    for r in RESPONSES}
                for s, block in morris_by_seed.items()
            },
        }
        sobol = sens.sobol_indices(
            model, model.feature_ranges,
            n_base_samples=n_base_samples, seed=seed_list[0],
            input_mode="uniform_box", observed_samples=samples,
            responses=list(RESPONSES), n_bootstrap=n_bootstrap,
            compute_second_order=True,
        )
        variant["sobol"] = sobol
        variant["interactions"] = {
            r: sens.interaction_matrix(sobol, r) for r in RESPONSES
        }
        cross_ind = sens.identifiability_cross_check(
            sobol, model, samples, response=None)
        variant["identifiability_cross_check"]["independent_parameter_space"] = cross_ind
        variant["recommended_subset"]["independent_parameter_space"] = _variant_summary(
            sobol, cross_ind, "total_order", "Sobol total-order")
        all_invariants_ok = all_invariants_ok and bool(
            sobol["invariants"]["evaluated_on_raw"]
            and sobol["invariants"]["clipped_display_ok"]
            and sobol["convergence"]["status"] == "CONVERGED")
        # ---- correlated parameter space: Shapley + conditional sensitivity ----
        conditional = sens.conditional_sensitivity(
            model, model.feature_ranges, samples,
            responses=list(RESPONSES), n_bins=4)
        shapley = sens.shapley_effects(
            model, model.feature_ranges, samples,
            responses=list(RESPONSES), n_eval=80, k_neighbors=5,
            n_bootstrap=max(5, min(20, n_bootstrap // 5)), seed=seed_list[0],
        )
        variant["correlated_observed"] = {
            "input_mode": "correlated_observed",
            "analysis_space": "correlated_parameter_space",
            "standard_sobol_applicable": False,
            "standard_sobol_rejection_reason": (
                "输入相关（PFC300 设计有效秩约 1.5、max|r|≈0.984），"
                "标准 Sobol 的独立输入假设不成立；改用 Shapley/条件敏感性"),
            "shapley": shapley,
            "conditional": conditional,
        }
        cross_corr = sens.identifiability_cross_check(
            shapley, model, samples, response=None)
        variant["identifiability_cross_check"]["correlated_parameter_space"] = cross_corr
        variant["recommended_subset"]["correlated_parameter_space"] = _variant_summary(
            shapley, cross_corr, "shapley_effects", "Shapley effects")
        collinearity_documented = collinearity_documented and (
            "multicollinearity_detected" in collinearity)
        svd_cross_present = svd_cross_present and all(
            bool(variant["identifiability_cross_check"][m].get("cross_table"))
            for m in ("independent_parameter_space", "correlated_parameter_space"))
        report["variants"][fs_name] = variant
        # Determinism spot check on the first variant (Morris, fixed seed).
        if not determinism_checked:
            a = sens.morris_screen(
                model, model.feature_ranges,
                n_trajectories=min(4, n_trajectories), levels=levels,
                seed=seed_list[0], input_mode="uniform_box",
                observed_samples=samples, responses=list(RESPONSES),
            )
            b = sens.morris_screen(
                model, model.feature_ranges,
                n_trajectories=min(4, n_trajectories), levels=levels,
                seed=seed_list[0], input_mode="uniform_box",
                observed_samples=samples, responses=list(RESPONSES),
            )
            determinism_checked = (
                json.dumps(a, sort_keys=True, ensure_ascii=False)
                == json.dumps(b, sort_keys=True, ensure_ascii=False)
            )

    stability_status = ("PASS"
                        if stability_records and all(r["status"] == "PASS" for r in stability_records)
                        else "WARNING")
    gate_pass = bool(all_invariants_ok and determinism_checked
                     and collinearity_documented and svd_cross_present)
    shapley_reported = all(
        isinstance(v.get("correlated_observed", {}).get("shapley", {}).get("responses"), dict)
        for v in report["variants"].values())
    conditional_reported = all(
        isinstance(v.get("correlated_observed", {}).get("conditional", {}).get("responses"), dict)
        for v in report["variants"].values())
    second_order_reported = all(
        all("second_order" in blk and "second_order_method" in blk
            for blk in v["sobol"]["responses"].values())
        for v in report["variants"].values())
    report["acceptance"] = {
        "sobol_raw_diagnostics_ok": all_invariants_ok,
        "sobol_invariants_ok": all_invariants_ok,
        "determinism_checked": determinism_checked,
        "collinearity_documented": collinearity_documented,
        "svd_cross_check_present": svd_cross_present,
        "shapley_reported": shapley_reported,
        "conditional_sensitivity_reported": conditional_reported,
        "second_order_sobol_reported": second_order_reported,
        "morris_stability": {
            "status": stability_status,
            "details": stability_records,
        },
        "gate": {
            "status": "PASS" if gate_pass else "FAIL",
            "note": ("硬门禁为基于 raw+Sobol 收敛/SVD 交叉核验/相关空间 Shapley 与条件"
                     "敏感性/确定性/共线性记录；裁剪后的 Sobol 值不单独判 PASS；"
                     "Morris 稳定性单独报告，低于 0.8 时给出不稳定性说明而非隐藏"),
        },
    }
    if out_path is None:
        out_path = os.path.join(OUTDIR, "sensitivity_%s.json" % date)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    report["_output_path"] = out_path
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="PFC300")
    parser.add_argument("--date", default=DEFAULT_DATE)
    parser.add_argument("--out", default=None)
    parser.add_argument("--n-base-samples", type=int, default=512)
    parser.add_argument("--n-bootstrap", type=int, default=50)
    parser.add_argument("--n-trajectories", type=int, default=12)
    parser.add_argument("--levels", type=int, default=4)
    args = parser.parse_args(argv)
    report = run(dataset=args.dataset, date=args.date,
                 n_trajectories=args.n_trajectories, levels=args.levels,
                 n_base_samples=args.n_base_samples,
                 n_bootstrap=args.n_bootstrap, out_path=args.out)
    print("PR1 sensitivity report — %d samples, %d groups" % (
        report["data"]["n_samples"], report["data"]["n_groups"]))
    for name, variant in report["variants"].items():
        print("\n[%s] collinearity: max|r|=%.3f eff_rank=%.3f max_vif=%s" % (
            name, variant["collinearity"]["max_abs_correlation"],
            variant["collinearity"]["effective_rank"],
            variant["collinearity"]["max_vif"]))
        for space in ("independent_parameter_space", "correlated_parameter_space"):
            subset = variant["recommended_subset"][space]
            print("  %s recommended=%s" % (space, subset["recommended_calibration_subset"]))
            print("    sensitive-but-not-identifiable=%s" % (
                subset["sensitive_but_not_identifiable"],))
    print("\nacceptance:", json.dumps(
        {k: report["acceptance"][k] for k in
         ("sobol_raw_diagnostics_ok", "determinism_checked",
          "collinearity_documented", "svd_cross_check_present",
          "shapley_reported", "conditional_sensitivity_reported",
          "second_order_sobol_reported")},
        ensure_ascii=False))
    print("gate:", report["acceptance"]["gate"]["status"],
          "morris_stability:", report["acceptance"]["morris_stability"]["status"])
    print("JSON:", report["_output_path"])
    return 0 if report["acceptance"]["gate"]["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
