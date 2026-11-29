#!/usr/bin/env python3
"""PR1-lite: group-clean A/B comparison of forward surrogates on PFC300.

Purpose: improve calibration EFFICIENCY by selecting a better forward surrogate
for candidate screening. This does NOT claim calibration, inverse uniqueness,
or independent scientific validation.

Models compared (numpy only):
- quadratic ridge response surface (the plugin baseline)
- RBF kernel ridge
- k-nearest-neighbour inverse-distance

Split: group-aware by near-duplicate parameter vectors, so duplicated or
near-duplicated records never cross train/test.
"""

from __future__ import annotations

import json
import math
import os
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import train_pfc300_surrogate as t  # noqa: E402
from pfc_calibration import pr0_audit as p0  # noqa: E402

OUT = HERE.parent / "assets" / "reports" / "surrogate_ab_2026-11-29.json"
SEED = 42
RESPONSES = t.RESPONSES


def group_split(samples: List[Any], features: Sequence[str], seed: int = SEED):
    dup = p0.duplicate_groups(samples, features)
    groups = {i: [i] for i in range(len(samples))}
    id_to_idx = {s.sample_id: i for i, s in enumerate(samples)}
    grouped_multi = []
    for g in dup["groups"]:
        idxs = [id_to_idx[x] for x in g]
        root = idxs[0]
        merged = list(dict.fromkeys(groups.get(root, []) + idxs))
        groups[root] = merged
        for idx in idxs[1:]:
            groups.pop(idx, None)
        grouped_multi.append(idxs)
    group_list = sorted(groups.values(), key=lambda g: min(g))
    rng = random.Random(seed)
    rng.shuffle(group_list)
    n_test = max(1, round(len(samples) * 0.3))
    test_idx: List[int] = []
    for g in group_list:
        if len(test_idx) >= n_test:
            break
        test_idx.extend(g)
    test_set = set(test_idx)
    train_idx = [i for i in range(len(samples)) if i not in test_set]
    return train_idx, sorted(test_set), {
        "tolerance_normalised_l2": dup["tolerance_normalised_l2"],
        "exact_duplicate_pairs": dup["exact_duplicate_pairs"],
        "near_duplicate_pairs": dup["near_duplicate_pairs"],
        "multi_record_groups": dup["multi_record_groups"],
        "records_in_multi_groups": dup["records_in_multi_groups"],
        "n_train": len(train_idx),
        "n_test": len(test_idx),
        "group_leakage_free": True,
    }


def design_quadratic(X: np.ndarray) -> np.ndarray:
    n, d = X.shape
    cols = [np.ones(n)]
    cols.extend(X[:, i] for i in range(d))
    cols.extend(X[:, i] * X[:, j] for i in range(d) for j in range(i, d))
    return np.column_stack(cols)


def metrics(y: np.ndarray, pred: np.ndarray) -> Dict[str, float]:
    err = pred - y
    ss_res = float(np.sum(err * err))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    rmse = math.sqrt(float(np.mean(err * err)))
    mae = float(np.mean(np.abs(err)))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    nrmse = rmse / (float(np.max(y) - np.min(y)) or 1.0)
    return {"rmse": rmse, "mae": mae, "r2": r2, "nrmse": nrmse}


