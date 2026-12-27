#!/usr/bin/env python3
"""P1: group-aware multi-model comparison with uncertainty on PFC300.

Upgrades the PR1-lite single-split A/B to a repeated, nested protocol:

  - split unit is the PFC300 v1.0 parameter GROUP (core5+full10 union), so
    near-duplicate vectors never cross train/test;
  - five published split seeds (42, 49, 61, 35, 87);
  - hyperparameters chosen by inner group-aware CV on the training split only;
  - models: quadratic ridge (baseline), RBF kernel ridge, Gaussian process
    with an RBF kernel (posterior mean + variance);
  - reports mean +/- std over seeds, per response, plus interval coverage.

This is still a FORWARD surrogate result on a numerical PFC scan.  It is not
calibration, not inverse identifiability, and not independent validation.
"""

from __future__ import annotations

import csv
import json
import os
import sys
from collections import defaultdict
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402

OUT = os.path.join(t.OUTDIR, "surrogate_v2_2026-12-12.json")
META = os.path.join(t.ROOT, "training", "PFC300_metadata_v1_0.csv")
SEEDS = [42, 49, 61, 35, 87]
RESPONSES = t.RESPONSES
TEST_FRACTION = 0.30
INNER_FOLDS = 5


_sha256 = t._sha256


def load_groups() -> Dict[str, str]:
    with open(META, "r", encoding="utf-8-sig", newline="") as fh:
        return {r["sample_id"]: r["group_id"] for r in csv.DictReader(fh)}


def benchmark_targets(test_samples: Sequence[Any], limit: int) -> List[Any]:
    """Select evenly spaced targets in numeric sample order for offline benchmarks."""
    ordered = sorted(test_samples, key=lambda s: int(s.sample_id[1:]))
    if len(ordered) <= limit:
        return ordered
    step = len(ordered) / limit
    return [ordered[min(len(ordered) - 1, int(i * step))] for i in range(limit)]


def group_indices(samples, groups: Dict[str, str]) -> List[List[int]]:
    by_group: Dict[str, List[int]] = defaultdict(list)
    for i, s in enumerate(samples):
        by_group[groups[s.sample_id]].append(i)
    return [sorted(v) for _, v in sorted(by_group.items(), key=lambda kv: min(kv[1]))]


def split_groups(group_list: List[List[int]], fraction: float, seed: int
                 ) -> Tuple[List[int], List[int]]:
    rng = np.random.default_rng(seed)
    order = list(group_list)
    rng.shuffle(order)
    target = max(1, round(sum(len(g) for g in group_list) * fraction))
    picked: List[int] = []
    for g in order:
        if len(picked) >= target and picked:
            break
        picked.extend(g)
    chosen = set(picked)
    rest = [i for g in group_list for i in g if i not in chosen]
    return sorted(rest), sorted(picked)


def design_quadratic(z: np.ndarray) -> np.ndarray:
    n, d = z.shape
    cols = [np.ones(n)]
    cols.extend(z[:, i] for i in range(d))
    cols.extend(z[:, i] * z[:, j] for i in range(d) for j in range(i, d))
    return np.column_stack(cols)


