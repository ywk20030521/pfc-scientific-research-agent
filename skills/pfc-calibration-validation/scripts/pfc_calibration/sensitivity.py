"""CV-PR1 global sensitivity and identifiability cross-check (R2).

This module adds the *global* screening layer required by CV-04/CV-09 on top
of the existing PR0 Jacobian/SVD audit:

  - independent parameter space: Morris elementary effects + Saltelli/Jansen
    Sobol first-order, total-order and TRUE second-order indices;
  - correlated parameter space: empirical conditional sensitivity and Shapley
    effects on the observed joint sample (standard Sobol is rejected there
    because its independent-input assumption does not hold);
  - an interaction summary that separates true second-order estimates from the
    total higher-order share ``S_Ti - S_i``;
  - a collinearity diagnostic for the observed design; and
  - a cross-check table that compares sensitivity rankings with the PR0
    Jacobian/SVD identifiability verdicts.

All functions are deterministic for a fixed seed and return plain
JSON-serialisable dictionaries. A sensitivity ranking is NEVER a calibration
result, NEVER an independent validation, and NEVER proof that a parameter is
identifiable.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

_METHOD_VERSION = "sensitivity-2.0.0"
_EPS = 1e-12


# ---------------------------------------------------------------------------
# Model / input adaptation
# ---------------------------------------------------------------------------

def _sample_features(sample: Any) -> Dict[str, float]:
    if isinstance(sample, Mapping):
        if "features" in sample and isinstance(sample["features"], Mapping):
            return {str(k): float(v) for k, v in sample["features"].items()}
        return {str(k): float(v) for k, v in sample.items()}
    if hasattr(sample, "features"):
        return {str(k): float(v) for k, v in sample.features.items()}
    raise TypeError("样本必须是 dict、含 features 的 Mapping 或 TrainingSample")


def _normalise_ranges(feature_ranges: Mapping[str, Sequence[float]]) -> Dict[str, Tuple[float, float]]:
    out: Dict[str, Tuple[float, float]] = {}
    for name, bounds in feature_ranges.items():
        if len(bounds) != 2:
            raise ValueError("特征 %s 的范围必须是 [lo, hi]" % name)
        lo, hi = float(bounds[0]), float(bounds[1])
        if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
            raise ValueError("特征 %s 的范围无效: %r" % (name, bounds))
        out[str(name)] = (lo, hi)
    if not out:
        raise ValueError("feature_ranges 不能为空")
    return out


def _response_names(model: Any, responses: Optional[Sequence[str]] = None) -> List[str]:
    if responses is not None:
        return [str(r) for r in responses]
    if hasattr(model, "response_names"):
        return [str(r) for r in model.response_names]
    raise ValueError("无法确定响应名称；请传入 responses 或使用带 response_names 的模型")


def evaluate_model(model: Any, features: Mapping[str, float]) -> Dict[str, float]:
    """Evaluate a callable or surrogate-like object at one feature vector."""
    x = {str(k): float(v) for k, v in features.items()}
    if hasattr(model, "predict"):
        result = model.predict(x)
    elif callable(model):
        result = model(x)
    else:
        raise TypeError("model_or_callable 必须是可调用对象或具有 predict() 的模型")
    if hasattr(result, "responses"):
        result = result.responses
    if isinstance(result, Mapping) and "responses" in result and isinstance(result["responses"], Mapping):
        result = result["responses"]
    if not isinstance(result, Mapping):
        raise TypeError("模型输出必须是响应字典或含 responses 的预测对象")
    return {str(k): float(v) for k, v in result.items()}


def _empirical_quantiles(observed: Sequence[Mapping[str, float]], features: Sequence[str]) -> Dict[str, List[float]]:
    if not observed:
        raise ValueError("observed_distribution 模式需要 observed_samples")
    cols: Dict[str, List[float]] = {}
    for name in features:
        vals = []
        for row in observed:
            if name not in row:
                raise KeyError("observed_samples 缺少特征 %s" % name)
            vals.append(float(row[name]))
        cols[name] = sorted(vals)
    return cols


def _quantile(sorted_values: Sequence[float], u: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    u = min(1.0, max(0.0, float(u)))
    pos = u * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    return float(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo))


class _InputMap:
    """Map normalised [0, 1]^d coordinates to physical feature vectors."""

    def __init__(self, features: Sequence[str], ranges: Dict[str, Tuple[float, float]],
                 input_mode: str, observed: Optional[Sequence[Mapping[str, float]]] = None) -> None:
        if input_mode not in ("uniform_box", "observed_distribution"):
            raise ValueError("input_mode 只能是 uniform_box 或 observed_distribution")
        self.features = list(features)
        self.ranges = ranges
        self.input_mode = input_mode
        self.quantiles = (_empirical_quantiles(observed, self.features)
                          if input_mode == "observed_distribution" else None)

    def point(self, u: Sequence[float]) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for i, name in enumerate(self.features):
            ui = min(1.0, max(0.0, float(u[i])))
            if self.input_mode == "uniform_box":
                lo, hi = self.ranges[name]
                out[name] = lo + ui * (hi - lo)
            else:
                assert self.quantiles is not None
                out[name] = _quantile(self.quantiles[name], ui)
        return out

    def declaration(self) -> Dict[str, Any]:
        if self.input_mode == "uniform_box":
            scope = "声明参数边界内的独立均匀分布（代理模型域内）；不代表试验设计联合分布"
            joint = False
        else:
            scope = "数据经验边缘分位数独立重采样；保留各参数边缘分布，不保留联合相关性"
            joint = False
        return {
            "input_mode": self.input_mode,
            "feature_ranges": {k: [v[0], v[1]] for k, v in self.ranges.items()},
            "joint_design_correlation_preserved": joint,
            "interpretation": scope,
            "not_causal": True,
        }


# ---------------------------------------------------------------------------
# Collinearity diagnostics (observed design)
# ---------------------------------------------------------------------------

def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = min(len(xs), len(ys))
    if n < 2:
        return 0.0
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    dx = [xs[i] - mx for i in range(n)]
    dy = [ys[i] - my for i in range(n)]
    num = sum(a * b for a, b in zip(dx, dy))
    den = math.sqrt(sum(a * a for a in dx) * sum(b * b for b in dy))
    return num / den if den > _EPS else 0.0


def _solve_linear(a: List[List[float]], b: List[float]) -> List[float]:
    n = len(b)
    m = [list(row) + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            raise ValueError("矩阵奇异")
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


def _inverse_matrix(a: List[List[float]]) -> List[List[float]]:
    n = len(a)
    m = [list(row) + [1.0 if i == j else 0.0 for j in range(n)]
         for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            raise ValueError("矩阵奇异")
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


def collinearity_diagnostics(samples: Sequence[Any], feature_names: Sequence[str]) -> Dict[str, Any]:
    """VIF / correlation / effective-rank diagnostics for the observed design."""
    features = [str(f) for f in feature_names]
    rows = [_sample_features(s) for s in samples]
    if len(rows) < 2:
        return {"n_samples": len(rows), "status": "INSUFFICIENT_DATA",
                "multicollinearity_detected": False}
    cols: Dict[str, List[float]] = {f: [r[f] for r in rows] for f in features}
    corr = [[_pearson(cols[a], cols[b]) for b in features] for a in features]
    max_abs_corr = max((abs(corr[i][j]) for i in range(len(features))
                        for j in range(i + 1, len(features))), default=0.0)
    # VIF = diagonal of inverse correlation matrix (ridge-stabilised for rank deficiency)
    ridge = 1e-10
    reg = [[corr[i][j] + (ridge if i == j else 0.0) for j in range(len(features))]
           for i in range(len(features))]
    try:
        inv = _inverse_matrix(reg)
        vif = {f: round(max(1.0, inv[i][i]), 6) for i, f in enumerate(features)}
    except ValueError:
        vif = {f: float("inf") for f in features}
    # PCA / effective rank of the correlation matrix (cyclic Jacobi, stdlib)
    eig: List[float]
    try:
        from .pr0_audit import _jacobi_eigen
        eig, _ = _jacobi_eigen(corr)
    except Exception:  # pragma: no cover - defensive fallback
        eig = [1.0] * len(features)
    eig = [max(0.0, float(v)) for v in eig]
    total = sum(eig) or 1.0
    eff_rank = (total * total) / max(_EPS, sum(v * v for v in eig))
    pc1_share = eig[0] / total if eig else 0.0
    max_vif = max(vif.values()) if vif else 0.0
    detected = bool(max_abs_corr >= 0.9 or max_vif >= 10.0 or eff_rank < max(2.0, 0.5 * len(features)))
    return {
        "n_samples": len(rows),
        "n_features": len(features),
        "correlation_matrix": {a: {b: round(corr[i][j], 6) for j, b in enumerate(features)}
                               for i, a in enumerate(features)},
        "max_abs_correlation": round(max_abs_corr, 6),
        "vif": vif,
        "max_vif": round(max_vif, 3) if math.isfinite(max_vif) else None,
        "pca_eigenvalues": [round(v, 6) for v in eig],
        "effective_rank": round(eff_rank, 4),
        "pc1_share": round(pc1_share, 6),
        "multicollinearity_detected": detected,
        "warning": ("输入参数高度共线/秩亏；独立均匀假设下的敏感性排序不得解释为"
                    "因果效应，须结合可辨识性诊断与数据设计判断") if detected else "",
    }


# ---------------------------------------------------------------------------
# Morris screening
# ---------------------------------------------------------------------------

def _morris_base_and_delta(levels: int) -> Tuple[float, float]:
    if levels < 2:
        raise ValueError("Morris levels 必须 >= 2")
    delta = levels / (2.0 * (levels - 1.0))
    return 1.0 / (levels - 1.0), delta


def morris_screen(model_or_callable: Any,
                  feature_ranges: Mapping[str, Sequence[float]],
                  n_trajectories: int = 10,
                  levels: int = 4,
                  seed: int = 42,
                  input_mode: str = "uniform_box",
                  observed_samples: Optional[Sequence[Any]] = None,
                  responses: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Compute Morris elementary-effect screening indices.

    ``mu_star`` is mean(|EE|) (importance); ``sigma`` is the standard deviation
    of elementary effects (nonlinearity/interaction indicator). Results are
    model-based and non-causal; see the input-mode declaration in the output.
    """
    if n_trajectories < 1:
        raise ValueError("n_trajectories 必须 >= 1")
    ranges = _normalise_ranges(feature_ranges)
    features = list(ranges)
    response_names = _response_names(model_or_callable, responses)
    observed = ([_sample_features(s) for s in observed_samples]
                if observed_samples is not None else None)
    input_map = _InputMap(features, ranges, input_mode, observed)
    step, delta = _morris_base_and_delta(levels)
    n_steps = int(round(delta / step))
    n_grid = levels - 1
    if n_steps < 1 or n_steps > n_grid:
        raise ValueError("Morris levels 无法构造有效增量")
    rng = random.Random(int(seed))
    effects: Dict[str, Dict[str, List[float]]] = {
        r: {f: [] for f in features} for r in response_names
    }
    for _ in range(n_trajectories):
        # Choose a base grid point and a random signed step for each factor.
        base: List[int] = []
        signs: List[int] = []
        for _f in features:
            sign = 1 if rng.random() < 0.5 else -1
            if sign > 0:
                max_base = n_grid - n_steps
                base.append(rng.randint(0, max(0, max_base)))
            else:
                base.append(rng.randint(n_steps, n_grid))
            signs.append(sign)
        order = list(range(len(features)))
        rng.shuffle(order)
        u = [base[i] / n_grid for i in range(len(features))]
        prev_y = evaluate_model(model_or_callable, input_map.point(u))
        for idx in order:
            old = u[idx]
            u[idx] = min(1.0, max(0.0, old + signs[idx] * delta))
            y = evaluate_model(model_or_callable, input_map.point(u))
            actual_delta = u[idx] - old
            if abs(actual_delta) > _EPS:
                for r in response_names:
                    effects[r][features[idx]].append((y[r] - prev_y[r]) / actual_delta)
            prev_y = y
    result_responses: Dict[str, Any] = {}
    for r in response_names:
        mu_star = {}
        sigma = {}
        mu = {}
        for f in features:
            vals = effects[r][f]
            mean = sum(vals) / len(vals) if vals else 0.0
            mu[f] = round(mean, 8)
            mu_star[f] = round(sum(abs(v) for v in vals) / len(vals), 8) if vals else 0.0
            sigma[f] = round(statistics.pstdev(vals), 8) if len(vals) > 1 else 0.0
        ranking = sorted(features, key=lambda f: mu_star[f], reverse=True)
        result_responses[r] = {
            "mu": mu,
            "mu_star": mu_star,
            "sigma": sigma,
            "ranking": ranking,
            "n_elementary_effects": n_trajectories,
        }
    return {
        "method": "Morris elementary effects (one-at-a-time random trajectories)",
        "method_version": _METHOD_VERSION,
        "input_mode": input_mode,
        "input_distribution": input_map.declaration(),
        "feature_names": features,
        "response_names": response_names,
        "n_trajectories": n_trajectories,
        "levels": levels,
        "delta": round(delta, 8),
        "seed": int(seed),
        "responses": result_responses,
        "note": "敏感 ≠ 可辨识；Morris 结果只描述该声明输入分布下代理/模型的基本效应，不是因果结论",
    }