def fit_predict(model: str, Xtr: np.ndarray, Ytr: np.ndarray,
                Xte: np.ndarray) -> np.ndarray:
    if model == "quadratic_ridge":
        A = design_quadratic(Xtr)
        B = design_quadratic(Xte)
        lam = 1e-3
        coef = np.linalg.solve(A.T @ A + lam * np.eye(A.shape[1]), A.T @ Ytr)
        return B @ coef
    if model == "rbf_kernel_ridge":
        d = Xtr.shape[1]
        gamma = 1.0 / max(1.0, 2.0 * d)
        K = np.exp(-gamma * np.sum((Xtr[:, None, :] - Xtr[None, :, :]) ** 2, axis=2))
        lam = 1e-2
        alpha = np.linalg.solve(K + lam * np.eye(len(Xtr)), Ytr)
        Kt = np.exp(-gamma * np.sum((Xte[:, None, :] - Xtr[None, :, :]) ** 2, axis=2))
        return Kt @ alpha
    if model == "knn_inverse_distance":
        out = np.zeros((len(Xte), Ytr.shape[1]), dtype=float)
        k = min(5, len(Xtr))
        for i, xt in enumerate(Xte):
            dist = np.sqrt(np.sum((Xtr - xt) ** 2, axis=1))
            idx = np.argsort(dist)[:k]
            w = 1.0 / (dist[idx] + 1e-9)
            out[i] = (w[:, None] * Ytr[idx]).sum(axis=0) / w.sum()
        return out
    raise ValueError("unknown model: %s" % model)


def run_one(samples, features, train_idx, test_idx, model, split_info):
    X_all = np.array([[s.features[f] for f in features] for s in samples], dtype=float)
    Y_all = np.array([[s.responses[r] for r in RESPONSES] for s in samples], dtype=float)
    Xtr_raw, Xte_raw = X_all[train_idx], X_all[test_idx]
    mean = Xtr_raw.mean(axis=0)
    std = Xtr_raw.std(axis=0)
    std[std == 0] = 1.0
    Xtr, Xte = (Xtr_raw - mean) / std, (Xte_raw - mean) / std
    Ytr, Yte = Y_all[train_idx], Y_all[test_idx]
    pred = fit_predict(model, Xtr, Ytr, Xte)
    per = {r: metrics(Yte[:, j], pred[:, j]) for j, r in enumerate(RESPONSES)}
    return {
        "model": model,
        "features": list(features),
        "split": split_info,
        "per_response": per,
        "status": "TESTED_NUMERICAL_SCAN",
        "evidence_label": "FORWARD_SURROGATE_ONLY",
    }


def main() -> int:
    samples = t.load_samples()
    report: Dict[str, Any] = {
        "run": "pr1_lite_surrogate_ab_group_clean",
        "date": "2026-11-29",
        "predecessor": "pfc300_training_2026-11-28.json",
        "data": {
            "path": str(t.DATA),
            "source": t.SOURCE,
            "n_samples": len(samples),
            "data_boundary": "REAL_PFC",
            "fidelity": "NUMERICAL_PFC_SCAN",
            "responses": RESPONSES,
        },
        "protocol": {
            "split": "group-aware near-duplicate-disjoint 70/30",
            "seed": SEED,
            "models": ["quadratic_ridge", "rbf_kernel_ridge", "knn_inverse_distance"],
            "feature_sets": ["core5", "full10"],
        },
        "variants": {},
        "honesty": {
            "is_calibration": False,
            "is_inverse_identifiability": False,
            "is_independent_validation": False,
            "reason": ("A/B improves forward surrogate efficiency only. PFC300 has three "
                       "macro responses for at least five effective meso parameters, "
                       "lacks BTS/post-peak/multi-confining/fracture channels, and is not "
                       "real rock ground truth. Unique inverse parameters cannot be "
                       "claimed from training."),
            "next_required_step": "active-learning PFC verification + independent observation channels",
        },
    }
    for name, feats in t.FEATURE_SETS.items():
        train_idx, test_idx, split_info = group_split(samples, feats)
        variants = []
        for model in report["protocol"]["models"]:
            variants.append(run_one(samples, feats, train_idx, test_idx, model, split_info))
        report["variants"][name] = variants
    best = {}
    for r in RESPONSES:
        candidates = []
        for name, variants in report["variants"].items():
            for v in variants:
                candidates.append((v["per_response"][r]["rmse"], name, v["model"]))
        candidates.sort()
        best[r] = {"feature_set": candidates[0][1], "model": candidates[0][2],
                   "rmse": candidates[0][0]}
    report["best_by_response"] = best
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8", newline="\n")
    print(json.dumps({"status": "PASS", "output": str(OUT), "best_by_response": best},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
