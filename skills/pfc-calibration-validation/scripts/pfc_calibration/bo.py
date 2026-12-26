"""CV-PR4 offline Bayesian-optimisation loop and structured trial requests.

The BO loop is deliberately split from execution:
  candidate generation -> surrogate scoring -> acquisition/batch selection ->
  recorded trial request. In the offline benchmark an ``OFFLINE_PSEUDO_ORACLE``
  callable supplies already-measured PFC300 held-out responses; in production
  the collected request is handed to IT for authorization and real PFC
  execution. This module never starts PFC.

All predictions retain ``SURROGATE_PREDICTED`` / ``NOT_RUN`` labels and are not
calibration results or independent validation.
"""

from __future__ import annotations

import random
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from . import acquisition as acq


def _candidate_features(candidate: Mapping[str, Any]) -> Dict[str, float]:
    if isinstance(candidate, Mapping) and isinstance(candidate.get("features"), Mapping):
        return {str(k): float(v) for k, v in candidate["features"].items()}
    return {str(k): float(v) for k, v in candidate.items()}


def _feature_key(features: Mapping[str, float], names: Sequence[str]) -> tuple:
    return tuple(round(float(features[n]), 12) for n in names)


def _predict(model: Any, features: Mapping[str, float]) -> Dict[str, Any]:
    result = model.predict(dict(features))
    if hasattr(result, "responses"):
        responses = dict(result.responses)
        uncertainty = dict(getattr(result, "uncertainty", {}) or {})
        status = getattr(result, "domain_status", None)
    elif isinstance(result, Mapping):
        responses = result.get("responses", result)
        if not isinstance(responses, Mapping):
            raise TypeError("模型响应必须是 mapping")
        responses = {str(k): float(v) for k, v in responses.items()}
        uncertainty = {str(k): float(v)
                       for k, v in dict(result.get("uncertainty", {}) or {}).items()}
        status = result.get("domain_status")
    else:
        raise TypeError("模型 predict() 输出类型不支持")
    if status is None:
        ranges = getattr(model, "feature_ranges", {})
        extrap = near = False
        for name, bounds in ranges.items():
            lo, hi = float(bounds[0]), float(bounds[1])
            v = float(features.get(name, lo))
            span = (hi - lo) or 1.0
            if v < lo or v > hi:
                extrap = True
            elif (v - lo) / span < 0.05 or (hi - v) / span < 0.05:
                near = True
        status = ("HIGH_EXTRAPOLATION" if extrap
                  else "NEAR_BOUNDARY" if near else "IN_DOMAIN")
    return {"responses": responses, "uncertainty": uncertainty,
            "domain_status": str(status)}


