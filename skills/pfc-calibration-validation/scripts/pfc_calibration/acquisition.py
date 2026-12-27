"""CV-PR4 acquisition functions and batch selection (standard library only).

The BO layer works on a scalar *objective error* (lower is better): weighted
RMS mismatch between predicted macro responses and calibration targets. All
functions here take the predictive mean and uncertainty of that scalar (or of
one response) and return an acquisition score. They are proxy computations:
they never execute PFC and never turn a prediction into a calibration result.

Implemented acquisitions:
  - EI   expected improvement against a fixed incumbent;
  - PI   probability of improvement;
  - UCB  lower confidence bound for minimization (``mean - kappa * sigma``).

Uncertainty is explicitly a proxy derived from the surrogate prediction
intervals (residual/leverage or conformal half-width), not a Bayesian
posterior. EHVI/multi-objective acquisition belongs to CV-PR5 and is not
implemented here.
"""

from __future__ import annotations

import math
import random
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_EPS = 1e-12


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _norm_pdf(z: float) -> float:
    return math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)


def _improvement_mean(mean: float, incumbent: float, maximize: bool) -> float:
    return (float(mean) - float(incumbent)) if maximize else (float(incumbent) - float(mean))


def expected_improvement(mean: float, sigma: float, incumbent: float,
                         maximize: bool = False) -> float:
    """Closed-form expected improvement for N(mean, sigma^2) vs incumbent.

    For minimization (default) improvement is ``incumbent - Y``; the result is
    non-negative and reduces to ``max(0, incumbent - mean)`` as sigma -> 0.
    """
    mu = float(mean)
    sd = max(0.0, float(sigma))
    imp = _improvement_mean(mu, incumbent, maximize)
    if not math.isfinite(mu) or not math.isfinite(incumbent):
        return 0.0
    if sd <= _EPS:
        return max(0.0, imp)
    z = imp / sd
    return max(0.0, imp * _norm_cdf(z) + sd * _norm_pdf(z))


def probability_of_improvement(mean: float, sigma: float, incumbent: float,
                               maximize: bool = False) -> float:
    """Probability that a candidate improves the fixed incumbent."""
    mu = float(mean)
    incumbent = float(incumbent)
    sd = max(0.0, float(sigma))
    if not math.isfinite(mu) or not math.isfinite(incumbent):
        return 0.0
    imp = _improvement_mean(mu, incumbent, maximize)
    if sd <= _EPS:
        return 1.0 if imp > 0.0 else 0.0
    return min(1.0, max(0.0, _norm_cdf(imp / sd)))


def upper_confidence_bound(mean: float, sigma: float, kappa: float = 1.96,
                           maximize: bool = False) -> float:
    """Confidence bound acquisition.

    For maximization this is the standard UCB ``mean + kappa*sigma``. For
    minimization (the CV calibration default) this returns the lower
    confidence bound ``mean - kappa*sigma``; ranking is descending so lower is
    better. ``kappa`` controls exploration.
    """
    sd = max(0.0, float(sigma))
    k = max(0.0, float(kappa))
    return float(mean) + (k * sd if maximize else -k * sd)


def expected_improvement_monte_carlo(mean: float, sigma: float, incumbent: float,
                                     maximize: bool = False,
                                     draws: int = 20000,
                                     seed: int = 42) -> float:
    """Monte-Carlo check for ``expected_improvement`` (fixed seed)."""
    rng = random.Random(int(seed))
    sd = max(0.0, float(sigma))
    total = 0.0
    for _ in range(int(draws)):
        sample = float(mean) + sd * rng.gauss(0.0, 1.0)
        total += max(0.0, _improvement_mean(sample, incumbent, maximize))
    return total / max(1, int(draws))


def score_acquisition(name: str, mean: float, sigma: float, incumbent: float,
                      kappa: float = 1.96, maximize: bool = False) -> float:
    name = str(name).lower()
    if name == "ei":
        return expected_improvement(mean, sigma, incumbent, maximize)
    if name == "pi":
        return probability_of_improvement(mean, sigma, incumbent, maximize)
    if name == "ucb":
        return upper_confidence_bound(mean, sigma, kappa, maximize)
    raise ValueError("未知采集函数: %s（支持 ei / pi / ucb）" % name)


