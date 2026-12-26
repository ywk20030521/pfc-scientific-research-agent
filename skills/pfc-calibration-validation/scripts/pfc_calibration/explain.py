"""CV-PR5 model-agnostic explainability for calibration surrogates (R2 §7.2.3).

Scope and honesty anchors:
  - PDP / permutation importance / local attribution explain the *surrogate
    model's prediction behaviour*; they are NOT physical causality and must be
    cross-checked against physical relations (CV-03 / s4_relation) before any
    mechanistic claim;
  - explanations are valid only inside the surrogate training domain; grid
    points or query points outside ``feature_ranges`` are flagged
    ``HIGH_EXTRAPOLATION`` and excluded from aggregated results;
  - SHAP is an optional dependency. When unavailable the module degrades
    explicitly to permutation importance / PDP with ``SHAP_UNAVAILABLE`` and
    never silently substitutes.
"""

from __future__ import annotations

import math
import random
from typing import Any, Dict, List, Mapping, Optional, Sequence

NON_CAUSAL_NOTE = ("解释对象是代理模型的预测贡献，不直接等于物理因果关系；"
                   "物理机制需 CV-03/s4_relation 与真实证据交叉验证")


def _as_features(sample: Any, names: Sequence[str]) -> Dict[str, float]:
    if isinstance(sample, Mapping) and isinstance(
            sample.get("features"), Mapping):
        feats = sample["features"]
    elif hasattr(sample, "features"):
        feats = sample.features
    else:
        feats = sample
    return {n: float(feats[n]) for n in names}


def _responses(sample: Any) -> Dict[str, float]:
    if isinstance(sample, Mapping) and isinstance(
            sample.get("responses"), Mapping):
        resp = sample["responses"]
    elif hasattr(sample, "responses"):
        resp = sample.responses
    else:
        resp = sample
    return {str(k): float(v) for k, v in resp.items()}


def _predict(model: Any, features: Mapping[str, float]) -> Dict[str, float]:
    result = model.predict(dict(features))
    if hasattr(result, "responses"):
        return {str(k): float(v) for k, v in result.responses.items()}
    if isinstance(result, Mapping):
        resp = result.get("responses", result)
        return {str(k): float(v) for k, v in resp.items()}
    raise TypeError("模型 predict() 输出类型不支持")


def _domain_status(model: Any, features: Mapping[str, float]) -> str:
    ranges = getattr(model, "feature_ranges", {}) or {}
    extrap = near = False
    for name, bounds in ranges.items():
        if name not in features:
            continue
        lo, hi = float(bounds[0]), float(bounds[1])
        v = float(features[name])
        span = (hi - lo) or 1.0
        if v < lo or v > hi:
            extrap = True
        elif (v - lo) / span < 0.05 or (hi - v) / span < 0.05:
            near = True
    return ("HIGH_EXTRAPOLATION" if extrap
            else "NEAR_BOUNDARY" if near else "IN_DOMAIN")


# ---------------------------------------------------------------------------
# PDP (single / paired), model-agnostic, domain-restricted
# ---------------------------------------------------------------------------

