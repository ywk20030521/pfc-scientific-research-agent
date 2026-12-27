"""Surrogate model engine (stdlib-only) for accelerating parameter calibration.

Fits a quadratic response surface mapping micro parameters (features) to macro
responses (targets), with:
  - least-squares fit via normal equations (Gaussian elimination + partial pivot)
  - k-fold cross validation (RMSE, R^2)
  - residual-based prediction intervals
  - in-domain / near-boundary / high-extrapolation detection
  - Expected-Improvement (EI) candidate recommendation

HARD CONSTRAINTS (05 spec rule 9 / P5):
  - A surrogate prediction is NEVER a calibration result and NEVER an
    independent validation. It must be labelled predicted and still be checked
    by a real PFC run.
  - Out-of-domain predictions are HIGH_EXTRAPOLATION and must not drive a real
    run without explicit user approval.
  - Model version, training-data version/hash, feature ranges and CV error are
    recorded so a stale or degraded model can be detected.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

_SURROGATE_VERSION = "1.1.0"

# Uncertainty floor: a fitted surface can have (near) zero residuals, e.g. when
# training on noise-free synthetic data. Reporting a zero-width interval would
# be overconfident, so sigma is floored at this fraction of the response scale
# and labelled FLOOR (never presented as a real measurement uncertainty).
_SIGMA_FLOOR_FRACTION = 1e-6


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uid(prefix: str) -> str:
    import uuid
    return "%s-%s" % (prefix, uuid.uuid4().hex[:10])


# ---------------------------------------------------------------------------
# Data objects
# ---------------------------------------------------------------------------

@dataclass
class TrainingSample:
    """One (micro parameters -> macro responses) observation."""

    sample_id: str
    features: Dict[str, float]
    responses: Dict[str, float]
    data_boundary: str = "SYNTHETIC"       # SYNTHETIC | REAL_PFC | COMPUTED
    source_ref: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sample_id": self.sample_id, "features": dict(self.features),
            "responses": dict(self.responses), "data_boundary": self.data_boundary,
            "source_ref": self.source_ref,
        }


@dataclass
class SurrogatePrediction:
    """A prediction with uncertainty and an explicit domain/risk label."""

    responses: Dict[str, float]
    uncertainty: Dict[str, float]            # +/- leverage-scaled residual interval
    domain_status: str                       # IN_DOMAIN | NEAR_BOUNDARY | HIGH_EXTRAPOLATION
    note: str
    model_id: str
    verification_status: str = "NOT_RUN"     # never PASS without a real PFC run
    uncertainty_basis: Dict[str, str] = field(default_factory=dict)  # RESIDUAL | FLOOR

    def to_dict(self) -> Dict[str, Any]:
        return {
            "responses": dict(self.responses),
            "uncertainty": dict(self.uncertainty),
            "uncertainty_basis": dict(self.uncertainty_basis),
            "domain_status": self.domain_status, "note": self.note,
            "model_id": self.model_id,
            "verification_status": self.verification_status,
            "data_status": "predicted",
            "is_calibration_result": False,
            "is_independent_validation": False,
        }


@dataclass
class SurrogateModel:
    """A fitted quadratic response surface plus its provenance metadata."""

    model_id: str
    feature_names: List[str]
    response_names: List[str]
    coefficients: Dict[str, List[float]]
    feature_ranges: Dict[str, List[float]]
    residual_std: Dict[str, float]
    cv_results: Dict[str, Dict[str, float]]
    training_data_hash: str
    n_samples: int
    n_terms: int
    model_version: str = _SURROGATE_VERSION
    data_boundary: str = "SYNTHETIC"
    created_at: str = field(default_factory=_now)
    status: str = "TESTED_SYNTHETIC"        # never REAL_ENV_VERIFIED from synthetic data
    # uncertainty / leverage bookkeeping (v1.1.0+); optional for old models
    feature_center: Dict[str, float] = field(default_factory=dict)
    feature_scale: Dict[str, float] = field(default_factory=dict)
    xtx_inv: Optional[List[List[float]]] = None   # inverse of scaled B'B
    response_scale: Dict[str, float] = field(default_factory=dict)
    uncertainty_basis: Dict[str, str] = field(default_factory=dict)

    # ---- persistence ------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_id": self.model_id, "model_version": self.model_version,
            "feature_names": list(self.feature_names),
            "response_names": list(self.response_names),
            "coefficients": {k: list(v) for k, v in self.coefficients.items()},
            "feature_ranges": {k: list(v) for k, v in self.feature_ranges.items()},
            "residual_std": dict(self.residual_std),
            "cv_results": {k: dict(v) for k, v in self.cv_results.items()},
            "training_data_hash": self.training_data_hash,
            "n_samples": self.n_samples, "n_terms": self.n_terms,
            "data_boundary": self.data_boundary,
            "created_at": self.created_at, "status": self.status,
            "feature_center": dict(self.feature_center),
            "feature_scale": dict(self.feature_scale),
            "xtx_inv": ([list(r) for r in self.xtx_inv]
                        if self.xtx_inv is not None else None),
            "response_scale": dict(self.response_scale),
            "uncertainty_basis": dict(self.uncertainty_basis),
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "SurrogateModel":
        return cls(
            model_id=d["model_id"],
            feature_names=list(d["feature_names"]),
            response_names=list(d["response_names"]),
            coefficients={k: list(v) for k, v in d["coefficients"].items()},
            feature_ranges={k: list(v) for k, v in d["feature_ranges"].items()},
            residual_std=dict(d["residual_std"]),
            cv_results={k: dict(v) for k, v in d["cv_results"].items()},
            training_data_hash=d["training_data_hash"],
            n_samples=int(d["n_samples"]), n_terms=int(d["n_terms"]),
            model_version=d.get("model_version", _SURROGATE_VERSION),
            data_boundary=d.get("data_boundary", "SYNTHETIC"),
            created_at=d.get("created_at", _now()),
            status=d.get("status", "TESTED_SYNTHETIC"),
            feature_center=dict(d.get("feature_center") or {}),
            feature_scale=dict(d.get("feature_scale") or {}),
            xtx_inv=([list(r) for r in d["xtx_inv"]]
                     if d.get("xtx_inv") is not None else None),
            response_scale=dict(d.get("response_scale") or {}),
            uncertainty_basis=dict(d.get("uncertainty_basis") or {}),
        )

    def save_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2)

    @classmethod
    def load_json(cls, path: str) -> "SurrogateModel":
        with open(path, "r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    # ---- prediction -------------------------------------------------------
    def _scaled_basis(self, features: Dict[str, float]) -> List[float]:
        """Basis of z-scored features, used only for the leverage factor."""
        z = []
        for name in self.feature_names:
            v = float(features[name])
            c = self.feature_center.get(name, 0.0)
            s = self.feature_scale.get(name, 1.0) or 1.0
            z.append((v - c) / s)
        return _quadratic_basis(z)

    def leverage_factor(self, features: Dict[str, float]) -> float:
        """sqrt(1 + b' (B'B)^-1 b): widens the interval away from the design.

        Returns 1.0 for legacy models without a stored inverse, so old models
        degrade to a homoscedastic interval instead of crashing.
        """
        if not self.xtx_inv:
            return 1.0
        b = self._scaled_basis(features)
        # quadratic form b' A^-1 b with A = B'B + ridge*I
        tmp = [sum(row[j] * b[j] for j in range(len(b))) for row in self.xtx_inv]
        lev = sum(b[i] * tmp[i] for i in range(len(b)))
        return math.sqrt(max(1.0 + lev, 1.0))

    def domain_status(self, features: Dict[str, float]) -> str:
        extrap, near = False, False
        for name, (lo, hi) in self.feature_ranges.items():
            if name not in features:
                raise KeyError("预测缺少特征: %s" % name)
            v = float(features[name])
            span = hi - lo if hi != lo else 1.0
            if v < lo or v > hi:
                extrap = True
            elif (v - lo) / span < 0.05 or (hi - v) / span < 0.05:
                near = True
        if extrap:
            return "HIGH_EXTRAPOLATION"
        if near:
            return "NEAR_BOUNDARY"
        return "IN_DOMAIN"

    def predict(self, features: Dict[str, float]) -> SurrogatePrediction:
        basis = _quadratic_basis([float(features[n]) for n in self.feature_names])
        factor = self.leverage_factor(features)
        responses: Dict[str, float] = {}
        uncertainty: Dict[str, float] = {}
        for name, coeffs in self.coefficients.items():
            responses[name] = _dot(basis, coeffs)
            uncertainty[name] = round(self.residual_std.get(name, 0.0) * factor, 10)
        status = self.domain_status(features)
        if status == "HIGH_EXTRAPOLATION":
            note = ("超训练域外推（高风险）：不得据此决定真实 PFC 运行；"
                    "须先扩充训练数据或经用户明确批准")
        elif status == "NEAR_BOUNDARY":
            note = "接近训练域边界，预测不确定性增大，建议真实 PFC 验证"
        else:
            note = ("代理预测（predicted），不等于标定结果或独立验证；"
                    "候选仍需真实 PFC 运行确认")
        return SurrogatePrediction(
            responses=responses, uncertainty=uncertainty,
            domain_status=status, note=note, model_id=self.model_id,
            uncertainty_basis=dict(self.uncertainty_basis),
        )


# ---------------------------------------------------------------------------
# Linear algebra / basis helpers (stdlib only)
# ---------------------------------------------------------------------------

def _quadratic_basis(x: Sequence[float]) -> List[float]:
    """[1, x_i, x_i^2, x_i*x_j] - full quadratic response surface basis."""
    n = len(x)
    basis = [1.0]
    basis.extend(float(v) for v in x)
    basis.extend(float(v) * float(v) for v in x)
    for i in range(n):
        for j in range(i + 1, n):
            basis.append(float(x[i]) * float(x[j]))
    return basis


def _n_terms(n_features: int) -> int:
    return 1 + 2 * n_features + n_features * (n_features - 1) // 2


def _pair_index(i: int, j: int, n: int) -> int:
    """Index of the x_i*x_j coefficient (i<j) in the quadratic basis."""
    idx = 1 + 2 * n
    for a in range(n):
        for b in range(a + 1, n):
            if a == i and b == j:
                return idx
            idx += 1
    raise ValueError("bad pair index")


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _solve_linear(a: List[List[float]], b: List[float]) -> List[float]:
    """Solve A x = b by Gaussian elimination with partial pivoting."""
    n = len(b)
    m = [list(row) + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            raise ValueError("正规方程奇异，无法拟合（样本不足或特征共线）")
        m[col], m[pivot] = m[pivot], m[col]
        d = m[col][col]
        m[col] = [v / d for v in m[col]]
        for r in range(n):
            if r == col:
                continue
            f = m[r][col]
            if f:
                m[r] = [vr - f * vc for vr, vc in zip(m[r], m[col])]
    return [m[i][n] for i in range(n)]


def _fit_coefficients(x_rows: List[List[float]], y: List[float],
                      n_terms: int, ridge: float) -> List[float]:
    """Least squares via normal equations (X'X + ridge*I) beta = X'y."""
    p = n_terms
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for row, target in zip(x_rows, y):
        for i in range(p):
            xty[i] += row[i] * target
            for j in range(p):
                xtx[i][j] += row[i] * row[j]
    for i in range(p):
        xtx[i][i] += ridge
    return _solve_linear(xtx, xty)


def _rmse_r2(actual: List[float], predicted: List[float]) -> Dict[str, float]:
    n = len(actual)
    ss_res = sum((a - p) ** 2 for a, p in zip(actual, predicted))
    mean = sum(actual) / n if n else 0.0
    ss_tot = sum((a - mean) ** 2 for a in actual)
    r2 = 1.0 - ss_res / ss_tot if ss_tot else 0.0
    return {
        "rmse": round(math.sqrt(ss_res / n), 6) if n else 0.0,
        "r2": round(r2, 6),
        "n": n,
    }


# ---------------------------------------------------------------------------
# Fit / cross-validate / recommend
# ---------------------------------------------------------------------------

def _design_matrix(samples: List[TrainingSample],
                   feature_names: List[str]) -> List[List[float]]:
    return [_quadratic_basis([s.features[n] for n in feature_names])
            for s in samples]


def _data_hash(samples: List[TrainingSample]) -> str:
    payload = [s.to_dict() for s in samples]
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _invert(a: List[List[float]]) -> List[List[float]]:
    """Gauss-Jordan inverse with partial pivoting (ridge-regularised B'B)."""
    n = len(a)
    m = [list(row) + [1.0 if i == j else 0.0 for j in range(n)]
         for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-14:
            raise ValueError("特征矩阵奇异或严重共线，无法计算杠杆系数")
        m[col], m[pivot] = m[pivot], m[col]
        d = m[col][col]
        m[col] = [v / d for v in m[col]]
        for r in range(n):
            if r == col:
                continue
            f = m[r][col]
            if f:
                m[r] = [vr - f * vc for vr, vc in zip(m[r], m[col])]
    return [row[n:] for row in m]


def cross_validate(samples: List[TrainingSample], feature_names: List[str],
                   response_names: List[str], k: int = 5,
                   ridge: float = 1e-8) -> Dict[str, Dict[str, float]]:
    """k-fold CV; folds are deterministic by sample order (no random seed)."""
    n = len(samples)
    if n < 4:
        raise ValueError("交叉验证至少需要 4 个样本")
    k = max(2, min(k, n))
    x_rows = _design_matrix(samples, feature_names)
    results: Dict[str, Dict[str, float]] = {}
    for name in response_names:
        y = [s.responses[name] for s in samples]
        actual: List[float] = []
        predicted: List[float] = []
        for fold in range(k):
            train_idx = [i for i in range(n) if i % k != fold]
            test_idx = [i for i in range(n) if i % k == fold]
            beta = _fit_coefficients([x_rows[i] for i in train_idx],
                                     [y[i] for i in train_idx],
                                     _n_terms(len(feature_names)), ridge)
            for i in test_idx:
                actual.append(y[i])
                predicted.append(_dot(x_rows[i], beta))
        results[name] = _rmse_r2(actual, predicted)
    return results


def fit_surrogate(samples: List[TrainingSample], feature_names: List[str],
                  response_names: List[str], k_folds: int = 5,
                  ridge: float = 1e-8,
                  data_boundary: Optional[str] = None) -> SurrogateModel:
    """Fit a quadratic response surface and return the model with provenance."""
    if not samples:
        raise ValueError("训练样本为空")
    n_features = len(feature_names)
    n_terms = _n_terms(n_features)
    if len(samples) < n_terms + 2:
        raise ValueError("样本数不足以拟合二次响应面：需至少 %d，当前 %d"
                         % (n_terms + 2, len(samples)))
    for s in samples:
        for name in feature_names:
            if name not in s.features:
                raise KeyError("训练样本 %s 缺少特征 %s" % (s.sample_id, name))
        for name in response_names:
            if name not in s.responses:
                raise KeyError("训练样本 %s 缺少响应 %s" % (s.sample_id, name))

    x_rows = _design_matrix(samples, feature_names)
    coefficients: Dict[str, List[float]] = {}
    residual_std: Dict[str, float] = {}
    uncertainty_basis: Dict[str, str] = {}
    response_scale: Dict[str, float] = {}
    for name in response_names:
        y = [s.responses[name] for s in samples]
        beta = _fit_coefficients(x_rows, y, n_terms, ridge)
        coefficients[name] = beta
        fitted = [_dot(row, beta) for row in x_rows]
        dof = max(1, len(samples) - n_terms)
        raw_sigma = math.sqrt(sum((a - p) ** 2 for a, p in zip(y, fitted)) / dof)
        scale = sum(abs(v) for v in y) / len(y) or 1.0
        response_scale[name] = round(scale, 10)
        floor = _SIGMA_FLOOR_FRACTION * scale
        if raw_sigma >= floor:
            residual_std[name] = round(raw_sigma, 10)
            uncertainty_basis[name] = "RESIDUAL"
        else:
            residual_std[name] = round(floor, 10)
            uncertainty_basis[name] = "FLOOR"

    feature_ranges = {
        name: [min(s.features[name] for s in samples),
               max(s.features[name] for s in samples)]
        for name in feature_names
    }
    # leverage bookkeeping uses z-scored features for numerical stability;
    # basis(z) spans the same function space, so leverage is unchanged.
    feature_center = {n: (feature_ranges[n][0] + feature_ranges[n][1]) / 2
                      for n in feature_names}
    feature_scale = {n: ((feature_ranges[n][1] - feature_ranges[n][0]) / 2 or 1.0)
                     for n in feature_names}
    z_rows = []
    for s in samples:
        z = [(s.features[n] - feature_center[n]) / feature_scale[n]
             for n in feature_names]
        z_rows.append(_quadratic_basis(z))
    xtx = [[0.0] * n_terms for _ in range(n_terms)]
    for row in z_rows:
        for i in range(n_terms):
            for j in range(n_terms):
                xtx[i][j] += row[i] * row[j]
    for i in range(n_terms):
        xtx[i][i] += ridge
    xtx_inv = _invert(xtx)

    boundary = data_boundary or samples[0].data_boundary
    data_hash = _data_hash(samples)
    # content-derived model id: same data + features + responses -> same id,
    # so refitting is reproducible (R2 §9.4 fixed-seed reproducibility)
    model_id = "sur-" + hashlib.sha256("|".join([
        data_hash, ",".join(feature_names), ",".join(response_names),
        repr(float(ridge))]).encode("utf-8")).hexdigest()[:10]
    return SurrogateModel(
        model_id=model_id, feature_names=list(feature_names),
        response_names=list(response_names), coefficients=coefficients,
        feature_ranges=feature_ranges, residual_std=residual_std,
        cv_results=cross_validate(samples, feature_names, response_names,
                                  k_folds, ridge),
        training_data_hash=data_hash, n_samples=len(samples),
        n_terms=n_terms, data_boundary=boundary,
        status=("TESTED_SYNTHETIC" if boundary == "SYNTHETIC"
                else "TESTED_NOT_REAL_ENV"),
        feature_center=feature_center, feature_scale=feature_scale,
        xtx_inv=xtx_inv, response_scale=response_scale,
        uncertainty_basis=uncertainty_basis,
    )


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def recommend_candidates(model: SurrogateModel, target_metric: str,
                         target_value: float,
                         candidates: List[Dict[str, float]],
                         current_best_error: Optional[float] = None) -> List[Dict[str, Any]]:
    """Rank candidate micro-parameter sets by Expected Improvement.

    Improvement is defined on negated absolute error vs the macro target.
    The incumbent is a FIXED baseline taken from the caller
    (``current_best_error``) or, when absent, the predicted error at the
    centre of the design. It must never depend on the candidate under
    evaluation: doing so collapses every candidate better than the baseline
    to EI = sigma*phi(0) and destroys the ranking (fixed in v1.1.0).

    Candidates outside the training domain are excluded from the ranking and
    flagged HIGH_EXTRAPOLATION (05 spec: no out-of-domain auto recommendation).
    """
    if target_metric not in model.response_names:
        raise KeyError("未知目标指标: %s" % target_metric)

    if current_best_error is not None:
        incumbent_error = abs(float(current_best_error))
        incumbent_source = "caller"
    else:
        center = {n: (model.feature_ranges[n][0] + model.feature_ranges[n][1]) / 2
                  for n in model.feature_names}
        incumbent_error = abs(model.predict(center).responses[target_metric]
                              - target_value)
        incumbent_source = "center_prediction"
    best_improvement = -incumbent_error

    scored: List[Dict[str, Any]] = []
    for cand in candidates:
        pred = model.predict(cand)
        err = abs(pred.responses[target_metric] - target_value)
        sigma = max(pred.uncertainty[target_metric], 1e-12)
        improvement = -err
        z = (improvement - best_improvement) / sigma
        ei = ((improvement - best_improvement) * _norm_cdf(z)
              + sigma * _norm_pdf(z))
        scored.append({
            "features": dict(cand),
            "predicted_response": pred.responses[target_metric],
            "abs_error": round(err, 6),
            "uncertainty": sigma,
            "improvement": round(improvement, 6),
            "incumbent_error": round(incumbent_error, 6),
            "incumbent_source": incumbent_source,
            "ei": round(max(0.0, ei), 6),          # EI is non-negative
            "domain_status": pred.domain_status,
            "ranking_allowed": pred.domain_status != "HIGH_EXTRAPOLATION",
            "verification_status": "NOT_RUN",
            "note": "EI 推荐的候选必须经真实 PFC 验证，不得直接标为已标定",
        })
    in_domain = [s for s in scored if s["ranking_allowed"]]
    out_domain = [s for s in scored if not s["ranking_allowed"]]
    # EI ties (e.g. all clamped to 0) are broken by the smaller absolute error
    in_domain.sort(key=lambda s: (s["ei"], -s["abs_error"]), reverse=True)
    out_domain.sort(key=lambda s: s["abs_error"])
    return in_domain + out_domain