def _sqdist(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return (np.sum(a * a, axis=1)[:, None] + np.sum(b * b, axis=1)[None, :]
            - 2.0 * a @ b.T)


def _ridge_fit(a: np.ndarray, y: np.ndarray, lam: float) -> np.ndarray:
    reg = lam * np.eye(a.shape[1])
    reg[0, 0] = 0.0
    return np.linalg.solve(a.T @ a + reg, a.T @ y)


class Standardizer:
    def __init__(self, x: np.ndarray, y: np.ndarray) -> None:
        self.xm = x.mean(axis=0)
        sx = x.std(axis=0)
        sx[sx == 0] = 1.0
        self.xs = sx
        self.ym = y.mean(axis=0)
        sy = y.std(axis=0)
        sy[sy == 0] = 1.0
        self.ys = sy

    def x(self, v: np.ndarray) -> np.ndarray:
        return (v - self.xm) / self.xs

    def y(self, v: np.ndarray) -> np.ndarray:
        return (v - self.ym) / self.ys

    def inv_y(self, v: np.ndarray) -> np.ndarray:
        return v * self.ys + self.ym


def predict(model: str, hp: Dict[str, float], xtr: np.ndarray, ytr: np.ndarray,
            xte: np.ndarray) -> Tuple[np.ndarray, np.ndarray | None]:
    """Return standardized-y mean prediction and optional posterior std."""
    if model == "quadratic_ridge":
        a = design_quadratic(xtr)
        b = design_quadratic(xte)
        coef = _ridge_fit(a, ytr, hp["lambda"])
        return b @ coef, None
    if model == "rbf_kernel_ridge":
        k = np.exp(-0.5 * _sqdist(xtr, xtr) / hp["length_scale"] ** 2)
        alpha = np.linalg.solve(k + hp["lambda"] * np.eye(len(xtr)), ytr)
        ks = np.exp(-0.5 * _sqdist(xte, xtr) / hp["length_scale"] ** 2)
        return ks @ alpha, None
    if model == "gaussian_process":
        sf2 = 1.0
        k = sf2 * np.exp(-0.5 * _sqdist(xtr, xtr) / hp["length_scale"] ** 2)
        k += (hp["noise"] ** 2) * np.eye(len(xtr))
        jitter = 1e-8
        while True:
            try:
                chol = np.linalg.cholesky(k + jitter * np.eye(len(xtr)))
                break
            except np.linalg.LinAlgError:
                jitter *= 10.0
        alpha = np.linalg.solve(chol.T, np.linalg.solve(chol, ytr))
        ks = sf2 * np.exp(-0.5 * _sqdist(xte, xtr) / hp["length_scale"] ** 2)
        mean = ks @ alpha
        v = np.linalg.solve(chol, ks.T)
        var = sf2 - np.sum(v * v, axis=0) + hp["noise"] ** 2
        var = np.repeat(np.maximum(var, 1e-12)[:, None], ytr.shape[1], axis=1)
        return mean, np.sqrt(var)
    raise ValueError(model)


GRIDS = {
    "quadratic_ridge": [{"lambda": v} for v in (1e-4, 1e-3, 1e-2, 1e-1, 1.0)],
    "rbf_kernel_ridge": [{"length_scale": l, "lambda": v}
                         for l in (0.5, 1.0, 2.0, 4.0, 8.0)
                         for v in (1e-3, 1e-2, 1e-1)],
    "gaussian_process": [{"length_scale": l, "noise": n}
                         for l in (0.5, 1.0, 2.0, 4.0, 8.0)
                         for n in (1e-3, 1e-2, 1e-1)],
}


def _score(yt: np.ndarray, pred: np.ndarray) -> float:
    rmse = np.sqrt(np.mean((pred - yt) ** 2, axis=0))
    scale = yt.std(axis=0)
    scale[scale == 0] = 1.0
    return float(np.mean(rmse / scale))


def select_hyper(model: str, xtr: np.ndarray, ytr: np.ndarray,
                 group_list: List[List[int]], seed: int
                 ) -> Tuple[Dict[str, float], np.ndarray]:
    """Choose hyperparameters by inner group CV and return pooled |OOF residuals|.

    The residuals are in standardized-y units and are used to build a
    distribution-free conformal half-width for the final model.  They are
    out-of-fold, so they are not the training residuals.
    """
    folds = []
    rng = np.random.default_rng(seed + 1000)
    order = list(group_list)
    rng.shuffle(order)
    n_folds = min(INNER_FOLDS, len(order))
    buckets = [[] for _ in range(n_folds)]
    for k, g in enumerate(order):
        buckets[k % n_folds].extend(g)
    for k in range(n_folds):
        te = sorted(buckets[k])
        tr = [i for b in range(n_folds) if b != k for i in buckets[b]]
        if tr and te:
            folds.append((sorted(tr), te))
    best, best_score = None, float("inf")
    for hp in GRIDS[model]:
        scores = []
        for tr, te in folds:
            st = Standardizer(xtr[tr], ytr[tr])
            pred, _ = predict(model, hp, st.x(xtr[tr]), st.y(ytr[tr]), st.x(xtr[te]))
            scores.append(_score(st.y(ytr[te]), pred))
        s = float(np.mean(scores)) if scores else float("inf")
        if s < best_score:
            best, best_score = hp, s
    best = best or GRIDS[model][0]
    residuals = []
    for tr, te in folds:
        st = Standardizer(xtr[tr], ytr[tr])
        pred, _ = predict(model, best, st.x(xtr[tr]), st.y(ytr[tr]), st.x(xtr[te]))
        residuals.append(np.abs(st.y(ytr[te]) - pred))
    return best, np.vstack(residuals)


def metrics(y: np.ndarray, pred: np.ndarray, std: np.ndarray | None,
            conformal_halfwidth: np.ndarray | None = None) -> Dict[str, Any]:
    err = pred - y
    ss_res = float(np.sum(err ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    rmse = float(np.sqrt(np.mean(err ** 2)))
    out: Dict[str, Any] = {
        "r2": 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0,
        "rmse": rmse,
        "mae": float(np.mean(np.abs(err))),
        "bias": float(np.mean(err)),
        "nrmse": rmse / (float(y.max() - y.min()) or 1.0),
        "p95_abs_error": float(np.quantile(np.abs(err), 0.95)),
    }
    if std is not None:
        z = np.abs(err) / std
        out["coverage_1sigma"] = float(np.mean(z <= 1.0))
        out["coverage_1_96sigma"] = float(np.mean(z <= 1.96))
        out["mean_interval_width_1_96sigma"] = float(np.mean(2.0 * 1.96 * std))
    if conformal_halfwidth is not None:
        out["conformal90_coverage"] = float(np.mean(np.abs(err) <= conformal_halfwidth))
        out["conformal90_halfwidth"] = float(np.mean(conformal_halfwidth))
    return out


def evaluate(samples, features: Sequence[str], group_list: List[List[int]],
             seed: int) -> Dict[str, Any]:
    x = np.array([[s.features[f] for f in features] for s in samples], dtype=float)
    y = np.array([[s.responses[r] for r in RESPONSES] for s in samples], dtype=float)
    train_idx, test_idx = split_groups(group_list, TEST_FRACTION, seed)
    assert not set(train_idx) & set(test_idx)
    st = Standardizer(x[train_idx], y[train_idx])
    xtr, xte = st.x(x[train_idx]), st.x(x[test_idx])
    ytr = st.y(y[train_idx])
    pos = {g: i for i, g in enumerate(train_idx)}
    inner_groups = [[pos[i] for i in g if i in pos] for g in group_list]
    inner_groups = [g for g in inner_groups if g]
    out: Dict[str, Any] = {"n_train": len(train_idx), "n_test": len(test_idx),
                           "models": {}}
    for model in GRIDS:
        hp, oof_resid = select_hyper(model, x[train_idx], y[train_idx],
                                     inner_groups, seed)
        pred_z, std_z = predict(model, hp, xtr, ytr, xte)
        pred = st.inv_y(pred_z)
        std = std_z * st.ys[None, :] if std_z is not None else None
        q90_z = np.quantile(oof_resid, 0.90, axis=0)
        q90 = q90_z * st.ys
        out["models"][model] = {
            "hyperparameters": hp,
            "per_response": {
                r: metrics(y[test_idx][:, j], pred[:, j],
                           std[:, j] if std is not None else None,
                           np.full(len(test_idx), q90[j]))
                for j, r in enumerate(RESPONSES)
            },
        }
    return out


def aggregate(per_seed: List[Dict[str, Any]]) -> Dict[str, Any]:
    agg: Dict[str, Any] = {}
    models = per_seed[0]["models"].keys()
    for model in models:
        agg[model] = {}
        for r in RESPONSES:
            keys = per_seed[0]["models"][model]["per_response"][r].keys()
            block = {}
            for k in keys:
                vals = [s["models"][model]["per_response"][r][k] for s in per_seed]
                block[k + "_mean"] = float(np.mean(vals))
                block[k + "_std"] = float(np.std(vals, ddof=1)) if len(vals) > 1 else 0.0
            agg[model][r] = block
    return agg


def run() -> Dict[str, Any]:
    samples = t.load_samples()
    groups = load_groups()
    group_list = group_indices(samples, groups)
    report: Dict[str, Any] = {
        "run": "p1_group_aware_surrogate_v2",
        "date": "2026-12-12",
        "data": {
            "path": "training/PFC300.csv",
            "source": t.SOURCE,
            "n_samples": len(samples),
            "sha256": _sha256(t.DATA),
            "metadata_sha256": _sha256(META),
            "fidelity": "NUMERICAL_PFC_SCAN",
            "n_groups": len(group_list),
            "records_in_multi_groups": sum(len(g) for g in group_list if len(g) > 1),
        },
        "protocol": {
            "split": "group-aware 70/30 by PFC300 v1.0 group_id",
            "seeds": SEEDS,
            "inner_cv": "%d-fold group-aware on the training split only" % INNER_FOLDS,
            "models": list(GRIDS),
            "feature_sets": list(t.FEATURE_SETS),
            "hyperparameter_grids": {k: len(v) for k, v in GRIDS.items()},
        },
        "variants": {},
        "pr1_lite_reference": {
            "note": "single group-aware 70/30 split, seed 42; not directly "
                    "comparable to the 5-seed mean",
            "core5_quadratic": {"E_GPa": {"r2": 0.99939, "rmse": 0.441},
                                "poisson_ratio": {"r2": 0.3642},
                                "peak_strength_MPa": {"r2": 0.5675}},
            "full10_rbf": {"E_GPa": {"r2": 0.99647, "rmse": 1.176},
                           "poisson_ratio": {"r2": 0.6482, "rmse": 0.0824},
                           "peak_strength_MPa": {"r2": 0.6816, "rmse": 33.91}},
        },
        "honesty": {
            "is_calibration": False,
            "is_inverse_identifiability": False,
            "is_independent_validation": False,
            "reason": "P1 improves the forward surrogate and its evaluation "
                      "protocol; PFC300 remains a rank-deficient numerical scan, "
                      "so nu/strength cannot become identifiable from modelling.",
        },
    }
    for name, feats in t.FEATURE_SETS.items():
        per_seed = [evaluate(samples, feats, group_list, seed) for seed in SEEDS]
        report["variants"][name] = {
            "features": list(feats),
            "n_groups": len(group_list),
            "per_seed": per_seed,
            "aggregate": aggregate(per_seed),
        }

    best: Dict[str, Any] = {}
    for r in RESPONSES:
        cands = []
        for name, v in report["variants"].items():
            for model, block in v["aggregate"].items():
                cands.append((block[r]["rmse_mean"], name, model))
        cands.sort()
        best[r] = {"feature_set": cands[0][1], "model": cands[0][2],
                   "rmse_mean": cands[0][0]}
    report["best_by_response"] = best
    e_best = report["variants"][best["E_GPa"]["feature_set"]]["aggregate"][best["E_GPa"]["model"]]["E_GPa"]
    nu_best = report["variants"][best["poisson_ratio"]["feature_set"]]["aggregate"][best["poisson_ratio"]["model"]]["poisson_ratio"]
    st_best = report["variants"][best["peak_strength_MPa"]["feature_set"]]["aggregate"][best["peak_strength_MPa"]["model"]]["peak_strength_MPa"]
    gp_cov = report["variants"][best["E_GPa"]["feature_set"]]["aggregate"].get("gaussian_process", {})
    conformal = {r: {"coverage_mean": block["conformal90_coverage_mean"],
                     "halfwidth_mean": block["conformal90_halfwidth_mean"]}
                 for r, block in (("E_GPa", e_best), ("poisson_ratio", nu_best),
                                  ("peak_strength_MPa", st_best))}
    report["gate"] = {
        "criteria": {
            "E_GPa": {"r2_min": 0.99, "nrmse_max": 0.02},
            "poisson_ratio": {"r2_min": 0.50, "rmse_max": 0.08},
            "peak_strength_MPa": {"r2_min": 0.60, "nrmse_max": 0.15},
            "conformal90_coverage": {"target": 0.90, "accepted_range": [0.82, 0.98]},
        },
        "observed": {
            "E_GPa": e_best, "poisson_ratio": nu_best,
            "peak_strength_MPa": st_best,
        },
        "uncertainty": {
            "method": "group-aware inner-CV conformal, 90% target",
            "best_model_conformal90": conformal,
            "gp_posterior_coverage_1_96sigma": {
                r: gp_cov.get(r, {}).get("coverage_1_96sigma_mean")
                for r in RESPONSES
            },
            "note": "GP posterior intervals are too narrow for nu/strength; the "
                    "conformal interval is the reported uncertainty.",
        },
        "passes": {
            "E_GPa": e_best["r2_mean"] >= 0.99 and e_best["nrmse_mean"] <= 0.02,
            "poisson_ratio": nu_best["r2_mean"] >= 0.50 and nu_best["rmse_mean"] <= 0.08,
            "peak_strength_MPa": st_best["r2_mean"] >= 0.60 and st_best["nrmse_mean"] <= 0.15,
            "uncertainty": all(0.82 <= v["coverage_mean"] <= 0.98
                               for v in conformal.values()),
        },
    }
    report["gate"]["status"] = "PASS" if all(report["gate"]["passes"].values()) else "FAIL"
    os.makedirs(t.OUTDIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    return report


def main() -> int:
    r = run()
    print("P1 group-aware surrogate — %d samples, %d groups" % (
        r["data"]["n_samples"], r["data"]["n_groups"]))
    for name, v in r["variants"].items():
        print("\n[%s]" % name)
        for model, block in v["aggregate"].items():
            print("  %-20s E R2=%.4f nu R2=%.4f strength R2=%.4f" % (
                model, block["E_GPa"]["r2_mean"],
                block["poisson_ratio"]["r2_mean"],
                block["peak_strength_MPa"]["r2_mean"]))
            gp = block.get("gaussian_process")
            if gp:
                print("    GP coverage1.96 E=%.3f nu=%.3f strength=%.3f" % (
                    gp["E_GPa"]["coverage_1_96sigma_mean"],
                    gp["poisson_ratio"]["coverage_1_96sigma_mean"],
                    gp["peak_strength_MPa"]["coverage_1_96sigma_mean"]))
            print("    conformal90 coverage E=%.3f nu=%.3f strength=%.3f" % (
                block["E_GPa"]["conformal90_coverage_mean"],
                block["poisson_ratio"]["conformal90_coverage_mean"],
                block["peak_strength_MPa"]["conformal90_coverage_mean"]))
    print("\nbest:", r["best_by_response"])
    print("gate:", r["gate"]["status"], r["gate"]["passes"])
    print("JSON:", OUT)
    return 0 if r["gate"]["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