PROBABILISTIC_UNCERTAINTY_SOURCES = {"PROBABILISTIC_PREDICTIVE"}
ENSEMBLE_UNCERTAINTY_SOURCES = {"ENSEMBLE_PROXY_UNCERTAINTY"}
INTERVAL_UNCERTAINTY_SOURCES = {"CONFORMAL_INTERVAL", "INTERVAL_BOUND"}
ALL_UNCERTAINTY_SOURCES = (PROBABILISTIC_UNCERTAINTY_SOURCES
                           | ENSEMBLE_UNCERTAINTY_SOURCES
                           | INTERVAL_UNCERTAINTY_SOURCES
                           | {"NONE"})


def validate_acquisition_applicability(acquisition: str,
                                       uncertainty_source: str) -> None:
    """Enforce the statistical applicability of acquisition functions (R2).

    EI/PI/UCB require a calibrated probabilistic predictive distribution (or a
    validated ensemble predictive distribution). A conformal/interval-only
    uncertainty source must use the interval-based conservative/optimistic
    strategies and must never be treated as a Gaussian sigma.
    """
    name = str(acquisition).lower()
    source = str(uncertainty_source).upper()
    if source not in ALL_UNCERTAINTY_SOURCES:
        raise ValueError("未知 uncertainty_source: %s" % uncertainty_source)
    if name in ("ei", "pi", "ucb"):
        if source in INTERVAL_UNCERTAINTY_SOURCES or source == "NONE":
            raise ValueError(
                "采集函数 %s 需要概率预测分布或经验证集成预测；conformal/区间"
                "不确定性 (%s) 不得直接当作高斯标准差使用，请改用 "
                "interval_conservative / interval_optimistic" % (name, source))
    elif name in ("interval_conservative", "interval_optimistic"):
        if source in PROBABILISTIC_UNCERTAINTY_SOURCES:
            # allowed but caller should usually use probabilistic acquisition
            return
        if source == "NONE":
            raise ValueError("区间采集策略需要预测区间半宽，当前 uncertainty_source=NONE")
    else:
        raise ValueError("未知采集函数: %s" % acquisition)


def weighted_interval_error(predicted: Mapping[str, float],
                            targets: Mapping[str, float],
                            uncertainty: Mapping[str, float],
                            channels: Sequence[str],
                            weights: Optional[Mapping[str, float]] = None,
                            scales: Optional[Mapping[str, float]] = None,
                            bound: str = "upper") -> float:
    """Weighted RMS interval bound on the absolute target error.

    For each channel the absolute error |pred-target| lies in
    [max(0, |pred-target| - h), |pred-target| + h] when h is a prediction
    interval half-width. ``bound='upper'`` is conservative (risk-averse),
    ``bound='lower'`` is optimistic (exploratory). This is an explicit
    interval-based acquisition score, NOT a Gaussian probability statement.
    """
    chans = [str(c) for c in channels]
    if not chans:
        raise ValueError("channels 不能为空")
    if bound not in ("upper", "lower"):
        raise ValueError("bound 只能是 upper 或 lower")
    total = 0.0
    for c in chans:
        w = float((weights or {}).get(c, 1.0))
        sc = float((scales or {}).get(c, 1.0)) or 1.0
        base = abs(float(predicted[c]) - float(targets[c])) / sc
        half = abs(float(uncertainty.get(c, 0.0))) / sc
        value = base + half if bound == "upper" else max(0.0, base - half)
        total += w * value * value
    return math.sqrt(total / len(chans))


def weighted_target_error(predicted: Mapping[str, float],
                          targets: Mapping[str, float],
                          channels: Sequence[str],
                          weights: Optional[Mapping[str, float]] = None,
                          scales: Optional[Mapping[str, float]] = None) -> float:
    """Weighted RMS error of predicted macro responses against targets."""
    chans = [str(c) for c in channels]
    if not chans:
        raise ValueError("channels 不能为空")
    total = 0.0
    for c in chans:
        w = float((weights or {}).get(c, 1.0))
        s = float((scales or {}).get(c, 1.0)) or 1.0
        e = (float(predicted[c]) - float(targets[c])) / s
        total += w * e * e
    return math.sqrt(total / len(chans))


