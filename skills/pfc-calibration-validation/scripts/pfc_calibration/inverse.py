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
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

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
# model-agnostic forward adapter
# ---------------------------------------------------------------------------

class ForwardModelAdapter:
    """Uniform view over a quadratic surrogate, a RegisteredModel or any
    object exposing feature_names / response_names / feature_ranges / predict.

    Analytic gradients are used for quadratic response surfaces. Other model
    families use central finite differences in raw feature space; this keeps
    the inversion solver model-agnostic while retaining the tested analytic
    gradient for the Level 2 baseline.
    """

    def __init__(self, model: Any, fd_eps: float = 1e-5) -> None:
        if not hasattr(model, "feature_names") or not hasattr(model, "response_names"):
            raise TypeError("反演模型必须暴露 feature_names / response_names")
        if not hasattr(model, "feature_ranges") or not hasattr(model, "predict"):
            raise TypeError("反演模型必须暴露 feature_ranges / predict")
        self.model = model
        self.model_id = str(getattr(model, "model_id", "unknown-model"))
        self.model_family = str(getattr(model, "model_family", "quadratic"))
        self.feature_names = [str(f) for f in model.feature_names]
        self.response_names = [str(r) for r in model.response_names]
        self.feature_ranges = {
            str(k): [float(v[0]), float(v[1])]
            for k, v in dict(model.feature_ranges).items()
        }
        missing = [f for f in self.feature_names if f not in self.feature_ranges]
        if missing:
            raise ValueError("feature_ranges 缺少特征: %s" % missing)
        self.fd_eps = float(fd_eps)

    def _prediction(self, features: Dict[str, float]) -> Any:
        return self.model.predict({k: float(v) for k, v in features.items()})

    def predict(self, features: Dict[str, float]) -> Dict[str, float]:
        result = self._prediction(features)
        if hasattr(result, "responses"):
            result = result.responses
        if isinstance(result, dict) and "responses" in result and isinstance(result["responses"], dict):
            result = result["responses"]
        if not isinstance(result, dict):
            raise TypeError("模型 predict() 必须返回响应字典或含 responses 的预测对象")
        return {str(k): float(v) for k, v in result.items()}

    def uncertainty(self, features: Dict[str, float]) -> Dict[str, float]:
        """Return per-response prediction interval half-widths if the model has them."""
        result = self._prediction(features)
        raw = getattr(result, "uncertainty", None)
        if raw is None and isinstance(result, Mapping):
            raw = result.get("uncertainty", {})
        if not isinstance(raw, Mapping):
            return {r: 0.0 for r in self.response_names}
        return {r: abs(float(raw.get(r, 0.0))) for r in self.response_names}

    def domain_status(self, features: Dict[str, float]) -> str:
        if hasattr(self.model, "domain_status"):
            try:
                return str(self.model.domain_status(features))
            except Exception:
                pass
        extrap = near = False
        for name, (lo, hi) in self.feature_ranges.items():
            v = float(features[name])
            span = (hi - lo) or 1.0
            if v < lo or v > hi:
                extrap = True
            elif (v - lo) / span < 0.05 or (hi - v) / span < 0.05:
                near = True
        return ("HIGH_EXTRAPOLATION" if extrap
                else "NEAR_BOUNDARY" if near else "IN_DOMAIN")

    def _quadratic_underlying(self) -> Optional[SurrogateModel]:
        raw = self.model
        if isinstance(raw, SurrogateModel):
            return raw
        if getattr(raw, "model_family", None) == "quadratic":
            quad = getattr(raw, "_quadratic", None)
            if isinstance(quad, SurrogateModel):
                return quad
        return None

    def gradient(self, features: Dict[str, float]) -> Dict[str, List[float]]:
        quad = self._quadratic_underlying()
        if quad is not None:
            return analytic_gradient(quad, features)
        if hasattr(self.model, "gradient"):
            grad = self.model.gradient(features)
            return {str(r): [float(v) for v in grad[str(r)]]
                    for r in self.response_names}
        out: Dict[str, List[float]] = {r: [] for r in self.response_names}
        for name in self.feature_names:
            x = float(features[name])
            step = max(1e-7, self.fd_eps * max(1.0, abs(x)))
            fwd = dict(features)
            bwd = dict(features)
            fwd[name] = x + step
            bwd[name] = x - step
            pf = self.predict(fwd)
            pb = self.predict(bwd)
            for r in self.response_names:
                out[r].append((pf[r] - pb[r]) / (2.0 * step))
        return out


