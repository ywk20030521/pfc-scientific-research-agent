"""Level 2 — parameter inversion on top of a fitted forward surrogate.

Level 1 (PR0/PFC300) showed the FORWARD map (theta -> macro) is learnable for
E but weak for nu / peak strength. Level 2 asks the harder, different question:

    Given a target macro response y*, can we recover a physically reasonable,
    identifiable micro-parameter set theta* such that f(theta*) ~= y* ?

This module implements inversion with the honesty the CV 6.0 review demands:

  1. INVERSION IS NOT IDENTIFICATION OF A UNIQUE TRUE THETA.
     f: R^n -> R^m with n > m is generally non-injective; many theta map to a
     near-identical y. The primary output is therefore a SET of equivalent
     solutions and a per-parameter identifiability verdict, NOT one "best"
     parameter vector.

  2. EVERY INVERTED SET IS A CANDIDATE, NOT A CALIBRATION.
     Results carry data_status="inverted_candidate" and
     is_calibration_result=False. A real PFC run must confirm them.

  3. INVERSION IS BOUNDED BY THE FORWARD MODEL'S TRUST DOMAIN.
     Search is projected into [lo, hi] of the model's feature ranges. A target
     that can only be hit by extrapolation is reported OUT_OF_DOMAIN, never
     presented as a confident recommendation.

  4. CONSISTENCY WITH PR0 IS CHECKED, NOT ASSUMED.
     The practical identifiability measured here (spread of inverted
     solutions that all fit the target) is compared with PR0's local
     Jacobian/SVD verdict. Disagreement is surfaced, not hidden.

Algorithms (stdlib only, deterministic):
  - analytic gradient of the quadratic response surface;
  - projected Levenberg-Marquardt / Gauss-Newton least squares with weights;
  - multi-start search to expose multiple minima (equivalent solutions);
  - weighted objective over chosen response channels (single-channel ablation
    supported: E-only vs E+nu+strength);
  - solution-set identifiability: relative spread of accepted solutions per
    parameter; and a "response hit rate" per channel.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .surrogate import SurrogateModel, _dot, _solve_linear

_EPS = 1e-12


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _pair_index(i: int, j: int, n: int) -> int:
    idx = 1 + 2 * n
    for a in range(n):
        for b in range(a + 1, n):
            if a == i and b == j:
                return idx
            idx += 1
    raise ValueError("bad pair index")


def analytic_gradient(model: SurrogateModel,
                      features: Dict[str, float]) -> Dict[str, List[float]]:
    """d y_r / d x_j of the fitted quadratic, in RAW feature space.

    Compare with pr0_audit.jacobian_at which differentiates with respect to
    z-scored features; inversion needs the raw derivative to walk the actual
    parameter vector.
    """
    names = model.feature_names
    n = len(names)
    x = [float(features[name]) for name in names]
    grad: Dict[str, List[float]] = {}
    for resp in model.response_names:
        beta = model.coefficients[resp]
        row: List[float] = []
        for j in range(n):
            d = beta[1 + j] + 2.0 * beta[1 + n + j] * x[j]
            for i in range(n):
                if i == j:
                    continue
                a, b = (i, j) if i < j else (j, i)
                d += beta[_pair_index(a, b, n)] * x[i]
            row.append(d)
        grad[resp] = row
    return grad


def numerical_gradient(model: SurrogateModel, features: Dict[str, float],
                       eps: float = 1e-5) -> Dict[str, List[float]]:
    """Central finite difference — used to validate analytic_gradient."""
    out: Dict[str, List[float]] = {}
    for name in model.feature_names:
        fwd = dict(features)
        bwd = dict(features)
        fwd[name] += eps
        bwd[name] -= eps
        pf = model.predict(fwd).responses
        pb = model.predict(bwd).responses
        for r in model.response_names:
            out.setdefault(r, []).append((pf[r] - pb[r]) / (2 * eps))
    return out


def _clip_to_domain(model: SurrogateModel,
                    features: Dict[str, float]) -> Dict[str, float]:
    return {
        name: min(model.feature_ranges[name][1],
                  max(model.feature_ranges[name][0], float(features[name])))
        for name in model.feature_names
    }


# ---------------------------------------------------------------------------
# data objects
# ---------------------------------------------------------------------------

@dataclass
class InversionSpec:
    """Target macro responses, weights, and permitted parameter box."""

    targets: Dict[str, float]                       # response -> target value
    channels: Optional[List[str]] = None            # which responses to fit; None=all
    response_weights: Dict[str, float] = field(default_factory=dict)
    parameter_bounds: Optional[Dict[str, List[float]]] = None  # subset/fixed box

    def __post_init__(self) -> None:
        self.channels = list(self.channels) if self.channels else list(self.targets)
        for c in self.channels:
            if c not in self.targets:
                raise KeyError("反演通道 %s 没有目标值" % c)
        for c in self.channels:
            self.response_weights.setdefault(c, 1.0)


@dataclass
class Solution:
    """One inverted parameter vector (always a candidate, never a calibration)."""

    parameters: Dict[str, float]
    predicted: Dict[str, float]
    weighted_error: float                            # sqrt(Σ w (y-y*)²)
    channel_errors: Dict[str, float]                 # per-channel signed error
    domain_status: str
    start_id: int
    converged: bool
    iterations: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "parameters": dict(self.parameters),
            "predicted_response": dict(self.predicted),
            "weighted_error": round(self.weighted_error, 8),
            "channel_errors": {k: round(v, 8) for k, v in self.channel_errors.items()},
            "domain_status": self.domain_status,
            "start_id": self.start_id, "converged": self.converged,
            "iterations": self.iterations,
            # honesty fields — an inverted candidate is NOT a calibration result
            "data_status": "inverted_candidate",
            "is_calibration_result": False,
            "is_independent_validation": False,
            "verification_status": "NOT_RUN",
        }


@dataclass
class InversionResult:
    spec: InversionSpec
    model_id: str
    solutions: List[Solution]
    accepted: List[Solution]
    method: str
    seed: int
    rejection_reasons: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        accepted = [s for s in self.accepted]
        return {
            "level": "LEVEL2_INVERSION",
            "model_id": self.model_id,
            "method": self.method,
            "seed": self.seed,
            "targets": dict(self.spec.targets),
            "channels": list(self.spec.channels or []),
            "response_weights": dict(self.spec.response_weights),
            "n_starts": len(self.solutions),
            "n_accepted": len(accepted),
            "rejection_reasons": dict(self.rejection_reasons),
            "solutions": [s.to_dict() for s in self.solutions],
            "accepted_solutions": [s.to_dict() for s in accepted],
            "honesty": {
                "output_is_parameter_candidate_set": True,
                "unique_true_parameters_claimed": False,
                "is_calibration_result": False,
                "is_independent_validation": False,
                "requires_real_pfc_confirmation": True,
                "note": "反演基于正向代理模型在训练域内的拟合；等效解与可辨识性"
                        "限制必须同时报告，不得把任一候选参数组当作唯一真值。",
            },
        }


# ---------------------------------------------------------------------------
# core inversion: projected multi-start Gauss-Newton / Levenberg-Marquardt
# ---------------------------------------------------------------------------

def invert(model: SurrogateModel, spec: InversionSpec,
           n_starts: int = 12, seed: int = 42, max_iter: int = 120,
           accept_error: float = 0.05, lam0: float = 1e-3,
           tol_scale: Optional[Dict[str, float]] = None) -> InversionResult:
    """Find parameter vectors whose forward prediction matches spec.targets.

    ``accept_error`` is an ABSOLUTE weighted-RMS threshold (in target units,
    after response weighting). Whether a value is "good enough" depends on the
    target material's tolerance and is a scientific decision — the caller must
    set it; there is no universal acceptance number.

    ``tol_scale`` optionally normalises each channel residual (e.g. divide by
    the model's out-of-sample RMSE) so the weighted error is dimensionless.
    """
    if not spec.channels:
        raise ValueError("反演通道为空")
    for c in spec.channels:
        if c not in model.response_names:
            raise KeyError("目标指标不在模型响应中: %s" % c)

    names = list(model.feature_names)
    n = len(names)
    channels = list(spec.channels or [])
    m = len(channels)
    weights = [float(spec.response_weights.get(c, 1.0)) for c in channels]
    scales = [float((tol_scale or {}).get(c, 1.0)) or 1.0 for c in channels]

    bounds = spec.parameter_bounds or {name: list(model.feature_ranges[name])
                                       for name in names}
    lo = [float(bounds[name][0]) for name in names]
    hi = [float(bounds[name][1]) for name in names]
    if any(h <= l for l, h in zip(lo, hi)):
        raise ValueError("参数上界必须大于下界")

    def residual(x: List[float]) -> Tuple[List[float], float]:
        feats = {names[i]: x[i] for i in range(n)}
        pred = model.predict(feats).responses
        errs = [(pred[c] - spec.targets[c]) / scales[k] for k, c in enumerate(channels)]
        objective = sum(w * e * e for w, e in zip(weights, errs))
        return errs, objective

    def solve(start_x: List[float], start_id: int) -> Solution:
        x = list(start_x)
        lam = lam0
        obj_prev = residual(x)[1]
        converged = False
        it = 0
        for it in range(max_iter):
            errs, obj = residual(x)
            grad = analytic_gradient(model, {names[i]: x[i] for i in range(n)})
            # Gauss-Newton matrix A = J' W J, b = -J' W e
            A = [[0.0] * n for _ in range(n)]
            b = [0.0] * n
            for k, c in enumerate(channels):
                w = weights[k]
                g = [grad[c][j] / scales[k] for j in range(n)]
                for i in range(n):
                    b[i] -= w * g[i] * errs[k]
                    for j in range(n):
                        A[i][j] += w * g[i] * g[j]
            for i in range(n):
                A[i][i] += lam * (A[i][i] or 1.0)
            try:
                step = _solve_linear(A, b)
            except ValueError:
                lam *= 10.0
                continue
            # projected step
            xt = [min(hi[i], max(lo[i], x[i] + step[i])) for i in range(n)]
            _, obj_new = residual(xt)
            if obj_new < obj - 1e-14:
                x = xt
                obj_prev = obj_new
                lam = max(lam * 0.4, 1e-10)
                if max(abs(s) for s in step) < 1e-8:
                    converged = True
                    break
            else:
                lam = min(lam * 8.0, 1e8)
                if lam >= 1e8:
                    break
        errs, obj = residual(x)
        feats = {names[i]: x[i] for i in range(n)}
        pred = model.predict(feats)
        return Solution(
            parameters=feats,
            predicted={c: pred.responses[c] for c in model.response_names},
            weighted_error=round(math.sqrt(obj / max(m, 1)), 8),
            channel_errors={c: round(errs[k] * scales[k], 8)
                            for k, c in enumerate(channels)},
            domain_status=pred.domain_status,
            start_id=start_id, converged=converged, iterations=it,
        )

    rng = random.Random(seed)
    starts: List[List[float]] = []
    # deterministic, reproducible multi-start inside the (possibly restricted) box
    for sid in range(n_starts):
        if sid == 0:
            start = [(l + h) / 2.0 for l, h in zip(lo, hi)]
        else:
            start = [l + rng.random() * (h - l) for l, h in zip(lo, hi)]
        starts.append(start)

    solutions = [solve(start, sid) for sid, start in enumerate(starts)]
    accepted: List[Solution] = []
    reasons: Dict[str, int] = {}
    for s in solutions:
        if s.weighted_error > accept_error:
            reasons["weighted_error_above_threshold"] = reasons.get(
                "weighted_error_above_threshold", 0) + 1
        elif s.domain_status == "HIGH_EXTRAPOLATION":
            reasons["out_of_domain"] = reasons.get("out_of_domain", 0) + 1
        else:
            accepted.append(s)

    return InversionResult(
        spec=spec, model_id=model.model_id, solutions=solutions,
        accepted=sorted(accepted, key=lambda s: s.weighted_error),
        method="projected multi-start Gauss-Newton/Levenberg-Marquardt on the "
               "analytic gradient of the fitted quadratic response surface",
        seed=seed, rejection_reasons=reasons,
    )


# ---------------------------------------------------------------------------
# equivalent solutions & practical identifiability of the inverted solution SET
# ---------------------------------------------------------------------------

def solution_spread(result: InversionResult) -> Dict[str, Any]:
    """Relative spread of accepted solutions per parameter (practical identifiability).

    A small spread means every solution that fits the target agrees on that
    parameter; a large spread means the target does not constrain it (equivalent
    solutions). This is a SOLUTION-SET, data-driven view complementary to PR0's
    local Jacobian/SVD.
    """
    sols = result.accepted
    if not sols:
        return {"n_solutions": 0, "per_parameter": {}, "note": "无可接受解，无法评估散布"}
    names = list(sols[0].parameters)
    bounds = result.spec.parameter_bounds or {}
    per: Dict[str, Any] = {}
    for j, name in enumerate(names):
        vals = [s.parameters[name] for s in sols]
        rng = max(vals) - min(vals)
        span = (bounds[name][1] - bounds[name][0]) if name in bounds else 0.0
        if not span:
            # fall back to the model domain via the first solution's model is
            # unavailable here; use observed spread scale instead
            span = max(abs(v) for v in vals) or 1.0
        rel = rng / span
        if rel <= 0.10:
            verdict = "STABLE"
        elif rel <= 0.40:
            verdict = "MODERATE"
        else:
            verdict = "NOT_CONSTRAINED"
        per[name] = {
            "min": round(min(vals), 6), "max": round(max(vals), 6),
            "range": round(rng, 6), "relative_range": round(rel, 6),
            "verdict": verdict,
        }
    return {
        "n_solutions": len(sols),
        "per_parameter": per,
        "method": "relative range (max-min)/(domain span) of accepted inverted "
                  "solutions; <=0.10 STABLE, <=0.40 MODERATE, else NOT_CONSTRAINED",
        "note": "这是解集层面的实用可辨识性（模型+目标相关），不是 DEM 的结构可辨识性证明",
    }


def equivalent_solutions(result: InversionResult,
                         response_tol: float = 1e-3,
                         parameter_tol: float = 0.05) -> Dict[str, Any]:
    """Detect distinct parameter vectors with near-identical predicted response.

    Two accepted solutions are an equivalent pair when their predicted macro
    responses differ by less than ``response_tol`` (absolute, per channel) but
    their normalised parameter vectors differ by more than ``parameter_tol``.
    """
    sols = result.accepted
    if len(sols) < 2:
        return {"has_equivalent_solutions": False, "n_pairs": 0,
                "note": "可接受解不足两组"}
    channels = list(result.spec.channels or [])
    names = list(sols[0].parameters)
    bounds = result.spec.parameter_bounds or {}
    spans = []
    for name in names:
        span = (bounds[name][1] - bounds[name][0]) if name in bounds else 0.0
        spans.append(span or 1.0)
    pairs: List[Dict[str, Any]] = []
    for i in range(len(sols)):
        for j in range(i + 1, len(sols)):
            a, b = sols[i], sols[j]
            resp_gap = max(abs(a.predicted[c] - b.predicted[c]) for c in channels)
            param_gap = max(abs(a.parameters[name] - b.parameters[name]) / spans[k]
                            for k, name in enumerate(names))
            if resp_gap <= response_tol and param_gap > parameter_tol:
                pairs.append({
                    "solution_a": a.start_id, "solution_b": b.start_id,
                    "max_response_gap": round(resp_gap, 8),
                    "max_normalised_parameter_gap": round(param_gap, 6),
                })
    return {
        "has_equivalent_solutions": bool(pairs),
        "n_pairs": len(pairs),
        "response_tol": response_tol,
        "parameter_tol": parameter_tol,
        "examples": pairs[:8],
        "conclusion": ("同一宏观目标对应多组不同细观参数：参数不可唯一识别，"
                       "应增加区分力强的观测/工况，而非选定一组直接冻结"
                       if pairs else "当前容差下未发现参数差异显著的等效解"),
    }


def consistency_with_pr0(inversion_spread: Dict[str, Any],
                         pr0_verdicts: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Cross-check solution-set verdicts against PR0 Jacobian/SVD verdicts.

    PR0 verdicts use IDENTIFIABLE / WEAKLY_IDENTIFIABLE / UNIDENTIFIABLE.
    Here we map STABLE->IDENTIFIABLE, MODERATE->WEAKLY_IDENTIFIABLE,
    NOT_CONSTRAINED->UNIDENTIFIABLE and report agreement per parameter.
    """
    mapping = {"STABLE": "IDENTIFIABLE", "MODERATE": "WEAKLY_IDENTIFIABLE",
               "NOT_CONSTRAINED": "UNIDENTIFIABLE"}
    rows: List[Dict[str, Any]] = []
    per = inversion_spread.get("per_parameter", {})
    for name, block in per.items():
        inv_v = mapping.get(block.get("verdict"), "UNKNOWN")
        pr0_v = pr0_verdicts.get(name, {}).get("verdict", "MISSING")
        rows.append({
            "parameter": name,
            "pr0_local_svd": pr0_v,
            "level2_solution_set": inv_v,
            "agree": (pr0_v == inv_v),
        })
    agreements = sum(1 for r in rows if r["agree"])
    return {
        "rows": rows,
        "n_agree": agreements,
        "n_total": len(rows),
        "agreement_rate": round(agreements / len(rows), 6) if rows else 0.0,
        "caveat": "PR0 是模型局部灵敏度，Level 2 是解集散布；两者一致增强置信，"
                  "不一致时应以更强证据（真实多工况）为准，不得择一掩盖。",
    }


# ---------------------------------------------------------------------------
# single-channel ablation & response-hit diagnostics
# ---------------------------------------------------------------------------

def structural_underdetermination(n_parameters: int,
                                  n_channels: int) -> Dict[str, Any]:
    """Report the degrees-of-freedom argument for inverse non-uniqueness.

    A smooth map f: R^n -> R^m with n > m cannot be injective: if a solution
    exists, its pre-image is generically a manifold of dimension >= n - m.
    This is a structural property of the parameter/observation counts, not a
    defect of any optimiser, and it is the strongest reason Level 2 must output
    a candidate SET rather than a single "best" theta.
    """
    dof = n_parameters - n_channels
    return {
        "n_parameters": n_parameters,
        "n_observation_channels": n_channels,
        "null_space_dimension_lower_bound": dof,
        "structurally_injective": dof <= 0,
        "conclusion": (
            "参数数(%d) > 观测通道数(%d)，解集至少存在 %d 维自由度；即使代理"
            "完全拟合，宏观响应也不能唯一确定细观参数。必须增加区分力强的观测"
            "（BTS/峰后/多围压/破坏机制）而非缩小搜索范围制造唯一解。"
            % (n_parameters, n_channels, dof)
            if dof > 0 else
            "观测数不少于参数数， injective 仍需在数据覆盖与噪声下验证，不由计数保证。"),
    }


def channel_ablation(model: SurrogateModel, spec: InversionSpec,
                     channel_sets: Sequence[Sequence[str]],
                     n_starts: int = 12, seed: int = 42,
                     max_iter: int = 120, accept_error: float = 0.05,
                     tol_scale: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """Compare inversion with different macro-observation sets.

    The scientific question (review item 2/7): does adding BTS / a second
    channel actually reduce parameter ambiguity, or does E alone already
    produce a unique-looking but spurious solution?
    """
    out: Dict[str, Any] = {}
    for idx, chans in enumerate(channel_sets):
        chans = list(chans)
        sub_spec = InversionSpec(
            targets=spec.targets, channels=chans,
            response_weights={c: spec.response_weights.get(c, 1.0) for c in chans},
            parameter_bounds=spec.parameter_bounds,
        )
        res = invert(model, sub_spec, n_starts=n_starts, seed=seed + idx,
                     max_iter=max_iter, accept_error=accept_error,
                     tol_scale=tol_scale)
        spread = solution_spread(res)
        equiv = equivalent_solutions(res)
        stable = [k for k, v in spread.get("per_parameter", {}).items()
                  if v["verdict"] == "STABLE"]
        out["+".join(chans)] = {
            "n_channels": len(chans),
            "n_accepted": len(res.accepted),
            "best_weighted_error": (res.accepted[0].weighted_error
                                    if res.accepted else None),
            "stable_parameters": stable,
            "n_stable": len(stable),
            "has_equivalent_solutions": equiv["has_equivalent_solutions"],
            "n_equivalent_pairs": equiv["n_pairs"],
            "relative_ranges": {k: v["relative_range"]
                                for k, v in spread.get("per_parameter", {}).items()},
        }
    out["interpretation"] = (
        "比较不同观测通道下可接受解的参数散布与等效解数量：加入更多指标若"
        "降低散布/减少等效解，说明该指标提供了额外区分力；否则该指标对当前"
        "参数无约束贡献。不得仅凭通道更多就宣称参数可辨识。")
    return out


__all__ = [
    "InversionSpec", "Solution", "InversionResult", "invert",
    "analytic_gradient", "numerical_gradient", "solution_spread",
    "equivalent_solutions", "consistency_with_pr0", "channel_ablation",
    "structural_underdetermination",
]
