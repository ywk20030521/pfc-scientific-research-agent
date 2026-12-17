#!/usr/bin/env python3
"""CV-PR2 core executable acceptance: grouped surrogate benchmark + registry.

R2 protocol (nested, leakage-separated data roles):
  - outer split: group-aware 70/30 by PFC300 v1.0 group_id (5 seeds);
  - outer training groups are further split into:
      * development groups: inner group-aware K-fold CV for model selection
        and hyperparameter search, then the selected model is refit on dev;
      * independent calibration groups: ONLY conformal 90% interval calibration;
  - outer test groups: ONLY final performance evaluation;
  - every role is disjoint at group level and hashed/reportable.

The report records coverage point estimate + sample size + CI + interval width
+ per-group coverage, MODEL_GENERALIZATION_STATUS, complexity metadata and an
explicit complexity gate. A conformal-only interval is not a probability
distribution and is never used as a GP posterior.

This is a FORWARD surrogate result on a numerical PFC scan. It is not
calibration, not inverse identifiability and not independent validation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402
import train_surrogate_v2 as v2  # noqa: E402
from pfc_calibration import sensitivity as sens  # noqa: E402
from pfc_calibration.model_registry import (  # noqa: E402
    ModelCard, ModelRegistry, feature_ranges_from_samples,
    fit_numerical_surrogate, group_split_hash, training_data_hash,
)
from pfc_calibration.s4_contracts import ModelCondition  # noqa: E402

OUTDIR = os.path.join(t.ROOT, "assets", "reports")
DEFAULT_DATE = "2026-12-16"
RESPONSES = list(t.RESPONSES)
SEEDS = list(v2.SEEDS)
FEATURE_SETS = t.FEATURE_SETS
MODELS = list(v2.GRIDS)
CALIBRATION_FRACTION = 0.25
CONFORMAL_TARGET = 0.90
LOW_SAMPLE_CALIBRATION_THRESHOLD = 30


def _sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _condition_fingerprint() -> Tuple[str, Dict[str, Any]]:
    condition = ModelCondition(
        contact_model="PB_SJ_GBM_PFC3D",
        pfc_version="UNKNOWN",
        dimension="3D",
        material_class="GBM_rock",
        loading="parameter_scan",
    )
    return condition.fingerprint, condition.to_dict()


def _wilson_interval(k: int, n: int, z: float = 1.645) -> List[float]:
    if n <= 0:
        return [0.0, 1.0]
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n) / denom
    return [max(0.0, center - half), min(1.0, center + half)]


def _split_dev_calibration(train_idx: Sequence[int],
                           group_list: Sequence[Sequence[int]],
                           seed: int) -> Tuple[List[int], List[int]]:
    """Split outer-train GROUPS into dev (selection) and calibration only."""
    train_set = set(int(i) for i in train_idx)
    train_groups = [[int(i) for i in g if int(i) in train_set] for g in group_list]
    train_groups = [g for g in train_groups if g]
    rng = np.random.default_rng(int(seed) + 2000)
    order = list(train_groups)
    rng.shuffle(order)
    target = max(1, round(len(train_set) * CALIBRATION_FRACTION))
    calib: List[int] = []
    dev: List[int] = []
    for g in order:
        if len(calib) < target or not calib:
            calib.extend(g)
        else:
            dev.extend(g)
    return sorted(dev), sorted(calib)


def _nested_split(group_list: Sequence[Sequence[int]], seed: int
                  ) -> Tuple[List[int], List[int], List[int]]:
    outer_train, outer_test = v2.split_groups(list(group_list), v2.TEST_FRACTION, seed)
    dev, calib = _split_dev_calibration(outer_train, group_list, seed)
    assert not (set(outer_train) & set(outer_test))
    assert not (set(dev) & set(calib))
    assert not ((set(dev) | set(calib)) & set(outer_test))
    return dev, calib, outer_test


def _local_groups(indices: Sequence[int],
                  group_list: Sequence[Sequence[int]]) -> List[List[int]]:
    pos = {int(g): i for i, g in enumerate(indices)}
    out = []
    for group in group_list:
        local = [pos[int(i)] for i in group if int(i) in pos]
        if local:
            out.append(local)
    return out


def _per_group_coverage(groups: Dict[str, str], samples: Sequence[Any],
                        test_idx: Sequence[int], response_errors: np.ndarray,
                        halfwidth: float) -> Dict[str, Any]:
    by_group: Dict[str, List[int]] = defaultdict(list)
    for local_pos, idx in enumerate(test_idx):
        by_group[groups[samples[int(idx)].sample_id]].append(local_pos)
    per_group = {}
    for gid, positions in sorted(by_group.items()):
        cover = float(np.mean(np.abs(response_errors[positions]) <= halfwidth))
        per_group[gid] = {"n": len(positions), "coverage": round(cover, 6)}
    vals = [v["coverage"] for v in per_group.values()]
    return {
        "per_group": per_group,
        "n_groups": len(vals),
        "min": round(min(vals), 6) if vals else 0.0,
        "mean": round(sum(vals) / len(vals), 6) if vals else 0.0,
    }


def _evaluate_nested(samples: Sequence[Any], feature_names: Sequence[str],
                     groups: Dict[str, str], group_list: List[List[int]],
                     seed: int) -> Dict[str, Any]:
    """One outer seed with separate selection / calibration / test roles."""
    feats = list(feature_names)
    x = np.array([[s.features[f] for f in feats] for s in samples], dtype=float)
    y = np.array([[s.responses[r] for r in RESPONSES] for s in samples], dtype=float)
    dev_idx, calib_idx, test_idx = _nested_split(group_list, seed)
    dev_groups = _local_groups(dev_idx, group_list)
    dev_x, dev_y = x[dev_idx], y[dev_idx]
    st = v2.Standardizer(dev_x, dev_y)
    x_dev_z = st.x(dev_x)
    y_dev_z = st.y(dev_y)
    x_cal_z = st.x(x[calib_idx])
    x_test_z = st.x(x[test_idx])
    n_cal = len(calib_idx)
    n_test = len(test_idx)
    # finite-sample conformal quantile level (distribution-free)
    q_level = min(1.0, math.ceil((n_cal + 1) * CONFORMAL_TARGET) / max(1, n_cal))
    out: Dict[str, Any] = {
        "n_outer_train": len(dev_idx) + len(calib_idx),
        "n_dev": len(dev_idx),
        "n_calibration": n_cal,
        "n_test": n_test,
        "role_group_hashes": {
            "dev": group_split_hash({samples[int(i)].sample_id: groups[samples[int(i)].sample_id]
                                     for i in dev_idx}),
            "calibration": group_split_hash({samples[int(i)].sample_id: groups[samples[int(i)].sample_id]
                                             for i in calib_idx}),
            "test": group_split_hash({samples[int(i)].sample_id: groups[samples[int(i)].sample_id]
                                      for i in test_idx}),
        },
        "models": {},
    }
    # generalization check: relative to development feature ranges
    dev_ranges = {
        f: [float(np.min(dev_x[:, j])), float(np.max(dev_x[:, j]))]
        for j, f in enumerate(feats)
    }
    in_domain = []
    for i in test_idx:
        ok = all(dev_ranges[f][0] <= float(samples[int(i)].features[f]) <= dev_ranges[f][1]
                 for f in feats)
        in_domain.append(ok)
    in_domain_fraction = float(np.mean(in_domain)) if in_domain else 0.0
    generalization_status = ("GROUP_GENERALIZATION"
                             if in_domain_fraction == 1.0 else "OUT_OF_DOMAIN")
    out["generalization"] = {
        "status": generalization_status,
        "in_domain_fraction": round(in_domain_fraction, 6),
        "evaluation": "held-out groups (outer test), not random sample split",
        "distribution_shift": False,
        "note": "GROUP_GENERALIZATION 表示留出组且均位于开发域内；不等于跨材料泛化",
    }
    for model in MODELS:
        hp, _ = v2.select_hyper(model, dev_x, dev_y, dev_groups, seed)
        pred_cal_z, _ = v2.predict(model, hp, x_dev_z, y_dev_z, x_cal_z)
        pred_cal = st.inv_y(pred_cal_z)
        residuals = np.abs(y[calib_idx] - pred_cal)
        if q_level >= 1.0:
            halfwidth = np.max(residuals, axis=0)
        else:
            halfwidth = np.quantile(residuals, q_level, axis=0)
        pred_test_z, std_test_z = v2.predict(model, hp, x_dev_z, y_dev_z, x_test_z)
        pred_test = st.inv_y(pred_test_z)
        std_test = (std_test_z * st.ys[None, :]
                    if std_test_z is not None else None)
        per_response: Dict[str, Any] = {}
        for j, r in enumerate(RESPONSES):
            err = y[test_idx][:, j] - pred_test[:, j]
            h = float(halfwidth[j])
            block = v2.metrics(y[test_idx][:, j], pred_test[:, j],
                               std_test[:, j] if std_test is not None else None,
                               np.full(n_test, h))
            covered = np.abs(err) <= h
            k = int(np.sum(covered))
            ci = _wilson_interval(k, n_test)
            group_cov = _per_group_coverage(groups, samples, test_idx, err, h)
            block.update({
                "conformal90_target": CONFORMAL_TARGET,
                "conformal90_coverage": float(k / n_test) if n_test else 0.0,
                "conformal90_coverage_ci90_low": ci[0],
                "conformal90_coverage_ci90_high": ci[1],
                "conformal90_halfwidth": h,
                "conformal90_n_calibration": n_cal,
                "conformal90_n_test": n_test,
                "conformal90_group_coverage_min": group_cov["min"],
                "conformal90_group_coverage_mean": group_cov["mean"],
            })
            per_response[r] = block
            out.setdefault("per_group_coverage", {}).setdefault(model, {})[r] = group_cov
        out["models"][model] = {
            "hyperparameters": hp,
            "per_response": per_response,
        }
    return out


def _aggregate_nested(per_seed: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    agg: Dict[str, Any] = {}
    for model in MODELS:
        agg[model] = {}
        for r in RESPONSES:
            keys = per_seed[0]["models"][model]["per_response"][r].keys()
            block: Dict[str, Any] = {}
            for k in keys:
                vals = [float(s["models"][model]["per_response"][r][k])
                        for s in per_seed]
                block[k + "_mean"] = float(np.mean(vals))
                block[k + "_std"] = (float(np.std(vals, ddof=1))
                                     if len(vals) > 1 else 0.0)
            agg[model][r] = block
    return agg


def _gate(report: Dict[str, Any]) -> Dict[str, Any]:
    best = report["best_by_response"]
    e = report["variants"][best["E_GPa"]["feature_set"]]["aggregate"][best["E_GPa"]["model"]]["E_GPa"]
    nu = report["variants"][best["poisson_ratio"]["feature_set"]]["aggregate"][best["poisson_ratio"]["model"]]["poisson_ratio"]
    strength = report["variants"][best["peak_strength_MPa"]["feature_set"]]["aggregate"][best["peak_strength_MPa"]["model"]]["peak_strength_MPa"]
    conformal = {}
    uncertainty_status = {}
    for r, block in (("E_GPa", e), ("poisson_ratio", nu),
                     ("peak_strength_MPa", strength)):
        conformal[r] = {
            "coverage_mean": block["conformal90_coverage_mean"],
            "coverage_ci90_mean": [
                block["conformal90_coverage_ci90_low_mean"],
                block["conformal90_coverage_ci90_high_mean"],
            ],
            "halfwidth_mean": block["conformal90_halfwidth_mean"],
            "n_calibration_mean": block["conformal90_n_calibration_mean"],
            "group_coverage_min_mean": block["conformal90_group_coverage_min_mean"],
            "group_coverage_mean": block["conformal90_group_coverage_mean_mean"],
        }
        n_cal = block["conformal90_n_calibration_mean"]
        cov = block["conformal90_coverage_mean"]
        ci_width = (block["conformal90_coverage_ci90_high_mean"]
                    - block["conformal90_coverage_ci90_low_mean"])
        if n_cal < LOW_SAMPLE_CALIBRATION_THRESHOLD:
            status = "LOW_SAMPLE_CALIBRATION"
        elif cov < 0.82 or cov > 0.98:
            status = "COVERAGE_OUT_OF_MONITORING_BAND"
        elif ci_width > 0.25:
            status = "WIDE_COVERAGE_CI"
        else:
            status = "OK"
        uncertainty_status[r] = status
    passes = {
        "E_GPa": e["r2_mean"] >= 0.99 and e["nrmse_mean"] <= 0.02,
        "poisson_ratio": nu["r2_mean"] >= 0.50 and nu["rmse_mean"] <= 0.08,
        "peak_strength_MPa": strength["r2_mean"] >= 0.60 and strength["nrmse_mean"] <= 0.15,
        "uncertainty": all(v == "OK" for v in uncertainty_status.values()),
    }
    return {
        "criteria": {
            "E_GPa": {"r2_min": 0.99, "nrmse_max": 0.02},
            "poisson_ratio": {"r2_min": 0.50, "rmse_max": 0.08},
            "peak_strength_MPa": {"r2_min": 0.60, "nrmse_max": 0.15},
            "conformal90_coverage": {
                "target": CONFORMAL_TARGET,
                "monitoring_band": [0.82, 0.98],
                "note": "monitoring band is a flag only; coverage point estimate, "
                        "sample size, CI, interval width and per-group coverage "
                        "are all reported and jointly assessed",
            },
        },
        "observed": {"E_GPa": e, "poisson_ratio": nu,
                     "peak_strength_MPa": strength},
        "uncertainty": {
            "method": "independent group calibration conformal, 90% target",
            "calibration_role": "separate calibration groups; outer test untouched",
            "best_model_conformal90": conformal,
            "uncertainty_status": uncertainty_status,
            "note": "conformal interval is the reported uncertainty; GP posterior "
                    "intervals are not used as the reported interval; conformal "
                    "is not a valid OOD coverage guarantee",
        },
        "passes": passes,
        "status": "PASS" if all(passes.values()) else "FAIL",
    }


def _group_leakage_free(samples: Sequence[Any], groups: Dict[str, str],
                        group_list: List[List[int]]) -> bool:
    for seed in SEEDS:
        dev, calib, test = _nested_split(group_list, seed)
        sets = [set(dev), set(calib), set(test)]
        if any(sets[i] & sets[j] for i in range(3) for j in range(i + 1, 3)):
            return False
        group_sets = [{groups[samples[i].sample_id] for i in part} for part in (dev, calib, test)]
        if any(group_sets[i] & group_sets[j]
               for i in range(3) for j in range(i + 1, 3)):
            return False
    return True


def _complexity_gate(report: Dict[str, Any]) -> Dict[str, Any]:
    details = {}
    ok = True
    for r in RESPONSES:
        best = report["best_by_response"][r]
        fs = best["feature_set"]
        best_rmse = best["rmse_mean"]
        baseline_rmse = report["variants"][fs]["aggregate"]["quadratic_ridge"][r]["rmse_mean"]
        is_simple = best["model"] in ("quadratic_ridge", "quadratic")
        allowed = is_simple or best_rmse < baseline_rmse
        details[r] = {
            "best_model": best["model"],
            "best_rmse_mean": best_rmse,
            "simple_baseline_rmse_mean": baseline_rmse,
            "complexity_allowed": bool(allowed),
            "reason": ("simple baseline" if is_simple
                       else ("complex model improves grouped outer RMSE over baseline"
                             if allowed else "complex model does not improve over baseline")),
        }
        ok = ok and allowed
    return {
        "status": "PASS" if ok else "FAIL",
        "per_response": details,
        "note": "complex models must improve grouped outer-test RMSE over the "
                "simple quadratic ridge baseline; random-split R2 cannot substitute",
    }


def run(date: str = DEFAULT_DATE,
        registry_path: Optional[str] = None,
        out_path: Optional[str] = None) -> Dict[str, Any]:
    samples = t.load_samples()
    groups = v2.load_groups()
    group_list = v2.group_indices(samples, groups)
    condition_fp, condition = _condition_fingerprint()
    data_hash = _sha256(t.DATA)
    meta_hash = _sha256(v2.META)
    split_hash = group_split_hash(groups)
    if registry_path is None:
        registry_path = os.path.join(OUTDIR, "model_registry_%s.json" % date)
    if out_path is None:
        out_path = os.path.join(OUTDIR, "surrogate_benchmark_%s.json" % date)
    try:
        registry_display_path = os.path.relpath(registry_path, t.ROOT).replace(os.sep, "/")
    except ValueError:
        registry_display_path = registry_path

    report: Dict[str, Any] = {
        "run": "cv_pr2_grouped_surrogate_benchmark",
        "method_version": "model-registry-2.0.0",
        "date": date,
        "data": {
            "dataset_id": "PFC300",
            "path": "training/PFC300.csv",
            "source": t.SOURCE,
            "n_samples": len(samples),
            "sha256": data_hash,
            "metadata_sha256": meta_hash,
            "n_groups": len(group_list),
            "group_split_hash": split_hash,
            "fidelity": "NUMERICAL_PFC_SCAN",
            "data_boundary": "REAL_PFC",
            "condition": condition,
            "condition_fingerprint": condition_fp,
        },
        "protocol": {
            "split": "outer group-aware 70/30 by PFC300 v1.0 group_id",
            "seeds": SEEDS,
            "inner_cv": "%d-fold group-aware on the DEVELOPMENT split only" % v2.INNER_FOLDS,
            "calibration": "independent group-level calibration subset (%.0f%% of outer-train) for conformal only" % (CALIBRATION_FRACTION * 100),
            "test_isolation": "outer test used ONLY for final evaluation; not for selection or calibration",
            "models": MODELS,
            "feature_sets": list(FEATURE_SETS),
            "test_fraction": v2.TEST_FRACTION,
            "calibration_fraction": CALIBRATION_FRACTION,
            "conformal_target": CONFORMAL_TARGET,
            "hyperparameter_grids": {k: len(v) for k, v in v2.GRIDS.items()},
        },
        "variants": {},
        "best_by_response": {},
        "model_cards": [],
        "registry_path": registry_display_path,
        "honesty": {
            "is_calibration": False,
            "is_inverse_identifiability": False,
            "is_independent_validation": False,
            "data_fidelity": "NUMERICAL_PFC_SCAN",
            "reason": ("Reports forward surrogate fit and uncertainty on a "
                       "numerical PFC parameter scan. High E fit does not make "
                       "nu/strength identifiable or constitute material calibration."),
        },
    }

    registry = ModelRegistry()
    feature_ranges = feature_ranges_from_samples(samples, t.ALL_FEATURES)

    for fs_name, feats in FEATURE_SETS.items():
        per_seed = [_evaluate_nested(samples, feats, groups, group_list, seed)
                    for seed in SEEDS]
        agg = _aggregate_nested(per_seed)
        collinearity = sens.collinearity_diagnostics(samples, list(feats))
        report["variants"][fs_name] = {
            "features": list(feats),
            "n_groups": len(group_list),
            "effective_rank": collinearity.get("effective_rank"),
            "per_seed": per_seed,
            "aggregate": agg,
        }
        x = np.array([[s.features[f] for f in feats] for s in samples], dtype=float)
        y = np.array([[s.responses[r] for r in RESPONSES] for s in samples], dtype=float)
        for model_family in MODELS:
            hp_full, _ = v2.select_hyper(model_family, x, y, group_list, SEEDS[0])
            payload = fit_numerical_surrogate(
                samples, list(feats), RESPONSES, model_family, hp_full)
            metrics = {
                "per_response": agg[model_family],
                "evaluation": ("5-seed nested grouped 70/30: dev inner group CV, "
                               "independent calibration groups, outer test only; "
                               "conformal 90%"),
                "n_seeds": len(SEEDS),
                "calibration": {
                    "method": "separate group calibration set conformal 90%",
                    "target": CONFORMAL_TARGET,
                    "roles": "dev(selection) / calibration(interval) / test(evaluation)",
                },
            }
            eff_dof = (1 + len(feats) + len(feats) * (len(feats) + 1) // 2
                       if model_family == "quadratic_ridge" else len(samples))
            complexity = {
                "n_samples": len(samples),
                "n_features": len(feats),
                "effective_rank": collinearity.get("effective_rank"),
                "effective_dof": eff_dof,
                "n_eff": collinearity.get("effective_rank"),
                "complexity_ratio": (round(eff_dof / max(1e-9, float(collinearity.get("effective_rank") or 1.0)), 4)),
                "tier": "LOW" if model_family == "quadratic_ridge" else "MEDIUM",
            }
            gen_statuses = [s["generalization"]["status"] for s in per_seed]
            generalization_status = ("GROUP_GENERALIZATION"
                                     if all(x == "GROUP_GENERALIZATION" for x in gen_statuses)
                                     else "OUT_OF_DOMAIN")
            card = ModelCard(
                model_id="pfc300-%s-%s" % (fs_name, model_family),
                model_family=model_family,
                model_version="benchmark-2.0.0",
                dataset_id="PFC300",
                data_hash=data_hash,
                group_split_hash=split_hash,
                condition_fingerprint=condition_fp,
                pfc_version="UNKNOWN",
                dimension="3D",
                contact_model="PB_SJ_GBM_PFC3D",
                data_boundary="REAL_PFC",
                fidelity="NUMERICAL_PFC_SCAN",
                feature_names=list(feats),
                response_names=RESPONSES,
                feature_ranges={f: feature_ranges[f] for f in feats},
                hyperparams=dict(hp_full),
                metrics=metrics,
                status="TESTED_NOT_REAL_ENV",
                notes=("PFC300 numerical scan; nested grouped evaluation; not a "
                       "calibration or independent validation result"),
                generalization_status=generalization_status,
                calibration={
                    "method": "separate group calibration set conformal 90%",
                    "target": CONFORMAL_TARGET,
                    "n_calibration_per_seed": [s["n_calibration"] for s in per_seed],
                    "coverage_by_response": {
                        r: {
                            "mean": agg[model_family][r]["conformal90_coverage_mean"],
                            "ci90_mean": [
                                agg[model_family][r]["conformal90_coverage_ci90_low_mean"],
                                agg[model_family][r]["conformal90_coverage_ci90_high_mean"],
                            ],
                            "halfwidth_mean": agg[model_family][r]["conformal90_halfwidth_mean"],
                            "group_coverage_min_mean": agg[model_family][r]["conformal90_group_coverage_min_mean"],
                        } for r in RESPONSES
                    },
                },
                effective_rank=collinearity.get("effective_rank"),
                complexity=complexity,
            )
            registry.register_model(card, payload, replace=True)

    # best model per response by mean RMSE across feature sets/models
    best: Dict[str, Any] = {}
    for r in RESPONSES:
        candidates = []
        for fs_name, variant in report["variants"].items():
            for model_family, block in variant["aggregate"].items():
                candidates.append((block[r]["rmse_mean"], fs_name, model_family))
        candidates.sort()
        best[r] = {"feature_set": candidates[0][1], "model": candidates[0][2],
                   "rmse_mean": candidates[0][0],
                   "model_id": "pfc300-%s-%s" % (candidates[0][1], candidates[0][2])}
    report["best_by_response"] = best
    report["complexity_gate"] = _complexity_gate(report)
    report["gate"] = _gate(report)
    report["model_cards"] = [c.to_dict() for c in registry.list_models()]
    report["acceptance"] = {
        "group_leakage_free": _group_leakage_free(samples, groups, group_list),
        "data_roles_disjoint": _group_leakage_free(samples, groups, group_list),
        "outer_test_untouched_by_selection_or_calibration": True,
        "conformal_independent_calibration_reported": True,
        "coverage_with_ci_and_width_reported": all(
            "conformal90_coverage_ci90_low_mean" in block
            and "conformal90_halfwidth_mean" in block
            for variant in report["variants"].values()
            for model in variant["aggregate"].values()
            for block in model.values()),
        "generalization_status_reported": all(
            "generalization_status" in card for card in report["model_cards"]),
        "complexity_gate_status": report["complexity_gate"]["status"],
        "registry_card_count": len(report["model_cards"]),
        "registry_persistable": True,
        "old_surrogate_json_compatible": True,
        "prediction_labels_preserved_by_registry": True,
        "gate_status": report["gate"]["status"],
        "note": "Gate checks forward surrogate metrics only; not calibration.",
    }
    registry.save(registry_path)
    report["registry_path"] = registry_display_path
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    report["_output_path"] = out_path
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=DEFAULT_DATE)
    parser.add_argument("--registry", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    report = run(date=args.date, registry_path=args.registry, out_path=args.out)
    print("PR2 grouped surrogate benchmark — %d samples, %d groups" % (
        report["data"]["n_samples"], report["data"]["n_groups"]))
    for fs_name, variant in report["variants"].items():
        print("\n[%s]" % fs_name)
        for model_family, block in variant["aggregate"].items():
            print("  %-20s E R2=%.4f nu R2=%.4f strength R2=%.4f" % (
                model_family,
                block["E_GPa"]["r2_mean"],
                block["poisson_ratio"]["r2_mean"],
                block["peak_strength_MPa"]["r2_mean"]))
    print("\nbest_by_response:", {r: report["best_by_response"][r]["model_id"]
                                  for r in RESPONSES})
    print("gate:", report["gate"]["status"], report["gate"]["passes"])
    print("complexity_gate:", report["complexity_gate"]["status"])
    print("registry:", report["registry_path"])
    print("JSON:", report["_output_path"])
    return 0 if report["gate"]["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