def pdp_1d(model: Any,
           feature: str,
           grid: Sequence[float],
           background: Sequence[Any],
           response: Optional[str] = None,
           feature_names: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Partial dependence of one feature over an explicit grid.

    The average is taken over the provided background distribution (e.g.
    training rows). Grid values outside the training feature range are flagged
    and excluded from the aggregated curve (HIGH_EXTRAPOLATION).
    """
    names = list(feature_names or getattr(model, "feature_names", []))
    if not background:
        raise ValueError("background 不能为空（PDP 需要背景分布）")
    if feature not in names:
        raise KeyError("特征 %s 不在模型特征列表中" % feature)
    ranges = getattr(model, "feature_ranges", {}) or {}
    lo, hi = (float(ranges[feature][0]), float(ranges[feature][1])) \
        if feature in ranges else (None, None)
    grid = sorted(float(g) for g in grid)
    resp_names = ([response] if response
                  else list(_predict(model, _as_features(background[0], names))))
    curve: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    for g in grid:
        if lo is not None and (g < lo or g > hi):
            excluded.append({"grid_value": g, "reason": "HIGH_EXTRAPOLATION"})
            continue
        values: Dict[str, List[float]] = {r: [] for r in resp_names}
        statuses = set()
        for b in background:
            feats = _as_features(b, names)
            feats[feature] = g
            pred = _predict(model, feats)
            statuses.add(_domain_status(model, feats))
            for r in resp_names:
                values[r].append(pred[r])
        curve.append({
            "grid_value": g,
            "mean_response": {r: round(sum(v) / len(v), 8)
                              for r, v in values.items()},
            "n_background": len(background),
            "domain_status": ("HIGH_EXTRAPOLATION"
                              if "HIGH_EXTRAPOLATION" in statuses else
                              "NEAR_BOUNDARY" if "NEAR_BOUNDARY" in statuses
                              else "IN_DOMAIN"),
        })
    return {
        "method": "PDP-1D over background distribution (model-agnostic)",
        "feature": feature,
        "response": resp_names,
        "feature_range": [lo, hi] if lo is not None else None,
        "grid_requested": [float(g) for g in grid],
        "curve": curve,
        "excluded_grid_points": excluded,
        "non_causal": True,
        "note": NON_CAUSAL_NOTE,
    }


def pdp_2d(model: Any,
           feature_a: str,
           feature_b: str,
           grid_a: Sequence[float],
           grid_b: Sequence[float],
           background: Sequence[Any],
           response: Optional[str] = None,
           feature_names: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Paired partial dependence over a rectangular grid (domain-restricted)."""
    names = list(feature_names or getattr(model, "feature_names", []))
    if not background:
        raise ValueError("background 不能为空")
    for f in (feature_a, feature_b):
        if f not in names:
            raise KeyError("特征 %s 不在模型特征列表中" % f)
    ranges = getattr(model, "feature_ranges", {}) or {}
    cells: List[Dict[str, Any]] = []
    for a in sorted(float(g) for g in grid_a):
        if feature_a in ranges and not (
                float(ranges[feature_a][0]) <= a <= float(ranges[feature_a][1])):
            continue
        for b in sorted(float(g) for g in grid_b):
            if feature_b in ranges and not (
                    float(ranges[feature_b][0]) <= b <= float(ranges[feature_b][1])):
                continue
            values: List[float] = []
            for bk in background:
                feats = _as_features(bk, names)
                feats[feature_a] = a
                feats[feature_b] = b
                pred = _predict(model, feats)
                r = response or sorted(pred)[0]
                values.append(pred[r])
            cells.append({"a": a, "b": b,
                          "response": response or sorted(_predict(
                              model, _as_features(background[0], names)))[0],
                          "mean_response": round(sum(values) / len(values), 8)})
    return {
        "method": "PDP-2D over background distribution (model-agnostic)",
        "features": [feature_a, feature_b],
        "cells": cells,
        "non_causal": True,
        "note": NON_CAUSAL_NOTE,
    }


# ---------------------------------------------------------------------------
# permutation importance (model-agnostic, seeded, reproducible)
# ---------------------------------------------------------------------------

def permutation_importance(model: Any,
                           samples: Sequence[Any],
                           feature_names: Optional[Sequence[str]] = None,
                           response: Optional[str] = None,
                           metric: str = "rmse",
                           n_repeats: int = 5,
                           seed: int = 42) -> Dict[str, Any]:
    """Permutation importance = baseline error - permuted error (RMSE-based).

    Deterministic for a fixed seed. Ranks features by how much the surrogate's
    error on held-out-style samples increases when one feature column is
    permuted; this is surrogate attribution, not physical importance.
    """
    names = list(feature_names or getattr(model, "feature_names", []))
    if not samples:
        raise ValueError("samples 不能为空")
    if metric != "rmse":
        raise ValueError("当前仅支持 rmse 度量")
    feats = [_as_features(s, names) for s in samples]
    resps = [_responses(s) for s in samples]
    resp_name = response or sorted(resps[0])[0]
    y = [r[resp_name] for r in resps]

    def rmse(columns: List[Dict[str, float]]) -> float:
        errs = []
        for f, yy in zip(columns, y):
            pred = _predict(model, f)
            errs.append((pred[resp_name] - yy) ** 2)
        return math.sqrt(sum(errs) / len(errs))

    baseline = rmse(feats)
    rng = random.Random(int(seed))
    per_feature: List[Dict[str, Any]] = []
    for f in names:
        deltas: List[float] = []
        for _ in range(max(1, int(n_repeats))):
            perm = [row[f] for row in feats]
            rng.shuffle(perm)
            permuted = [dict(row) for row in feats]
            for row, v in zip(permuted, perm):
                row[f] = v
            deltas.append(rmse(permuted) - baseline)
        per_feature.append({
            "feature": f,
            "mean_importance": round(sum(deltas) / len(deltas), 10),
            "std_importance": round(math.sqrt(
                sum((d - sum(deltas) / len(deltas)) ** 2 for d in deltas)
                / len(deltas)), 10),
            "per_repeat": [round(d, 10) for d in deltas],
        })
    per_feature.sort(key=lambda item: -item["mean_importance"])
    return {
        "method": "permutation importance (rmse increase, model-agnostic)",
        "response": resp_name,
        "baseline_rmse": round(baseline, 10),
        "n_samples": len(samples),
        "n_repeats": int(n_repeats),
        "seed": int(seed),
        "ranking": per_feature,
        "non_causal": True,
        "note": NON_CAUSAL_NOTE,
    }


# ---------------------------------------------------------------------------
# local attribution relative to a reference point
# ---------------------------------------------------------------------------

def local_attribution(model: Any,
                      point: Mapping[str, float],
                      reference: Mapping[str, float],
                      feature_names: Optional[Sequence[str]] = None,
                      scales: Optional[Mapping[str, float]] = None) -> Dict[str, Any]:
    """First-order per-feature contribution when moving each feature from the
    reference value to the candidate value (others held at the reference).

    Contributions do NOT sum to the full prediction difference (interactions
    remain); the residual is reported explicitly. Domain checks are applied to
    both points. This is surrogate attribution, not causality.
    """
    names = list(feature_names or getattr(model, "feature_names", []))
    point = {n: float(point[n]) for n in names}
    reference = {n: float(reference[n]) for n in names}
    status_point = _domain_status(model, point)
    status_ref = _domain_status(model, reference)
    if "HIGH_EXTRAPOLATION" in (status_point, status_ref):
        return {
            "status": "EXCLUDED_HIGH_EXTRAPOLATION",
            "domain_status": {"point": status_point, "reference": status_ref},
            "non_causal": True,
            "note": NON_CAUSAL_NOTE,
        }
    base = _predict(model, reference)
    full = _predict(model, point)
    contributions: List[Dict[str, Any]] = []
    total_delta = {r: full[r] - base[r] for r in base}
    explained = {r: 0.0 for r in base}
    for n in names:
        moved = dict(reference)
        moved[n] = point[n]
        moved_pred = _predict(model, moved)
        per_resp = {}
        for r in base:
            delta = moved_pred[r] - base[r]
            explained[r] += delta
            s = float((scales or {}).get(r, 1.0)) or 1.0
            per_resp[r] = {"raw": round(delta, 8),
                           "normalized": round(delta / s, 8)}
        contributions.append({"feature": n, "delta_response": per_resp})
    residual = {r: round(total_delta[r] - explained[r], 8) for r in base}
    return {
        "method": "leave-one-feature-out local attribution vs reference point",
        "point": point,
        "reference": reference,
        "domain_status": {"point": status_point, "reference": status_ref},
        "full_prediction": {r: round(v, 8) for r, v in full.items()},
        "reference_prediction": {r: round(v, 8) for r, v in base.items()},
        "contributions": contributions,
        "residual_due_to_interactions": residual,
        "non_causal": True,
        "note": NON_CAUSAL_NOTE + "；各特征贡献之和不等于总预测差（交互项以残差单列）",
    }


# ---------------------------------------------------------------------------
# optional SHAP (explicit degradation, never silent)
# ---------------------------------------------------------------------------

def shap_values(model: Any,
                background: Sequence[Any],
                point: Mapping[str, float],
                feature_names: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """TreeSHAP when the optional ``shap`` dependency is importable; otherwise
    an explicit ``SHAP_UNAVAILABLE`` status with the model-agnostic fallbacks.
    """
    names = list(feature_names or getattr(model, "feature_names", []))
    try:
        import shap  # type: ignore
    except Exception as exc:  # ImportError or broken install
        return {
            "status": "SHAP_UNAVAILABLE",
            "reason": "%s: %s" % (type(exc).__name__, exc),
            "fallback": ["permutation_importance", "pdp_1d", "pdp_2d",
                         "local_attribution"],
            "non_causal": True,
            "note": NON_CAUSAL_NOTE,
        }
    feats = [_as_features(b, names) for b in background]
    try:
        explainer = shap.Explainer(model.predict, feats,
                                   feature_names=list(names))
        sv = explainer([float(point[n]) for n in names])
        values = sv.values[0].tolist() if hasattr(sv, "values") else []
        base = float(sv.base_values[0]) if hasattr(sv, "base_values") else None
    except Exception as exc:
        return {"status": "SHAP_FAILED", "reason": str(exc),
                "fallback": ["permutation_importance", "pdp_1d"],
                "non_causal": True, "note": NON_CAUSAL_NOTE}
    additive = base + sum(values) if base is not None else None
    direct = _predict(model, point)
    resp_name = sorted(direct)[0]
    return {
        "status": "SHAP_OK",
        "feature_names": list(names),
        "shap_values": [round(v, 8) for v in values],
        "base_value": None if base is None else round(base, 8),
        "local_additivity_check": {
            "base_plus_sum": None if additive is None else round(additive, 8),
            "model_prediction_of_first_response": round(direct[resp_name], 8),
            "response": resp_name,
            "note": "SHAP 加性校验仅对解释目标响应成立；其余响应需另行解释",
        },
        "non_causal": True,
        "note": NON_CAUSAL_NOTE,
    }


__all__ = [
    "pdp_1d", "pdp_2d", "permutation_importance", "local_attribution",
    "shap_values", "NON_CAUSAL_NOTE",
]