# ---------------------------------------------------------------------------
# Sobol indices (Saltelli/Jansen)
# ---------------------------------------------------------------------------

def _variance(values: Sequence[float]) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    mean = sum(values) / n
    return sum((v - mean) ** 2 for v in values) / (n - 1)


def _sobol_arrays(f_a: Sequence[float], f_b: Sequence[float],
                  f_ab: Sequence[Sequence[float]], feature_names: Sequence[str],
                  prefix: Optional[int] = None) -> Tuple[Dict[str, float], Dict[str, float]]:
    """Compute raw Jansen/Saltelli estimates for one response."""
    if prefix is None:
        indices = list(range(len(f_a)))
    else:
        indices = list(range(min(prefix, len(f_a))))
    n = len(indices)
    variance = _variance([f_a[i] for i in indices] + [f_b[i] for i in indices])
    if variance <= _EPS:
        return ({f: 0.0 for f in feature_names}, {f: 0.0 for f in feature_names})
    first: Dict[str, float] = {}
    total: Dict[str, float] = {}
    for j, f in enumerate(feature_names):
        s1 = sum(f_b[i] * (f_ab[j][i] - f_a[i]) for i in indices) / n / variance
        st = sum((f_a[i] - f_ab[j][i]) ** 2 for i in indices) / (2.0 * n) / variance
        first[f] = s1
        total[f] = st
    return first, total