def score_candidates(model: Any,
                     candidates: Sequence[Mapping[str, Any]],
                     targets: Mapping[str, float],
                     channels: Optional[Sequence[str]] = None,
                     weights: Optional[Mapping[str, float]] = None,
                     scales: Optional[Mapping[str, float]] = None,
                     acquisition: str = "ei",
                     kappa: float = 1.96,
                     incumbent_error: Optional[float] = None,
                     uncertainty_source: str = "PROBABILISTIC_PREDICTIVE") -> Dict[str, Any]:
    """Score candidate parameter vectors by acquisition over objective error.

    ``uncertainty_source`` must be explicit: probabilistic predictive models
    may use EI/PI/UCB; conformal/interval-only uncertainty must use
    ``interval_conservative`` (upper error bound) or ``interval_optimistic``
    (lower error bound). The guard is enforced by
    :func:`acquisition.validate_acquisition_applicability`.
    """
    chans = [str(c) for c in (channels or list(targets))]
    for c in chans:
        if c not in targets:
            raise KeyError("目标缺少响应通道: %s" % c)
    if not candidates:
        raise ValueError("候选集合为空")
    acq_name = str(acquisition).lower()
    acq.validate_acquisition_applicability(acq_name, uncertainty_source)

    if incumbent_error is None:
        ranges = getattr(model, "feature_ranges", {})
        if not ranges:
            raise ValueError("未提供 incumbent_error 且模型无 feature_ranges")
        center = {name: (float(b[0]) + float(b[1])) / 2.0
                  for name, b in ranges.items()}
        pred = _predict(model, center)
        incumbent = acq.weighted_target_error(pred["responses"], targets, chans,
                                              weights, scales)
        incumbent_source = "center_prediction"
    else:
        incumbent = abs(float(incumbent_error))
        incumbent_source = "caller"

    scored: List[Dict[str, Any]] = []
    for cand in candidates:
        features = _candidate_features(cand)
        try:
            pred = _predict(model, features)
            obj = acq.weighted_target_error(pred["responses"], targets, chans,
                                            weights, scales)
            sigma = acq.objective_uncertainty(pred["uncertainty"], chans,
                                              weights, scales)
            if acq_name in ("interval_conservative", "interval_optimistic"):
                bound_kind = "upper" if acq_name == "interval_conservative" else "lower"
                bound = acq.weighted_interval_error(
                    pred["responses"], targets, pred["uncertainty"], chans,
                    weights=weights, scales=scales, bound=bound_kind)
                raw_value = bound
                value = -bound  # lower error bound is better; ranking descending
                raw_bound = bound
                acq_detail = {"interval_bound": bound_kind, "bound_value": round(bound, 8)}
            elif acq_name == "ucb":
                # upper_confidence_bound(..., maximize=False) returns the lower
                # confidence bound (mean - kappa*sigma). For a minimisation
                # objective the best bound is the smallest one, so the ranking
                # score used by batch_select (descending) is its negation.
                raw_bound = acq.upper_confidence_bound(obj, sigma, kappa,
                                                        maximize=False)
                value = -raw_bound
                raw_value = raw_bound
                acq_detail = {"bound_value": round(raw_bound, 8)}
            else:
                value = acq.score_acquisition(acq_name, obj, sigma, incumbent,
                                              kappa=kappa, maximize=False)
                raw_value = value
                acq_detail = {}
            status = pred["domain_status"]
            scored.append({
                "features": features,
                "predicted_response": dict(pred["responses"]),
                "predicted_uncertainty": dict(pred["uncertainty"]),
                "objective_mean": round(obj, 8),
                "objective_uncertainty": round(sigma, 8),
                "acquisition": round(float(value), 8),
                "acquisition_raw": round(float(raw_value), 8),
                "acquisition_name": acq_name,
                "uncertainty_source": str(uncertainty_source),
                "acquisition_detail": acq_detail,
                "incumbent_error": round(incumbent, 8),
                "domain_status": status,
                "ranking_allowed": status != "HIGH_EXTRAPOLATION",
                "exclusion_reason": ("HIGH_EXTRAPOLATION" if status == "HIGH_EXTRAPOLATION" else ""),
                "verification_status": "NOT_RUN",
                "data_status": "SURROGATE_PREDICTED",
                "is_calibration_result": False,
                "is_independent_validation": False,
                "note": "采集函数仅基于代理预测；候选仍需真实 PFC 授权运行确认",
            })
        except Exception as exc:
            scored.append({
                "features": features,
                "acquisition": 0.0,
                "ranking_allowed": False,
                "exclusion_reason": "SCORING_ERROR: %s: %s" % (type(exc).__name__, exc),
                "domain_status": "UNKNOWN",
                "verification_status": "NOT_RUN",
                "data_status": "SURROGATE_PREDICTED",
                "is_calibration_result": False,
                "is_independent_validation": False,
            })
    return {
        "method": "acquisition scoring over scalar weighted objective error",
        "acquisition": acq_name,
        "uncertainty_source": str(uncertainty_source),
        "kappa": float(kappa),
        "channels": chans,
        "weights": {c: float((weights or {}).get(c, 1.0)) for c in chans},
        "scales": {c: float((scales or {}).get(c, 1.0)) or 1.0 for c in chans},
        "incumbent_error": round(incumbent, 8),
        "incumbent_source": incumbent_source,
        "scored": scored,
        "note": ("预测均值/不确定性来自代理模型；EI/PI/UCB 仅用于概率或经验证集成"
                 "分布，区间型不确定性使用区间保守/乐观策略；不构成标定结果"),
    }