def objective_uncertainty(uncertainty: Mapping[str, float],
                          channels: Sequence[str],
                          weights: Optional[Mapping[str, float]] = None,
                          scales: Optional[Mapping[str, float]] = None) -> float:
    """Conservative proxy uncertainty of the weighted objective error.

    Uses the per-channel prediction interval half-widths as independent
    contributions (RMS propagation). It is a ranking uncertainty proxy, not a
    Bayesian posterior variance.
    """
    chans = [str(c) for c in channels]
    if not chans:
        raise ValueError("channels 不能为空")
    total = 0.0
    for c in chans:
        w = float((weights or {}).get(c, 1.0))
        s = float((scales or {}).get(c, 1.0)) or 1.0
        u = abs(float(uncertainty.get(c, 0.0))) / s
        total += w * u * u
    return math.sqrt(total / len(chans))


def _parameter_distance(a: Mapping[str, float], b: Mapping[str, float],
                        ranges: Mapping[str, Sequence[float]]) -> float:
    gaps = []
    for name, bounds in ranges.items():
        if name not in a or name not in b:
            continue
        lo, hi = float(bounds[0]), float(bounds[1])
        span = (hi - lo) or 1.0
        gaps.append(abs(float(a[name]) - float(b[name])) / span)
    return max(gaps) if gaps else 0.0


def batch_select(scored: Sequence[Mapping[str, Any]],
                 batch_size: int = 1,
                 acquisition_key: str = "acquisition",
                 objective_key: str = "objective_mean",
                 min_normalized_distance: float = 0.0,
                 feature_ranges: Optional[Mapping[str, Sequence[float]]] = None) -> Dict[str, Any]:
    """Greedy de-correlated batch selection from scored candidates.

    Out-of-domain candidates (``ranking_allowed=False`` or
    ``domain_status=HIGH_EXTRAPOLATION``) are excluded. Ties are broken by the
    lower objective mean. Optional ``min_normalized_distance`` prevents a batch
    from selecting near-duplicate parameter vectors.
    """
    if batch_size < 1:
        raise ValueError("batch_size 必须 >= 1")
    eligible: List[Mapping[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    for item in scored:
        allowed = item.get("ranking_allowed", True)
        status = item.get("domain_status", "IN_DOMAIN")
        if not allowed or status == "HIGH_EXTRAPOLATION":
            excluded.append({
                "features": dict(item.get("features", {})),
                "reason": item.get("exclusion_reason", "HIGH_EXTRAPOLATION"),
                "domain_status": status,
            })
        else:
            eligible.append(item)
    ordered = sorted(
        eligible,
        key=lambda it: (-float(it.get(acquisition_key, 0.0)),
                        float(it.get(objective_key, 0.0))),
    )
    selected: List[Mapping[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    for item in ordered:
        if len(selected) >= batch_size:
            break
        if (min_normalized_distance > 0.0 and feature_ranges is not None
                and selected):
            dist = min(_parameter_distance(item.get("features", {}),
                                           s.get("features", {}), feature_ranges)
                       for s in selected)
            if dist < min_normalized_distance:
                skipped.append({
                    "features": dict(item.get("features", {})),
                    "reason": "too_close_to_selected",
                    "min_normalized_distance": round(dist, 6),
                })
                continue
        selected.append(item)
    return {
        "selected": [dict(s) for s in selected],
        "skipped": skipped,
        "excluded": excluded,
        "n_eligible": len(eligible),
        "batch_size": batch_size,
        "min_normalized_distance": min_normalized_distance,
    }


__all__ = [
    "expected_improvement", "probability_of_improvement",
    "upper_confidence_bound", "expected_improvement_monte_carlo",
    "score_acquisition", "weighted_target_error", "objective_uncertainty",
    "batch_select",
]