def as_forward_adapter(model: Any) -> ForwardModelAdapter:
    if isinstance(model, ForwardModelAdapter):
        return model
    return ForwardModelAdapter(model)


def check_target_domain(targets: Dict[str, float],
                        response_domain: Optional[Dict[str, Sequence[float]]],
                        channels: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Check whether inversion targets lie inside a declared response domain.

    The response domain is a declared applicability interval per macro response
    (for example the min/max of training-sample responses). A target outside it
    is reported ``OUT_OF_DOMAIN`` instead of being silently inverted.
    """
    if response_domain is None:
        return {"checked": False, "in_domain": True, "out_of_domain_channels": [],
                "detail": {}}
    chans = list(channels or targets)
    detail: Dict[str, Any] = {}
    outside: List[str] = []
    for c in chans:
        if c not in response_domain:
            continue
        lo, hi = float(response_domain[c][0]), float(response_domain[c][1])
        value = float(targets[c])
        ok = lo <= value <= hi
        detail[c] = {"target": value, "domain": [lo, hi], "in_domain": ok}
        if not ok:
            outside.append(c)
    return {
        "checked": True,
        "in_domain": not outside,
        "out_of_domain_channels": outside,
        "detail": detail,
        "note": "目标超出代理响应域时只能返回 OUT_OF_DOMAIN 诊断，不能作为标定候选",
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
    target_roles: Dict[str, str] = field(default_factory=dict)  # calibration/auxiliary/validation
    uncertainty_weight: float = 0.0             # lambda in J2 = J1 + lambda * U
    uncertainty_label: str = "UNCONFIGURED"     # PROBABILISTIC / ENSEMBLE / INTERVAL_BOUND

    def __post_init__(self) -> None:
        self.channels = list(self.channels) if self.channels else list(self.targets)
        for c in self.channels:
            if c not in self.targets:
                raise KeyError("反演通道 %s 没有目标值" % c)
        for c in self.channels:
            self.response_weights.setdefault(c, 1.0)
            role = self.target_roles.get(c, "calibration")
            if role not in ("calibration", "auxiliary"):
                raise ValueError(
                    "目标隔离：通道 %s 的 role=%s 不得进入反演目标（验证目标必须隔离）"
                    % (c, role))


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
    uncertainty: Dict[str, float] = field(default_factory=dict)
    uncertainty_value: Optional[float] = None
    objective_j2: Optional[float] = None
    local_diagnostics: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "parameters": dict(self.parameters),
            "predicted_response": dict(self.predicted),
            "weighted_error": round(self.weighted_error, 8),
            "channel_errors": {k: round(v, 8) for k, v in self.channel_errors.items()},
            "domain_status": self.domain_status,
            "start_id": self.start_id, "converged": self.converged,
            "iterations": self.iterations,
            "uncertainty": {k: round(float(v), 8) for k, v in self.uncertainty.items()},
            "uncertainty_value": (round(self.uncertainty_value, 8)
                                  if self.uncertainty_value is not None else None),
            "objective_j2": (round(self.objective_j2, 8)
                             if self.objective_j2 is not None else None),
            "local_diagnostics": dict(self.local_diagnostics),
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
    status: str = "CANDIDATE_SET"       # CANDIDATE_SET | OUT_OF_DOMAIN
    domain_check: Optional[Dict[str, Any]] = None
    model_family: str = ""
    resolved_bounds: Dict[str, List[float]] = field(default_factory=dict)
    parameter_scaling: str = "normalized [0,1] per parameter bounds"
    uncertainty_weight: float = 0.0
    uncertainty_label: str = "UNCONFIGURED"

    def to_dict(self) -> Dict[str, Any]:
        accepted = [s for s in self.accepted]
        return {
            "level": "LEVEL2_INVERSION",
            "status": self.status,
            "model_id": self.model_id,
            "model_family": self.model_family,
            "method": self.method,
            "seed": self.seed,
            "targets": dict(self.spec.targets),
            "channels": list(self.spec.channels or []),
            "response_weights": dict(self.spec.response_weights),
            "parameter_scaling": self.parameter_scaling,
            "resolved_bounds": {k: list(v) for k, v in self.resolved_bounds.items()},
            "uncertainty_weight": float(self.uncertainty_weight),
            "uncertainty_label": self.uncertainty_label,
            "target_roles": dict(self.spec.target_roles),
            "domain_check": self.domain_check,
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

def _local_jacobian_summary(adapter: "ForwardModelAdapter",
                            features: Dict[str, float],
                            rank_threshold: float = 0.1) -> Dict[str, Any]:
    """Local Jacobian SVD summary at one parameter point (PR0-equivalent)."""
    from .pr0_audit import _jacobi_eigen
    names = list(adapter.feature_names)
    responses = list(adapter.response_names)
    n = len(names)
    grad = adapter.gradient(features)
    acc = [[float(grad[r][j]) for j in range(n)] for r in responses]
    gram = [[sum(acc[ri][i] * acc[ri][j] for ri in range(len(responses)))
             for j in range(n)] for i in range(n)]
    eig, _ = _jacobi_eigen(gram)
    sing = sorted([math.sqrt(max(float(v), 0.0)) for v in eig], reverse=True)
    ratio = sing[0] if sing and sing[0] > _EPS else 1.0
    normalised = [sv / ratio for sv in sing]
    rank = sum(1 for v in normalised if v >= rank_threshold)
    condition = ratio / (sing[-1] if sing and sing[-1] > _EPS else _EPS)
    return {
        "singular_values_normalized": [round(v, 6) for v in normalised],
        "condition_number": round(condition, 4),
        "rank_threshold": float(rank_threshold),
        "effective_rank": int(rank),
        "local_effective_dof": int(n - rank),
        "weak_direction_count": int(sum(1 for v in normalised if v < rank_threshold)),
        "regularity_note": ("局部有效秩与 n-rank_eff(J) 需在映射光滑且局部秩"
                            "稳定的正则性条件下解释；不是 DEM 结构可辨识性证明"),
    }


def invert(model: Any, spec: InversionSpec,
           n_starts: int = 12, seed: int = 42, max_iter: int = 120,
           accept_error: float = 0.05, lam0: float = 1e-3,
           tol_scale: Optional[Dict[str, float]] = None,
           response_domain: Optional[Dict[str, Sequence[float]]] = None,
           solver: str = "lm",
           uncertainty_fn: Optional[Callable[[Mapping[str, float]], Mapping[str, float]]] = None,
           rank_threshold: float = 0.1) -> InversionResult:
    """Find parameter vectors whose forward prediction matches spec.targets.

    The optimisation runs in NORMALISED parameter coordinates
    ``z_j = (x_j - lo_j) / (hi_j - lo_j)`` so different physical units do not
    dominate the gradient; returned parameters are in physical units.

    ``spec.uncertainty_weight`` (lambda) enables the two-layer objective
    ``J2 = J1 + lambda * U(theta)``, where U is:
      * ``uncertainty_fn(theta)`` if supplied (e.g. multi-model disagreement);
      * otherwise the model prediction interval half-widths (explicitly a
        conservative INTERVAL_BOUND penalty, NOT a Gaussian sigma).
    ``J2`` is used to rank accepted candidates; J1 still decides whether a
    candidate meets ``accept_error``.

    ``model`` may be SurrogateModel, RegisteredModel or any adapter exposing
    feature_names / response_names / feature_ranges / predict. Outputs are
    always candidate sets, never calibration results.
    """
    if solver not in ("lm", "auto"):
        raise ValueError("当前模型无关反演支持 solver='lm'/'auto'（数值梯度回退）")
    if not spec.channels:
        raise ValueError("反演通道为空")
    adapter = as_forward_adapter(model)
    for c in spec.channels:
        if c not in adapter.response_names:
            raise KeyError("目标指标不在模型响应中: %s" % c)

    names = list(adapter.feature_names)
    n = len(names)
    channels = list(spec.channels or [])
    m = len(channels)
    weights = [float(spec.response_weights.get(c, 1.0)) for c in channels]
    scales = [float((tol_scale or {}).get(c, 1.0)) or 1.0 for c in channels]
    model_family = adapter.model_family
    lam_unc = max(0.0, float(getattr(spec, "uncertainty_weight", 0.0)))
    unc_label = str(getattr(spec, "uncertainty_label", "UNCONFIGURED"))
    if lam_unc > 0 and unc_label == "UNCONFIGURED":
        unc_label = ("CALLABLE_UNCERTAINTY" if uncertainty_fn is not None
                     else "INTERVAL_BOUND_CONSERVATIVE")
    method = ("projected multi-start Gauss-Newton/Levenberg-Marquardt on "
              "model-agnostic gradients (%s; analytic for quadratic, central "
              "finite-difference fallback otherwise), normalised parameter "
              "coordinates, J2=J1+lambda*U candidate scoring (lambda=%.4g)" % (
                  model_family, lam_unc))

    domain_check = check_target_domain(spec.targets, response_domain, channels)
    if not domain_check["in_domain"]:
        return InversionResult(
            spec=spec, model_id=adapter.model_id, solutions=[], accepted=[],
            method=method, seed=seed,
            rejection_reasons={"out_of_domain_channels": len(domain_check["out_of_domain_channels"])},
            status="OUT_OF_DOMAIN", domain_check=domain_check,
            model_family=model_family, resolved_bounds={},
            parameter_scaling="normalized [0,1] per parameter bounds",
            uncertainty_weight=lam_unc, uncertainty_label=unc_label,
        )

    bounds = spec.parameter_bounds or {name: list(adapter.feature_ranges[name])
                                       for name in names}
    for name in names:
        if name not in bounds:
            raise KeyError("参数边界缺少特征: %s" % name)
    lo = [float(bounds[name][0]) for name in names]
    hi = [float(bounds[name][1]) for name in names]
    if any(h <= l for l, h in zip(lo, hi)):
        raise ValueError("参数上界必须大于下界")
    spans = [hi[i] - lo[i] for i in range(n)]
    resolved_bounds = {names[i]: [lo[i], hi[i]] for i in range(n)}

    def feats_from_z(z: Sequence[float]) -> Dict[str, float]:
        return {names[i]: lo[i] + min(1.0, max(0.0, float(z[i]))) * spans[i]
                for i in range(n)}

    def residual(z: List[float]) -> Tuple[List[float], float]:
        feats = feats_from_z(z)
        pred = adapter.predict(feats)
        errs = [(pred[c] - spec.targets[c]) / scales[k] for k, c in enumerate(channels)]
        objective = sum(w * e * e for w, e in zip(weights, errs))
        return errs, objective

    def uncertainty_value(feats: Dict[str, float]) -> Tuple[Dict[str, float], float]:
        if uncertainty_fn is not None:
            raw = uncertainty_fn(feats)
        else:
            raw = adapter.uncertainty(feats)
        u = {str(k): abs(float(v)) for k, v in dict(raw or {}).items()}
        total = 0.0
        for k, c in enumerate(channels):
            total += weights[k] * (u.get(c, 0.0) / scales[k]) ** 2
        return u, math.sqrt(total / max(m, 1))

    def solve(start_z: List[float], start_id: int) -> Solution:
        z = list(start_z)
        lam = lam0
        converged = False
        it = 0
        for it in range(max_iter):
            errs, obj = residual(z)
            feats = feats_from_z(z)
            grad = adapter.gradient(feats)
            # Gauss-Newton matrix in normalised z coordinates:
            # d pred / d z_j = d pred / d x_j * span_j
            A = [[0.0] * n for _ in range(n)]
            b = [0.0] * n
            for k, c in enumerate(channels):
                w = weights[k]
                g = [grad[c][j] * spans[j] / scales[k] for j in range(n)]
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
            zt = [min(1.0, max(0.0, z[i] + step[i])) for i in range(n)]
            _, obj_new = residual(zt)
            if obj_new < obj - 1e-14:
                z = zt
                lam = max(lam * 0.4, 1e-10)
                if max(abs(s) for s in step) < 1e-8:
                    converged = True
                    break
            else:
                lam = min(lam * 8.0, 1e8)
                if lam >= 1e8:
                    break
        errs, obj = residual(z)
        feats = feats_from_z(z)
        pred = adapter.predict(feats)
        return Solution(
            parameters=feats,
            predicted={c: pred[c] for c in adapter.response_names},
            weighted_error=round(math.sqrt(obj / max(m, 1)), 8),
            channel_errors={c: round(errs[k] * scales[k], 8)
                            for k, c in enumerate(channels)},
            domain_status=adapter.domain_status(feats),
            start_id=start_id, converged=converged, iterations=it,
        )

    rng = random.Random(seed)
    starts: List[List[float]] = []
    for sid in range(n_starts):
        if sid == 0:
            start = [0.5 for _ in range(n)]
        else:
            start = [rng.random() for _ in range(n)]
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
            s.local_diagnostics = _local_jacobian_summary(
                adapter, s.parameters, rank_threshold=rank_threshold)
            if lam_unc > 0.0:
                u, U = uncertainty_value(s.parameters)
                s.uncertainty = u
                s.uncertainty_value = U
                s.objective_j2 = s.weighted_error + lam_unc * U
            else:
                s.uncertainty = {}
                s.uncertainty_value = None
                s.objective_j2 = s.weighted_error
            accepted.append(s)

    def _sort_key(sol: Solution) -> float:
        if lam_unc > 0.0 and sol.objective_j2 is not None:
            return sol.objective_j2
        return sol.weighted_error

    return InversionResult(
        spec=spec, model_id=adapter.model_id, solutions=solutions,
        accepted=sorted(accepted, key=_sort_key),
        method=method, seed=seed, rejection_reasons=reasons,
        status=("CANDIDATE_SET" if accepted else "NO_ACCEPTED_SOLUTION"),
        domain_check=domain_check, model_family=model_family,
        resolved_bounds=resolved_bounds,
        parameter_scaling="normalized [0,1] per parameter bounds",
        uncertainty_weight=lam_unc, uncertainty_label=unc_label,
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
    bounds = result.spec.parameter_bounds or getattr(result, "resolved_bounds", {}) or {}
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
        "counting_lower_bound_only": True,
        "regularity_conditions": [
            "映射在当前点附近光滑（可微）",
            "观测通道提供相互独立的有效约束",
            "常数秩/局部满秩等正则性条件成立",
        ],
        "structurally_injective": dof <= 0,
        "conclusion": (
            "参数数(%d) > 观测通道数(%d)，解集至少存在 %d 维自由度；即使代理"
            "完全拟合，宏观响应也不能唯一确定细观参数。必须增加区分力强的观测"
            "（BTS/峰后/多围压/破坏机制）而非缩小搜索范围制造唯一解。"
            % (n_parameters, n_channels, dof)
            if dof > 0 else
            "观测数不少于参数数， injective 仍需在数据覆盖与噪声下验证，不由计数保证。"),
        "note": ("n-m 只是计数下界，需要在正则性条件下使用；局部实际自由度"
                 "应同时报告 d_local = n - rank_eff(J)"),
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


def cluster_solutions(result: InversionResult,
                      parameter_tol: float = 0.05) -> Dict[str, Any]:
    """Cluster accepted solutions by normalised parameter proximity.

    Solutions whose maximum normalised parameter gap is <= ``parameter_tol``
    are placed in one cluster (union-find). Each cluster reports its best
    member and per-parameter range; equivalent macro responses across distinct
    clusters remain visible through ``equivalent_solutions``.
    """
    sols = result.accepted
    if not sols:
        return {"n_solutions": 0, "n_clusters": 0, "clusters": [],
                "note": "无可接受解，无法聚类"}
    names = list(sols[0].parameters)
    bounds = result.spec.parameter_bounds or getattr(result, "resolved_bounds", {}) or {}
    spans: List[float] = []
    for name in names:
        if name in bounds:
            span = float(bounds[name][1]) - float(bounds[name][0])
        else:
            vals = [s.parameters[name] for s in sols]
            span = (max(vals) - min(vals)) or 1.0
        spans.append(span or 1.0)
    n = len(sols)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        for j in range(i + 1, n):
            gap = max(abs(sols[i].parameters[name] - sols[j].parameters[name]) / spans[k]
                      for k, name in enumerate(names))
            if gap <= parameter_tol:
                union(i, j)
    groups: Dict[int, List[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    clusters: List[Dict[str, Any]] = []
    for members in sorted(groups.values(), key=lambda m: min(sols[i].weighted_error for i in m)):
        best_i = min(members, key=lambda i: sols[i].weighted_error)
        clusters.append({
            "size": len(members),
            "member_start_ids": [sols[i].start_id for i in members],
            "representative": sols[best_i].to_dict(),
            "best_weighted_error": sols[best_i].weighted_error,
            "parameter_min": {name: round(min(sols[i].parameters[name] for i in members), 6)
                              for name in names},
            "parameter_max": {name: round(max(sols[i].parameters[name] for i in members), 6)
                              for name in names},
            "parameter_mean": {name: round(sum(sols[i].parameters[name] for i in members) / len(members), 6)
                               for name in names},
        })
    return {
        "n_solutions": n,
        "n_clusters": len(clusters),
        "parameter_tol": parameter_tol,
        "clusters": clusters,
        "note": "聚类仅表示解集内参数接近的候选组；不同簇也可能给出相同的宏观响应（等效解）",
    }


def identifiability_from_solutions(result: InversionResult,
                                   pr0_verdicts: Optional[Dict[str, Dict[str, Any]]] = None,
                                   response_tol: float = 1e-3,
                                   parameter_tol: float = 0.05) -> Dict[str, Any]:
    """Combined practical identifiability report from an inversion result."""
    spread = solution_spread(result)
    equiv = equivalent_solutions(result, response_tol=response_tol,
                                 parameter_tol=parameter_tol)
    clusters = cluster_solutions(result, parameter_tol=parameter_tol)
    n_params = len(result.spec.parameter_bounds) if result.spec.parameter_bounds else None
    if n_params is None:
        names = list(result.solutions[0].parameters) if result.solutions else []
        n_params = len(names)
    dof = structural_underdetermination(n_params, len(result.spec.channels or []))
    out: Dict[str, Any] = {
        "status": result.status,
        "solution_spread": spread,
        "equivalent_solutions": equiv,
        "clusters": clusters,
        "structural_underdetermination": dof,
        "pr0_consistency": None,
        "note": "解集可辨识性只是当前代理模型+目标容差下的实用结论；不是 DEM 结构可辨识性证明",
    }
    if pr0_verdicts is not None:
        out["pr0_consistency"] = consistency_with_pr0(spread, pr0_verdicts)
    return out


def _model_key(model: Any, index: int) -> str:
    mid = getattr(model, "model_id", None)
    return str(mid) if mid else "model_%d" % index


def invert_multi_model(models: Any, spec: InversionSpec,
                       n_starts: int = 12, seed: int = 42,
                       max_iter: int = 120, accept_error: float = 0.05,
                       tol_scale: Optional[Dict[str, float]] = None,
                       tol_scales: Optional[Mapping[str, Mapping[str, float]]] = None,
                       response_domain: Optional[Dict[str, Sequence[float]]] = None,
                       parameter_tol: float = 0.05,
                       response_tol: float = 1e-3) -> Dict[str, Any]:
    """Run the same target inversion across multiple registered/forward models.

    Returns per-model candidate sets plus a parameter-range comparison and an
    explicit ``MODEL_DISAGREEMENT`` diagnostic. Differences between models are
    evidence of model-form uncertainty, not something to average away.
    """
    if isinstance(models, dict):
        items = list(models.items())
    else:
        items = [(_model_key(m, i), m) for i, m in enumerate(models)]
    if not items:
        raise ValueError("invert_multi_model 至少需要一个模型")
    results: Dict[str, Any] = {}
    accepted_sets: Dict[str, List[Solution]] = {}
    for index, (key, model) in enumerate(items):
        key = str(key)
        if key in results:
            key = "%s#%d" % (key, index)
        scale_for_model = (tol_scales.get(key) if tol_scales is not None
                           else tol_scale)
        try:
            res = invert(model, spec, n_starts=n_starts, seed=seed,
                         max_iter=max_iter, accept_error=accept_error,
                         tol_scale=scale_for_model, response_domain=response_domain)
            results[key] = {
                "inversion": res.to_dict(),
                "identifiability": identifiability_from_solutions(
                    res, response_tol=response_tol, parameter_tol=parameter_tol),
                "summary": {
                    "status": res.status,
                    "n_accepted": len(res.accepted),
                    "n_solutions": len(res.solutions),
                    "best_weighted_error": (res.accepted[0].weighted_error
                                            if res.accepted else None),
                    "model_family": res.model_family,
                },
            }
            accepted_sets[key] = list(res.accepted)
        except Exception as exc:  # keep model-form failure visible
            results[key] = {"error": "%s: %s" % (type(exc).__name__, exc),
                            "summary": {"status": "ERROR", "n_accepted": 0}}
            accepted_sets[key] = []

    # Compare solution-set parameter ranges across models on common features.
    all_names = [name for name in spec.parameter_bounds or {}]
    if not all_names:
        for sols in accepted_sets.values():
            if sols:
                all_names = list(sols[0].parameters)
                break
    per_parameter: Dict[str, Any] = {}
    centers_gap: List[float] = []
    range_overlaps: List[float] = []
    active_keys = [k for k, v in accepted_sets.items() if v]
    for name in all_names:
        ranges: Dict[str, List[float]] = {}
        centers: Dict[str, float] = {}
        for key in active_keys:
            vals = [s.parameters[name] for s in accepted_sets[key]]
            ranges[key] = [min(vals), max(vals)]
            centers[key] = (min(vals) + max(vals)) / 2.0
        if not ranges:
            continue
        lows = [r[0] for r in ranges.values()]
        highs = [r[1] for r in ranges.values()]
        domain = None
        if spec.parameter_bounds and name in spec.parameter_bounds:
            domain = float(spec.parameter_bounds[name][1]) - float(spec.parameter_bounds[name][0])
        span = domain or ((max(highs) - min(lows)) or 1.0)
        # pairwise centre gap and range overlap
        max_gap = 0.0
        pairs = list(ranges)
        for i in range(len(pairs)):
            for j in range(i + 1, len(pairs)):
                a, b = pairs[i], pairs[j]
                max_gap = max(max_gap, abs(centers[a] - centers[b]) / span)
                lo = max(ranges[a][0], ranges[b][0])
                hi = min(ranges[a][1], ranges[b][1])
                union_len = max(highs) - min(lows) or 1.0
                overlap = max(0.0, hi - lo) / union_len
                range_overlaps.append(overlap)
        centers_gap.append(max_gap)
        per_parameter[name] = {
            "per_model_range": {k: [round(v[0], 6), round(v[1], 6)]
                                for k, v in ranges.items()},
            "max_center_gap_normalised": round(max_gap, 6),
            "intersection": ([round(max(lows), 6), round(min(highs), 6)]
                             if max(lows) <= min(highs) else None),
            "union": [round(min(lows), 6), round(max(highs), 6)],
        }
    max_gap = max(centers_gap) if centers_gap else None
    disagreement = (max_gap is not None and max_gap > 0.20) or not active_keys or any(
        v.get("summary", {}).get("status") not in ("CANDIDATE_SET", "NO_ACCEPTED_SOLUTION")
        for v in results.values())
    return {
        "method": "model-agnostic multi-model constrained inversion",
        "method_version": "inverse-2.0.0",
        "targets": dict(spec.targets),
        "channels": list(spec.channels or []),
        "models": results,
        "model_disagreement": {
            "models_with_accepted_solutions": active_keys,
            "max_center_gap_normalised": round(max_gap, 6) if max_gap is not None else None,
            "mean_range_overlap": round(sum(range_overlaps) / len(range_overlaps), 6)
                                  if range_overlaps else None,
            "per_parameter": per_parameter,
            "disagreement_detected": bool(disagreement),
            "flag": "MODEL_DISAGREEMENT" if disagreement else "CONSISTENT_RANGES",
            "threshold_note": "max normalised centre gap > 0.20 或存在无解/错误模型时标记 MODEL_DISAGREEMENT；阈值仅作诊断，不替代多工况证据",
        },
        "honesty": {
            "output_is_parameter_candidate_set": True,
            "is_calibration_result": False,
            "is_independent_validation": False,
            "model_disagreement_is_diagnostic": True,
        },
    }


def cluster_stability(results_by_seed: Mapping[str, "InversionResult"],
                      parameter_tol: float = 0.05) -> Dict[str, Any]:
    """Assess multi-start cluster stability across inversion seeds.

    Each result's accepted solutions are clustered in normalised parameter
    space; cluster counts, largest-cluster fraction and the maximum nearest
    cluster-centre shift relative to the first seed are reported.
    """
    keys = list(results_by_seed)
    if not keys:
        return {"status": "NO_DATA", "n_seeds": 0}
    summaries: Dict[str, Any] = {}
    centers_by_key: Dict[str, List[List[float]]] = {}
    for key in keys:
        result = results_by_seed[key]
        clusters = cluster_solutions(result, parameter_tol=parameter_tol)
        names = list(result.accepted[0].parameters) if result.accepted else []
        bounds = (result.spec.parameter_bounds
                  or getattr(result, "resolved_bounds", {}) or {})
        centers: List[List[float]] = []
        for cluster in clusters.get("clusters", []):
            center = []
            for f in names:
                mean_v = float(cluster["parameter_mean"][f])
                if f in bounds:
                    lo, hi = float(bounds[f][0]), float(bounds[f][1])
                    span = (hi - lo) or 1.0
                    center.append((mean_v - lo) / span)
                else:
                    center.append(mean_v)
            centers.append(center)
        centers_by_key[key] = centers
        sizes = [c["size"] for c in clusters.get("clusters", [])]
        summaries[key] = {
            "n_accepted": len(result.accepted),
            "n_clusters": len(centers),
            "largest_cluster_fraction": (round(max(sizes) / sum(sizes), 6)
                                         if sizes else None),
        }
    ref = centers_by_key[keys[0]]
    shifts: List[float] = []
    for key in keys[1:]:
        for c in centers_by_key[key]:
            if not ref or not c:
                continue
            nearest = min(max(abs(a - b) for a, b in zip(c, r)) for r in ref)
            shifts.append(nearest)
    max_shift = max(shifts) if shifts else 0.0
    return {
        "method": "multi-start solution clustering in normalised parameter space",
        "parameter_tol": float(parameter_tol),
        "n_seeds": len(keys),
        "per_seed": summaries,
        "max_center_shift_normalised": round(max_shift, 6),
        "status": "STABLE" if max_shift <= 0.10 else "UNSTABLE",
        "note": ("跨 seed 聚类中心漂移 <=0.10（归一化参数空间）判 STABLE；"
                 "该稳定性只针对当前代理+目标，不等于结构可辨识"),
    }


def local_identifiability_report(model: Any,
                                 samples: Sequence[Any],
                                 weak_ratio: float = 0.1) -> Dict[str, Any]:
    """PR0-equivalent local Jacobian/SVD identifiability for any model family.

    The quadratic baseline uses PR0's analytic Jacobian; numerical families use
    the adapter's central-difference gradient. Thresholds mirror
    ``pr0_audit.identify`` so solution-set verdicts can be cross-checked for
    every model family.
    """
    from .pr0_audit import _jacobi_eigen
    import math
    adapter = as_forward_adapter(model)
    names = list(adapter.feature_names)
    responses = list(adapter.response_names)
    n = len(names)
    if not samples:
        raise ValueError("samples 不能为空")
    acc = [[0.0] * n for _ in responses]
    for sample in samples:
        feats = (sample.features if hasattr(sample, "features")
                 else {k: float(v) for k, v in sample.items()})
        grad = adapter.gradient({name: float(feats[name]) for name in names})
        for ri, r in enumerate(responses):
            for ci in range(n):
                acc[ri][ci] += abs(grad[r][ci]) / len(samples)
    gram = [[sum(acc[ri][i] * acc[ri][j] for ri in range(len(responses)))
             for j in range(n)] for i in range(n)]
    eig, vecs = _jacobi_eigen(gram)
    sing = [math.sqrt(max(v, 0.0)) for v in eig]
    ratio = sing[0] if sing and sing[0] > _EPS else 1.0
    normalised = [sv / ratio for sv in sing]
    condition = ratio / (sing[-1] if sing and sing[-1] > _EPS else _EPS)
    col_norm = [math.sqrt(sum(acc[ri][c] ** 2 for ri in range(len(responses))))
                for c in range(n)]
    max_norm = max(col_norm) or 1.0
    verdicts: Dict[str, Any] = {}
    effective_rank = sum(1 for v in normalised if v >= weak_ratio)
    for c, f in enumerate(names):
        rel = col_norm[c] / max_norm
        weak_share = sum(vecs[k][c] ** 2 for k in range(len(vecs))
                         if normalised[k] < weak_ratio)
        if rel < 0.02:
            verdict = "UNIDENTIFIABLE"
        elif rel < 0.20 or weak_share > 0.8:
            verdict = "WEAKLY_IDENTIFIABLE"
        else:
            verdict = "IDENTIFIABLE"
        verdicts[f] = {
            "relative_sensitivity": round(rel, 6),
            "weak_direction_share": round(weak_share, 6),
            "verdict": verdict,
        }
    return {
        "method": "model-agnostic local Jacobian/SVD (PR0-equivalent thresholds)",
        "model_id": adapter.model_id,
        "model_family": adapter.model_family,
        "feature_names": names,
        "response_names": responses,
        "singular_values": [round(v, 6) for v in normalised],
        "condition_number": round(condition, 4),
        "rank_threshold": float(weak_ratio),
        "effective_rank": int(effective_rank),
        "local_effective_dof": int(n - effective_rank),
        "structural_count_lower_bound": int(max(0, n - len(responses))),
        "weak_direction_count": sum(1 for v in normalised if v < weak_ratio),
        "per_parameter": verdicts,
        "regularity_note": "局部有效秩需在映射光滑、局部秩稳定的条件下解释",
        "caveat": "local model-based sensitivity, not DEM structural identifiability",
    }


__all__ = [
    "ForwardModelAdapter", "as_forward_adapter", "check_target_domain",
    "local_identifiability_report",
    "InversionSpec", "Solution", "InversionResult", "invert",
    "analytic_gradient", "numerical_gradient", "solution_spread",
    "equivalent_solutions", "consistency_with_pr0", "channel_ablation",
    "structural_underdetermination", "cluster_solutions",
    "identifiability_from_solutions", "invert_multi_model",
    "cluster_stability", "_local_jacobian_summary",
]