def select_next_batch(scored_result: Mapping[str, Any],
                      batch_size: int = 1,
                      min_normalized_distance: float = 0.0,
                      feature_ranges: Optional[Mapping[str, Sequence[float]]] = None) -> Dict[str, Any]:
    """Select a batch from a ``score_candidates`` result."""
    return acq.batch_select(
        scored_result.get("scored", []),
        batch_size=batch_size,
        min_normalized_distance=min_normalized_distance,
        feature_ranges=feature_ranges,
    )


def _oracle_responses(oracle: Callable[[Dict[str, float]], Any],
                      features: Mapping[str, float]) -> Dict[str, float]:
    result = oracle(dict(features))
    if hasattr(result, "responses"):
        result = result.responses
    if isinstance(result, Mapping) and "responses" in result and isinstance(result["responses"], Mapping):
        result = result["responses"]
    if not isinstance(result, Mapping):
        raise TypeError("oracle 必须返回响应字典")
    return {str(k): float(v) for k, v in result.items()}


def run_bo(model: Any,
           candidates: Sequence[Mapping[str, Any]],
           targets: Mapping[str, float],
           oracle: Callable[[Dict[str, float]], Mapping[str, float]],
           budget: int = 10,
           channels: Optional[Sequence[str]] = None,
           weights: Optional[Mapping[str, float]] = None,
           scales: Optional[Mapping[str, float]] = None,
           acquisition: str = "ei",
           kappa: float = 1.96,
           batch_size: int = 1,
           seed: int = 42,
           tolerance: Optional[float] = None,
           incumbent_error: Optional[float] = None,
           min_normalized_distance: float = 0.0,
           unidentifiable: bool = False,
           oracle_label: str = "OFFLINE_PSEUDO_ORACLE",
           oracle_is_pfc_verified: bool = False,
           uncertainty_source: str = "PROBABILISTIC_PREDICTIVE") -> Dict[str, Any]:
    """Run a budgeted BO loop against an injected oracle (never starts PFC).

    In the offline benchmark ``oracle`` returns measured PFC300 held-out
    responses and records are labelled ``OFFLINE_PSEUDO_ORACLE``. In production
    the returned request is for IT authorization, not automatic execution.
    """
    if budget < 0:
        raise ValueError("budget 不能为负")
    if batch_size < 1:
        raise ValueError("batch_size 必须 >= 1")
    if not candidates:
        raise ValueError("候选集合为空")
    chans = [str(c) for c in (channels or list(targets))]
    names = list(getattr(model, "feature_names", []))
    ranges = getattr(model, "feature_ranges", {})
    if not names:
        raise ValueError("模型缺少 feature_names，无法建立候选去重键")

    remaining = [dict(c) for c in candidates]
    history: List[Dict[str, Any]] = []
    calls = 0
    best: Optional[Dict[str, Any]] = None
    best_raw: Optional[float] = None
    current_incumbent: Optional[float] = (abs(float(incumbent_error))
                                          if incumbent_error is not None else None)
    incumbent_initial_source = ("caller" if incumbent_error is not None
                                else "center_prediction")
    stop_reason: Optional[str] = None
    if unidentifiable:
        stop_reason = "unidentifiable_requires_new_observation"

    while stop_reason is None and calls < budget:
        if not remaining:
            stop_reason = "no_candidates"
            break
        if tolerance is not None and best_raw is not None and best_raw <= tolerance:
            stop_reason = "target_reached"
            break
        scored = score_candidates(
            model, remaining, targets, channels=chans, weights=weights,
            scales=scales, acquisition=acquisition, kappa=kappa,
            incumbent_error=current_incumbent,
            uncertainty_source=uncertainty_source,
        )
        batch = select_next_batch(
            scored, batch_size=min(batch_size, budget - calls),
            min_normalized_distance=min_normalized_distance,
            feature_ranges=ranges,
        )
        selected = batch["selected"]
        if not selected:
            stop_reason = "no_in_domain_candidates"
            break
        for item in selected:
            if calls >= budget:
                break
            feat = _candidate_features(item["features"])
            key = _feature_key(feat, names)
            remaining = [c for c in remaining
                         if _feature_key(_candidate_features(c), names) != key]
            true_resp = _oracle_responses(oracle, feat)
            true_error = acq.weighted_target_error(true_resp, targets, chans,
                                                   weights, scales)
            trial = {
                "step": len(history),
                "features": feat,
                "predicted_response": item.get("predicted_response"),
                "predicted_uncertainty": item.get("predicted_uncertainty"),
                "objective_mean": item.get("objective_mean"),
                "objective_uncertainty": item.get("objective_uncertainty"),
                "acquisition": item.get("acquisition"),
                "acquisition_name": item.get("acquisition_name"),
                "domain_status": item.get("domain_status"),
                "oracle_response": true_resp,
                "true_error": round(true_error, 8),
                "true_error_raw": true_error,
                "data_status": oracle_label,
                "is_pfc_verified": bool(oracle_is_pfc_verified),
                "verification_status": "NOT_RUN",
                "is_calibration_result": False,
                "is_independent_validation": False,
                "note": "离线伪 oracle 结果不是真实 PFC 验证，也不构成标定结果"
                        if not oracle_is_pfc_verified else
                        "真实运行结果仍需独立工况验证",
            }
            history.append(trial)
            calls += 1
            if best_raw is None or true_error < best_raw:
                best_raw = true_error
                best = {"step": trial["step"], "features": feat,
                        "oracle_response": true_resp,
                        "true_error": round(true_error, 8),
                        "true_error_raw": true_error,
                        "data_status": oracle_label,
                        "verification_status": "NOT_RUN",
                        "is_calibration_result": False,
                        "is_independent_validation": False}
            current_incumbent = (best_raw if best_raw is not None
                                 else current_incumbent)
            if tolerance is not None and best_raw <= tolerance:
                stop_reason = "target_reached"
                break
    if stop_reason is None:
        stop_reason = "budget_exhausted"
    reached = (best_raw is not None and tolerance is not None
               and best_raw <= tolerance)
    return {
        "method": "budgeted BO loop with acquisition applicability guard and injected oracle",
        "method_version": "bo-2.0.1",
        "acquisition": str(acquisition).lower(),
        "kappa": float(kappa),
        "seed": int(seed),
        "budget": int(budget),
        "batch_size": int(batch_size),
        "calls_used": calls,
        "history": history,
        "best": best,
        "best_error": round(best_raw, 8) if best_raw is not None else None,
        "best_error_raw": best_raw,
        "tolerance": tolerance,
        "target_reached": bool(reached),
        "calls_to_reach_tolerance": (best["step"] + 1 if reached else None),
        "stop_reason": stop_reason,
        "incumbent_initial_source": incumbent_initial_source,
        "oracle_label": oracle_label,
        "uncertainty_source": str(uncertainty_source),
        "real_pfc_calls": None,
        "real_pfc_efficiency_status": "NOT_RUN",
        "honesty": {
            "is_calibration_result": False,
            "is_independent_validation": False,
            "is_offline_pseudo_oracle": oracle_label == "OFFLINE_PSEUDO_ORACLE",
            "never_auto_executes_pfc": True,
            "note": "BO 循环只评分与记录请求；任何真实 PFC 运行必须经 IT 授权。",
        },
    }


__all__ = [
    "score_candidates", "select_next_batch", "run_bo",
]