def _clip_indices(raw_s: Dict[str, float], raw_st: Dict[str, float],
                  features: Sequence[str]) -> Tuple[Dict[str, float], Dict[str, float]]:
    first = {f: min(1.0, max(0.0, raw_s[f])) for f in features}
    total = {f: min(1.0, max(first[f], raw_st[f])) for f in features}
    return first, total


def _quantile_sorted(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return float(s[0])
    pos = (len(s) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(s[lo])
    return float(s[lo] + (s[hi] - s[lo]) * (pos - lo))


def sobol_indices(model_or_callable: Any,
                  feature_ranges: Mapping[str, Sequence[float]],
                  n_base_samples: int = 128,
                  seed: int = 42,
                  input_mode: str = "uniform_box",
                  observed_samples: Optional[Sequence[Any]] = None,
                  responses: Optional[Sequence[str]] = None,
                  n_bootstrap: int = 50,
                  compute_second_order: bool = True) -> Dict[str, Any]:
    """Saltelli/Jansen Sobol indices for INDEPENDENT inputs only.

    Standard Sobol variance decomposition assumes independent inputs. This
    function therefore accepts only ``input_mode='uniform_box'``; correlated
    observed data must use :func:`shapley_effects` or
    :func:`conditional_sensitivity` instead.

    Display estimates are clipped to [0, 1] and constrained to ``S_i <= S_Ti``
    for readability, but every raw estimator value is retained in ``raw_*``
    fields together with bootstrap 90% CIs and half-sample convergence. The
    acceptance diagnostics in ``invariants`` are computed from the RAW values;
    clipping alone never establishes validity. ``second_order`` contains direct
    second-order estimates (Saltelli-style estimator), while
    ``S_Ti - S_i`` is reported separately as the total higher-order share.
    """
    if input_mode != "uniform_box":
        raise ValueError(
            "标准 Sobol 只适用于独立输入 (input_mode='uniform_box')；"
            "相关输入请使用 shapley_effects() 或 conditional_sensitivity()")
    if n_base_samples < 8:
        raise ValueError("n_base_samples 至少需要 8")
    ranges = _normalise_ranges(feature_ranges)
    features = list(ranges)
    response_names = _response_names(model_or_callable, responses)
    observed = ([_sample_features(s) for s in observed_samples]
                if observed_samples is not None else None)
    input_map = _InputMap(features, ranges, input_mode, observed)
    rng = random.Random(int(seed))
    n = int(n_base_samples)
    d = len(features)
    matrix_a = [[rng.random() for _ in range(d)] for _ in range(n)]
    matrix_b = [[rng.random() for _ in range(d)] for _ in range(n)]
    y_a: List[Dict[str, float]] = []
    y_b: List[Dict[str, float]] = []
    for i in range(n):
        y_a.append(evaluate_model(model_or_callable, input_map.point(matrix_a[i])))
        y_b.append(evaluate_model(model_or_callable, input_map.point(matrix_b[i])))
    f_ab: Dict[str, List[Dict[str, float]]] = {}
    for j, f in enumerate(features):
        values = []
        for i in range(n):
            point = list(matrix_a[i])
            point[j] = matrix_b[i][j]
            values.append(evaluate_model(model_or_callable, input_map.point(point)))
        f_ab[f] = values
    pairs: List[Tuple[str, str]] = []
    f_ab_pairs: Dict[Tuple[str, str], List[Dict[str, float]]] = {}
    if compute_second_order:
        for i in range(d):
            for j in range(i + 1, d):
                pair = (features[i], features[j])
                pairs.append(pair)
                values = []
                for k in range(n):
                    point = list(matrix_a[k])
                    point[i] = matrix_b[k][i]
                    point[j] = matrix_b[k][j]
                    values.append(evaluate_model(model_or_callable, input_map.point(point)))
                f_ab_pairs[pair] = values

    responses_out: Dict[str, Any] = {}
    total_raw_violations = 0
    total_raw_order_violations = 0
    total_estimates = 0
    for r in response_names:
        f_a = [v[r] for v in y_a]
        f_b = [v[r] for v in y_b]
        f_ab_r = {f: [v[r] for v in f_ab[f]] for f in features}
        raw_s: Dict[str, float] = {}
        raw_st: Dict[str, float] = {}
        for j, f in enumerate(features):
            s1, st = _sobol_arrays(f_a, f_b, [f_ab_r[f]], [f], None)
            raw_s[f], raw_st[f] = s1[f], st[f]
        first, total = _clip_indices(raw_s, raw_st, features)
        variance = _variance(f_a + f_b)
        mean_b = sum(f_b) / n if n else 0.0
        raw_second: Dict[str, Dict[str, float]] = {
            a: {b: 0.0 for b in features} for a in features
        }
        pair_raw_values: Dict[Tuple[str, str], float] = {}
        if compute_second_order and variance > _EPS:
            for pair in pairs:
                a, b = pair
                f_pair = [v[r] for v in f_ab_pairs[pair]]
                cov_term = (sum(f_b[k] * f_pair[k] for k in range(n)) / n
                            - mean_b * (sum(f_pair) / n))
                sij = cov_term / variance - raw_s[a] - raw_s[b]
                pair_raw_values[pair] = sij
                raw_second[a][b] = sij
                raw_second[b][a] = sij
        # convergence: first half vs full sample, on RAW estimates
        half_raw_s: Dict[str, float] = {}
        half_raw_st: Dict[str, float] = {}
        for j, f in enumerate(features):
            s1, st = _sobol_arrays(f_a, f_b, [f_ab_r[f]], [f], max(4, n // 2))
            half_raw_s[f], half_raw_st[f] = s1[f], st[f]
        half_s, half_st = _clip_indices(half_raw_s, half_raw_st, features)
        # bootstrap over base samples (same index set for fA, fB, fAB_i)
        boot_first: Dict[str, List[float]] = {f: [] for f in features}
        boot_total: Dict[str, List[float]] = {f: [] for f in features}
        boot_second: Dict[Tuple[str, str], List[float]] = {p: [] for p in pairs}
        boot_rng = random.Random(int(seed) + 7919)
        for _ in range(max(0, int(n_bootstrap))):
            idx = [boot_rng.randrange(n) for _ in range(n)]
            b_a = [f_a[i] for i in idx]
            b_b = [f_b[i] for i in idx]
            variance_b = _variance(b_a + b_b)
            if variance_b <= _EPS:
                for f in features:
                    boot_first[f].append(0.0)
                    boot_total[f].append(0.0)
                for pair in pairs:
                    boot_second[pair].append(0.0)
                continue
            for f in features:
                vals = [f_ab_r[f][i] for i in idx]
                s1 = sum(b_b[k] * (vals[k] - b_a[k]) for k in range(n)) / n / variance_b
                st = sum((b_a[k] - vals[k]) ** 2 for k in range(n)) / (2.0 * n) / variance_b
                boot_first[f].append(s1)
                boot_total[f].append(st)
            if compute_second_order:
                mean_bb = sum(b_b) / n
                for pair in pairs:
                    a, b = pair
                    f_pair = [f_ab_pairs[pair][i][r] for i in idx]
                    cov_b = sum(b_b[k] * f_pair[k] for k in range(n)) / n - mean_bb * (sum(f_pair) / n)
                    # use estimator directly from bootstrap sample first orders
                    a_vals = [f_ab_r[a][i] for i in idx]
                    b_vals = [f_ab_r[b][i] for i in idx]
                    sa = sum(b_b[k] * (a_vals[k] - b_a[k]) for k in range(n)) / n / variance_b
                    sb = sum(b_b[k] * (b_vals[k] - b_a[k]) for k in range(n)) / n / variance_b
                    boot_second[pair].append(cov_b / variance_b - sa - sb)
        ci_first = {}
        ci_total = {}
        for f in features:
            if boot_first[f]:
                ci_first[f] = [round(_quantile_sorted(boot_first[f], 0.05), 6),
                               round(_quantile_sorted(boot_first[f], 0.95), 6)]
                ci_total[f] = [round(_quantile_sorted(boot_total[f], 0.05), 6),
                               round(_quantile_sorted(boot_total[f], 0.95), 6)]
            else:
                ci_first[f] = None
                ci_total[f] = None
        ci_second: Dict[str, Dict[str, Any]] = {
            a: {b: None for b in features} for a in features
        }
        if compute_second_order:
            for pair in pairs:
                a, b = pair
                if boot_second[pair]:
                    ci = [round(_quantile_sorted(boot_second[pair], 0.05), 6),
                          round(_quantile_sorted(boot_second[pair], 0.95), 6)]
                else:
                    ci = None
                ci_second[a][b] = ci
                ci_second[b][a] = ci
        sum_first = sum(first.values())
        sum_total = sum(total.values())
        raw_sum_first = sum(raw_s.values())
        convergence_delta = max([abs(first[f] - half_s[f]) for f in features]
                                + [abs(total[f] - half_st[f]) for f in features]) if features else 0.0
        raw_convergence_delta = max(
            [abs(raw_s[f] - half_raw_s[f]) for f in features]
            + [abs(raw_st[f] - half_raw_st[f]) for f in features]) if features else 0.0
        raw_bounds_violations = sum(
            1 for f in features
            if raw_s[f] < -1e-9 or raw_st[f] < -1e-9 or raw_st[f] > 1.0 + 1e-9)
        raw_order_violations = sum(1 for f in features if raw_s[f] > raw_st[f] + 1e-9)
        total_raw_violations += raw_bounds_violations
        total_raw_order_violations += raw_order_violations
        total_estimates += len(features)
        ci_widths = []
        for f in features:
            if ci_total[f]:
                ci_widths.append(ci_total[f][1] - ci_total[f][0])
        max_ci_width = max(ci_widths) if ci_widths else 0.0
        convergence_status = ("CONVERGENCE_INSUFFICIENT"
                              if (raw_convergence_delta > 0.20 or max_ci_width > 0.60)
                              else "CONVERGED")
        responses_out[r] = {
            "first_order": {f: round(first[f], 6) for f in features},
            "total_order": {f: round(total[f], 6) for f in features},
            "first_order_ci90": ci_first,
            "total_order_ci90": ci_total,
            "raw_first_order": {f: round(raw_s[f], 6) for f in features},
            "raw_total_order": {f: round(raw_st[f], 6) for f in features},
            "second_order": ({a: {b: round(raw_second[a][b], 6) for b in features}
                              for a in features} if compute_second_order else None),
            "second_order_ci90": ci_second if compute_second_order else None,
            "second_order_method": ("Saltelli-style E[f_B f_AB_ij]-based direct "
                                    "second-order estimator (raw, not clipped)"
                                    if compute_second_order else "NOT_ESTIMATED"),
            "interaction_total_higher_order": {
                f: round(max(0.0, total[f] - first[f]), 6) for f in features},
            "interaction_total": {
                f: round(max(0.0, total[f] - first[f]), 6) for f in features},
            "ranking_by_total_order": sorted(features, key=lambda f: total[f], reverse=True),
            "sum_first_order": round(sum_first, 6),
            "sum_total_order": round(sum_total, 6),
            "raw_sum_first_order": round(raw_sum_first, 6),
            "convergence_half_vs_full_max_abs_delta": round(convergence_delta, 6),
            "raw_convergence_half_vs_full_max_abs_delta": round(raw_convergence_delta, 6),
            "raw_bounds_violation_count": raw_bounds_violations,
            "raw_order_violation_count": raw_order_violations,
            "max_ci90_width": round(max_ci_width, 6),
            "convergence_status": convergence_status,
        }
    invariants_display_ok = all(
        0.0 <= block["first_order"][f] <= block["total_order"][f] <= 1.0
        for block in responses_out.values() for f in features
    )
    violation_rate = (total_raw_violations + total_raw_order_violations) / max(1, total_estimates)
    statuses = [block["convergence_status"] for block in responses_out.values()]
    return {
        "method": "Saltelli/Jansen Sobol variance decomposition (independent inputs only)",
        "method_version": _METHOD_VERSION,
        "input_mode": input_mode,
        "analysis_space": "independent_parameter_space",
        "input_distribution": input_map.declaration(),
        "feature_names": features,
        "response_names": response_names,
        "n_base_samples": n,
        "n_bootstrap": int(n_bootstrap),
        "seed": int(seed),
        "compute_second_order": bool(compute_second_order),
        "responses": responses_out,
        "invariants": {
            "bounds_0_1": invariants_display_ok,
            "first_order_le_total_order": invariants_display_ok,
            "estimates_clipped": True,
            "evaluated_on_raw": True,
            "clipped_display_ok": invariants_display_ok,
            "raw_bounds_violation_count": total_raw_violations,
            "raw_order_violation_count": total_raw_order_violations,
            "raw_violation_rate": round(violation_rate, 6),
            "clipping_does_not_establish_validity": True,
            "note": ("clipped 字段仅用于展示；验收判读基于 raw_*、bootstrap CI 与"
                     "收敛诊断；原始估计出现负值或超界必须作为估计噪声/收敛问题报告"),
        },
        "convergence": {
            "status": ("CONVERGENCE_INSUFFICIENT"
                       if any(s == "CONVERGENCE_INSUFFICIENT" for s in statuses)
                       else "CONVERGED"),
            "per_response": statuses,
        },
        "note": ("Sobol 仅适用于独立输入空间；相关观测数据必须使用 "
                 "shapley_effects()/conditional_sensitivity()，不得用本函数"
                 "结果解释为相关体系中的独立贡献或因果结论"),
    }


def interaction_matrix(sobol_result: Mapping[str, Any],
                       response: Optional[str] = None) -> Dict[str, Any]:
    """Return interaction summaries derived from a Sobol result.

    Three distinct quantities are kept separate:

      * ``second_order[i][j]``: direct second-order Sobol estimate when the
        Sobol result computed it (raw, unclipped; may be noisy);
      * ``total_higher_order_share[i] = S_Ti - S_i``: all higher-order
        interaction share for parameter i, NOT a pairwise second-order index;
      * ``pairwise_upper_bound[i][j]``: explicit conservative upper-bound proxy
        min(share_i, share_j), NOT a direct second-order estimate.
    """
    features = list(sobol_result.get("feature_names", []))
    responses = sobol_result.get("responses", {})
    if response is None:
        if len(responses) == 1:
            response = next(iter(responses))
        else:
            return {r: interaction_matrix(sobol_result, r) for r in responses}
    if response not in responses:
        raise KeyError("未知响应: %s" % response)
    block = responses[response]
    total = block["total_order"]
    first = block["first_order"]
    share = {f: round(max(0.0, total[f] - first[f]), 6) for f in features}
    upper = {}
    for i, fi in enumerate(features):
        row = {}
        for j, fj in enumerate(features):
            row[fj] = 0.0 if i == j else round(min(share[fi], share[fj]), 6)
        upper[fi] = row
    second = block.get("second_order")
    has_second = isinstance(second, Mapping) and bool(second)
    return {
        "response": response,
        "features": features,
        "total_higher_order_share": share,
        "total_interaction": share,
        "pairwise_upper_bound": upper,
        "second_order": ({a: {b: float(second[a][b]) for b in features}
                          for a in features} if has_second else None),
        "second_order_available": has_second,
        "note": ("total_higher_order_share = S_Ti - S_i 是参数 i 的全部高阶交互份额，"
                 "不是两参数二阶交互；pairwise_upper_bound 仅为保守上界代理，非直接"
                 "二阶 Sobol 估计；second_order 字段在已估计时为直接二阶估计"
                 "（原始值可能有蒙特卡洛噪声）"),
    }


# ---------------------------------------------------------------------------
# Correlated input space: conditional sensitivity and Shapley effects
# ---------------------------------------------------------------------------

def conditional_sensitivity(model_or_callable: Any,
                            feature_ranges: Mapping[str, Sequence[float]],
                            observed_samples: Sequence[Any],
                            responses: Optional[Sequence[str]] = None,
                            n_bins: int = 4) -> Dict[str, Any]:
    """Empirical conditional sensitivity on the observed joint sample.

    For each feature the observed rows are split into quantile bins; the
    variance share of the bin means (``Var(E[Y|bin])/Var(Y)``) and the
    within-bin variance share are reported. This uses the observed joint
    distribution and therefore preserves the empirical correlation structure;
    it is an approximation, not a causal or independent-input Sobol effect.
    """
    if not observed_samples:
        raise ValueError("conditional_sensitivity 需要 observed_samples")
    rows = [_sample_features(s) for s in observed_samples]
    features = list(feature_ranges)
    response_names = _response_names(model_or_callable, responses)
    y_values = [evaluate_model(model_or_callable, row) for row in rows]
    n = len(rows)
    n_bins = max(2, min(int(n_bins), n))
    responses_out: Dict[str, Any] = {}
    for r in response_names:
        ys = [v[r] for v in y_values]
        total_var = _variance(ys)
        per_feature: Dict[str, Any] = {}
        for f in features:
            ordered = sorted(range(n), key=lambda i: (rows[i][f], i))
            bins: List[List[int]] = [[] for _ in range(n_bins)]
            for pos, idx in enumerate(ordered):
                b = min(n_bins - 1, (pos * n_bins) // n)
                bins[b].append(idx)
            bin_means = []
            within_weighted = 0.0
            for members in bins:
                if not members:
                    continue
                vals = [ys[i] for i in members]
                mean = sum(vals) / len(vals)
                bin_means.append((mean, len(vals)))
                within_weighted += sum((v - mean) ** 2 for v in vals)
            if total_var <= _EPS:
                share = 0.0
                within_share = 1.0
            else:
                between = sum(w * (m - sum(ys) / n) ** 2 for m, w in bin_means)
                share = between / ((n - 1) * total_var)
                within_share = within_weighted / ((n - 1) * total_var)
            per_feature[f] = {
                "variance_share": round(max(0.0, min(1.0, share)), 6),
                "within_bin_variance_share": round(max(0.0, min(1.0, within_share)), 6),
                "n_bins": n_bins,
                "n_samples": n,
                "bin_means": [round(m, 6) for m, _ in bin_means],
            }
        ranking = sorted(features, key=lambda f: per_feature[f]["variance_share"], reverse=True)
        responses_out[r] = {
            "variance_share": {f: per_feature[f]["variance_share"] for f in features},
            "per_feature": per_feature,
            "ranking_by_variance_share": ranking,
        }
    return {
        "method": "empirical conditional sensitivity (quantile binning on observed joint sample)",
        "method_version": _METHOD_VERSION,
        "input_mode": "correlated_observed",
        "analysis_space": "correlated_parameter_space",
        "joint_design_correlation_preserved": True,
        "feature_names": features,
        "response_names": response_names,
        "n_samples": n,
        "n_bins": n_bins,
        "responses": responses_out,
        "approximation": "CONDITIONAL_SENSITIVITY_APPROX",
        "note": ("基于观测联合样本的分箱条件敏感性；不是独立输入 Sobol，不是因果结论；"
                 "样本量有限时须结合共线性诊断与 CI 解读"),
    }


def _knn_conditional_v(Y: Any, X: Any, masks: Sequence[int], k: int) -> Any:
    """Return v(mask)=Var(E[Y|X_mask])/Var(Y) for each mask, using numpy."""
    import numpy as np
    n, d = X.shape
    n_resp = Y.shape[1]
    out = np.zeros((len(masks), n_resp), dtype=float)
    var_y = np.var(Y, axis=0, ddof=0)
    for mi, mask in enumerate(masks):
        if mask == 0:
            out[mi, :] = 0.0
            continue
        if mask == (1 << d) - 1:
            out[mi, :] = 1.0
            continue
        cols = [j for j in range(d) if mask & (1 << j)]
        Xs = X[:, cols]
        diff = Xs[:, None, :] - Xs[None, :, :]
        dist = np.sum(diff * diff, axis=2)
        np.fill_diagonal(dist, np.inf)
        kk = min(k, n - 1)
        idx = np.argpartition(dist, kk - 1, axis=1)[:, :kk]
        cond = np.mean(Y[idx], axis=1)
        out[mi, :] = np.where(var_y > 1e-12, np.var(cond, axis=0, ddof=0) / var_y, 0.0)
    return out


def shapley_effects(model_or_callable: Any,
                    feature_ranges: Mapping[str, Sequence[float]],
                    observed_samples: Sequence[Any],
                    responses: Optional[Sequence[str]] = None,
                    n_eval: int = 96,
                    k_neighbors: int = 5,
                    n_bootstrap: int = 10,
                    seed: int = 42) -> Dict[str, Any]:
    """Shapley effects for correlated inputs on the observed joint sample.

    The characteristic function is ``v(S) = Var(E[Y|X_S]) / Var(Y)``. The
    conditional expectation is approximated by k-nearest neighbours on the
    normalised observed feature vectors; this is explicitly an approximation
    (``approximation=True``), with bootstrap 90% CI and closure check
    ``sum_i Sh_i = 1``. Numpy is used for the subset enumeration; when numpy
    is unavailable a clear error is raised rather than silently returning a
    wrong approximation.
    """
    try:
        import numpy as np
    except Exception as exc:  # pragma: no cover - optional dependency guard
        raise RuntimeError("shapley_effects 需要 numpy；请使用 conditional_sensitivity 作为近似") from exc
    if not observed_samples:
        raise ValueError("shapley_effects 需要 observed_samples")
    rows = [_sample_features(s) for s in observed_samples]
    features = list(feature_ranges)
    ranges = _normalise_ranges(feature_ranges)
    response_names = _response_names(model_or_callable, responses)
    n_total = len(rows)
    n_use = min(int(n_eval), n_total)
    if n_use < 4:
        raise ValueError("shapley_effects 需要至少 4 条观测样本")
    # deterministic spread across the observed data (avoid order bias)
    if n_use == n_total:
        chosen = list(range(n_total))
    else:
        chosen = [min(n_total - 1, int(i * n_total / n_use)) for i in range(n_use)]
    X = np.array([[float(rows[i][f]) for f in features] for i in chosen], dtype=float)
    for j, f in enumerate(features):
        lo, hi = ranges[f]
        span = (hi - lo) or 1.0
        X[:, j] = (X[:, j] - lo) / span
    Y = np.array([[evaluate_model(model_or_callable, rows[i])[r]
                   for r in response_names] for i in chosen], dtype=float)
    d = len(features)
    if d > 12:
        raise ValueError("Shapley 枚举仅支持 <=12 个特征")
    masks = list(range(1, (1 << d) - 1))
    all_masks = [0] + masks + [(1 << d) - 1]
    k = max(1, min(int(k_neighbors), n_use - 1))

    def _shapley_from_v(v_by_mask: Any) -> Any:
        # v_by_mask: (2^d, n_resp), with mask indices matching all_masks
        vmap = {m: v_by_mask[i, :] for i, m in enumerate(all_masks)}
        result = np.zeros((d, Y.shape[1]), dtype=float)
        for i in range(d):
            bit = 1 << i
            total = np.zeros(Y.shape[1], dtype=float)
            for mask in range(1 << d):
                if mask & bit:
                    continue
                size = bin(mask).count("1")
                weight = 1.0 / (d * math.comb(d - 1, size))
                total += weight * (vmap[mask | bit] - vmap[mask])
            result[i, :] = total
        return result

    v_full = _knn_conditional_v(Y, X, all_masks, k)
    shap = _shapley_from_v(v_full)
    # bootstrap over rows (with replacement)
    boot_samples: Dict[str, List[List[float]]] = {r: [] for r in response_names}
    rng = np.random.default_rng(int(seed))
    for _ in range(max(0, int(n_bootstrap))):
        idx = rng.integers(0, n_use, size=n_use)
        Xb = X[idx, :]
        Yb = Y[idx, :]
        vb = _knn_conditional_v(Yb, Xb, all_masks, k)
        sb = _shapley_from_v(vb)
        for ri, r in enumerate(response_names):
            boot_samples[r].append([float(sb[j, ri]) for j in range(d)])
    responses_out: Dict[str, Any] = {}
    for ri, r in enumerate(response_names):
        values = {features[j]: round(float(shap[j, ri]), 6) for j in range(d)}
        ci = {}
        for j, f in enumerate(features):
            vals = [row[j] for row in boot_samples[r]]
            if vals:
                vals_sorted = sorted(vals)
                def q(p: float) -> float:
                    pos = (len(vals_sorted) - 1) * p
                    lo = int(math.floor(pos)); hi = int(math.ceil(pos))
                    if lo == hi:
                        return vals_sorted[lo]
                    return vals_sorted[lo] + (vals_sorted[hi] - vals_sorted[lo]) * (pos - lo)
                ci[f] = [round(q(0.05), 6), round(q(0.95), 6)]
            else:
                ci[f] = None
        sum_shap = sum(values.values())
        responses_out[r] = {
            "shapley_effects": values,
            "shapley_effects_ci90": ci,
            "sum_shapley_effects": round(sum_shap, 6),
            "efficiency_closure_error": round(abs(sum_shap - 1.0), 6),
            "ranking_by_shapley": sorted(features, key=lambda f: values[f], reverse=True),
        }
    return {
        "method": "Shapley effects with kNN conditional expectation (observed joint sample)",
        "method_version": _METHOD_VERSION,
        "input_mode": "correlated_observed",
        "analysis_space": "correlated_parameter_space",
        "joint_design_correlation_preserved": True,
        "feature_names": features,
        "response_names": response_names,
        "n_samples_used": n_use,
        "k_neighbors": k,
        "n_bootstrap": int(n_bootstrap),
        "seed": int(seed),
        "approximation": True,
        "responses": responses_out,
        "note": ("Shapley effects 使用经验联合分布的 kNN 条件期望近似，"
                 "并非因果结论；v(S)=Var(E[Y|X_S])/Var(Y)，"
                 "bootstrap CI 与闭合误差必须一并报告；条件采样不稳定时"
                 "应降级使用 conditional_sensitivity 并明确标注近似"),
    }


# ---------------------------------------------------------------------------
# Sensitivity × identifiability cross-check
# ---------------------------------------------------------------------------

def kendall_tau(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Kendall rank correlation tau-b for two equal-length score vectors."""
    n = min(len(xs), len(ys))
    if n < 2:
        return 0.0
    concordant = discordant = ties_x = ties_y = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx = xs[i] - xs[j]
            dy = ys[i] - ys[j]
            if abs(dx) <= _EPS and abs(dy) <= _EPS:
                continue
            if abs(dx) <= _EPS:
                ties_x += 1
            elif abs(dy) <= _EPS:
                ties_y += 1
            elif dx * dy > 0:
                concordant += 1
            else:
                discordant += 1
    denom = math.sqrt((concordant + discordant + ties_x) *
                      (concordant + discordant + ties_y))
    return (concordant - discordant) / denom if denom > _EPS else 0.0


def _unwrap_sensitivity_result(sensitivity_result: Mapping[str, Any]) -> Mapping[str, Any]:
    """Accept either a raw sensitivity result or a module-level wrapper."""
    if "responses" in sensitivity_result:
        return sensitivity_result
    for key in ("shapley", "conditional", "sobol", "morris"):
        block = sensitivity_result.get(key)
        if isinstance(block, Mapping) and "responses" in block:
            return block
    corr = sensitivity_result.get("correlated_observed")
    if isinstance(corr, Mapping):
        for key in ("shapley", "conditional"):
            block = corr.get(key)
            if isinstance(block, Mapping) and "responses" in block:
                return block
    return sensitivity_result


def _importance_from_sensitivity(sensitivity_result: Mapping[str, Any],
                                 response: Optional[str] = None) -> Dict[str, float]:
    sensitivity_result = _unwrap_sensitivity_result(sensitivity_result)
    responses = sensitivity_result.get("responses", {})
    if not responses:
        return {}
    selected = [response] if response is not None else list(responses)
    per_feature: Dict[str, List[float]] = {
        f: [] for f in sensitivity_result.get("feature_names", [])
    }
    for r in selected:
        block = responses[r]
        if "mu_star" in block:
            values = block["mu_star"]
        elif "total_order" in block:
            values = block["total_order"]
        elif "shapley_effects" in block:
            values = block["shapley_effects"]
        elif "variance_share" in block:
            values = block["variance_share"]
        else:
            raise ValueError("敏感性结果缺少 mu_star / total_order / shapley_effects / variance_share")
        max_val = max((abs(float(v)) for v in values.values()), default=0.0) or 1.0
        for f in per_feature:
            per_feature[f].append(abs(float(values.get(f, 0.0))) / max_val)
    return {f: (sum(vals) / len(vals) if vals else 0.0) for f, vals in per_feature.items()}


def identifiability_cross_check(sensitivity_result: Mapping[str, Any],
                                model: Any,
                                samples: Sequence[Any],
                                response: Optional[str] = None) -> Dict[str, Any]:
    """Cross-check sensitivity ranking against PR0 Jacobian/SVD verdicts.

    A high-sensitivity parameter that lies in a near-zero singular direction is
    explicitly marked ``SENSITIVE_BUT_NOT_IDENTIFIABLE``; disagreement is a
    diagnostic to report, never something to silently average away.
    """
    from . import pr0_audit
    if not hasattr(model, "feature_names") or not hasattr(model, "coefficients"):
        raise TypeError("交叉核验需要 SurrogateModel（含 PR0 Jacobian/SVD 可辨识性）")
    sensitivity_result = _unwrap_sensitivity_result(sensitivity_result)
    pr0 = pr0_audit.identify(model, list(samples))
    importance = _importance_from_sensitivity(sensitivity_result, response)
    if not importance:
        raise ValueError("敏感性结果为空，无法交叉核验")
    max_imp = max(importance.values()) or 1.0
    ranked = sorted(importance, key=lambda f: importance[f], reverse=True)
    top_half = set(ranked[:max(1, (len(ranked) + 1) // 2)])
    cross: Dict[str, Any] = {}
    conflicts: List[str] = []
    for f in model.feature_names:
        pr0_entry = pr0.get("per_parameter", {}).get(f, {})
        verdict = pr0_entry.get("verdict", "UNKNOWN")
        imp = importance.get(f, 0.0)
        high = f in top_half or imp >= 0.5 * max_imp
        if high and verdict in ("UNIDENTIFIABLE", "WEAKLY_IDENTIFIABLE"):
            status = "SENSITIVE_BUT_NOT_IDENTIFIABLE"
            conflicts.append(f)
        elif high and verdict == "IDENTIFIABLE":
            status = "CONSISTENT_IDENTIFIABLE"
        elif (not high) and verdict in ("UNIDENTIFIABLE", "WEAKLY_IDENTIFIABLE"):
            status = "LOW_SENSITIVITY_AND_WEAK"
        else:
            status = "CHECK"
        cross[f] = {
            "sensitivity_importance": round(imp, 6),
            "sensitivity_rank": ranked.index(f) + 1 if f in ranked else None,
            "high_sensitivity": bool(high),
            "pr0_verdict": verdict,
            "relative_sensitivity": pr0_entry.get("relative_sensitivity"),
            "weak_direction_share": pr0_entry.get("weak_direction_share"),
            "status": status,
        }
    return {
        "method": "sensitivity ranking × PR0 Jacobian/SVD identifiability cross-check",
        "method_version": _METHOD_VERSION,
        "response": response,
        "pr0_identifiability": pr0,
        "cross_table": cross,
        "conflicts": conflicts,
        "disagreement_is_diagnostic": True,
        "note": "敏感性排序与局部 SVD 判定冲突时必须保留为诊断项；高敏感不等于可辨识",
    }


__all__ = [
    "evaluate_model", "collinearity_diagnostics", "morris_screen",
    "sobol_indices", "interaction_matrix", "kendall_tau",
    "conditional_sensitivity", "shapley_effects",
    "identifiability_cross_check",
]
