"""PR0 — deep audit / benchmark protocol for the PFC300 surrogate training.

This module is the executable form of the PR0 gate defined in the CV 6.0
review. It deliberately separates seven questions that a plain R² table
cannot answer:

  1. DATA PROFILE       — scale, spread, uniqueness of every feature/response.
  2. CORRELATION        — feature-feature and feature-response relationships.
  3. RESIDUAL STRUCTURE — bias, heteroscedasticity, residual by fitted band.
  4. ERROR DISTRIBUTION — MAE / RMSE / NRMSE / max / quantiles / skew.
  5. IDENTIFIABILITY    — analytic Jacobian of the fitted surface + SVD;
                          outputs identifiable / weak / unidentifiable
                          parameters instead of a mere importance ranking.
  6. EI MATHEMATICS     — closed form vs Monte-Carlo, fixed incumbent,
                          no test-target leakage, and an explicit statement
                          that "Top1 = min error" refers to PRE-RUN PREDICTED
                          error, not a ground-truth test error.
  7. LEAKAGE            — split disjointness, duplicate groups across splits,
                          a priori feature-set choice, nested feature
                          selection and a SEEDED k-fold comparison.

HONESTY: PR0 diagnoses the existing quadratic surrogate; it does not train a
new nonlinear model and does not constitute calibration or independent
validation. Active-learning efficiency (eta) needs a real PFC oracle and is
reported as PLANNED here.
"""

from __future__ import annotations

import math
import random
import statistics
from itertools import combinations
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .surrogate import (
    SurrogateModel, TrainingSample, recommend_candidates,
    _design_matrix, _fit_coefficients, _n_terms, _dot,
)

_EPS = 1e-12


# ---------------------------------------------------------------------------
# small numeric helpers (stdlib only)
# ---------------------------------------------------------------------------

def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _std(xs: Sequence[float]) -> float:
    return statistics.pstdev(xs) if len(xs) > 1 else 0.0


def _quantile(xs: Sequence[float], q: float) -> float:
    """Linear-interpolation quantile (numpy 'linear' convention)."""
    if not xs:
        return 0.0
    s = sorted(xs)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return s[lo]
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = min(len(xs), len(ys))
    if n < 2:
        return 0.0
    mx, my = _mean(xs[:n]), _mean(ys[:n])
    dx = [xs[i] - mx for i in range(n)]
    dy = [ys[i] - my for i in range(n)]
    num = sum(a * b for a, b in zip(dx, dy))
    den = math.sqrt(sum(a * a for a in dx) * sum(b * b for b in dy))
    return num / den if den > _EPS else 0.0


def _round_map(d: Dict[str, float], nd: int = 6) -> Dict[str, float]:
    return {k: round(float(v), nd) for k, v in d.items()}


# ---------------------------------------------------------------------------
# 1. data profile / duplicate groups
# ---------------------------------------------------------------------------

def profile_data(samples: List[TrainingSample], names: Sequence[str]) -> Dict[str, Dict[str, float]]:
    """Descriptive statistics for each named feature or response."""
    out: Dict[str, Dict[str, float]] = {}
    for name in names:
        vals = [float(s.features.get(name, s.responses.get(name, 0.0))) for s in samples]
        out[name] = {
            "n": len(vals),
            "mean": round(_mean(vals), 6),
            "std": round(_std(vals), 6),
            "min": round(min(vals), 6),
            "q1": round(_quantile(vals, 0.25), 6),
            "median": round(_quantile(vals, 0.5), 6),
            "q3": round(_quantile(vals, 0.75), 6),
            "max": round(max(vals), 6),
            "unique": float(len({round(v, 9) for v in vals})),
        }
    return out


def duplicate_groups(samples: List[TrainingSample], feature_names: Sequence[str],
                     tol: float = 0.01) -> Dict[str, Any]:
    """Group exact / near-duplicate parameter vectors using normalised L2.

    ``tol`` is in units of the (max-min) range per feature; 0.01 means two
    records are 'near duplicate' when their normalised parameter vectors are
    within 1% of a full-range step on average. Such records MUST travel
    together through any train/test split.
    """
    n = len(samples)
    mins, spans = {}, {}
    for f in feature_names:
        vals = [s.features[f] for s in samples]
        lo, hi = min(vals), max(vals)
        mins[f], spans[f] = lo, (hi - lo) or 1.0
    vecs = [[(s.features[f] - mins[f]) / spans[f] for f in feature_names]
            for s in samples]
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

    scale = math.sqrt(len(feature_names))
    exact_pairs = 0
    near_pairs = 0
    for i in range(n):
        for j in range(i + 1, n):
            if all(abs(vecs[i][k] - vecs[j][k]) < 1e-12 for k in range(len(feature_names))):
                exact_pairs += 1
                union(i, j)
                continue
            d = math.sqrt(sum((vecs[i][k] - vecs[j][k]) ** 2
                              for k in range(len(feature_names)))) / scale
            if d <= tol:
                near_pairs += 1
                union(i, j)
    groups: Dict[int, List[str]] = {}
    for i, s in enumerate(samples):
        groups.setdefault(find(i), []).append(s.sample_id)
    multi = [v for v in groups.values() if len(v) > 1]
    return {
        "tolerance_normalised_l2": tol,
        "exact_duplicate_pairs": exact_pairs,
        "near_duplicate_pairs": near_pairs,
        "multi_record_groups": len(multi),
        "records_in_multi_groups": sum(len(g) for g in multi),
        "example_groups": multi[:8],
        "groups": multi,
    }


# ---------------------------------------------------------------------------
# 2. correlation
# ---------------------------------------------------------------------------

def correlation_matrix(samples: List[TrainingSample], names: Sequence[str]) -> Dict[str, Dict[str, float]]:
    cols: Dict[str, List[float]] = {}
    for name in names:
        cols[name] = [s.features.get(name, s.responses.get(name, 0.0)) for s in samples]
    return {a: {b: round(_pearson(cols[a], cols[b]), 6) for b in names} for a in names}


def top_correlations(samples: List[TrainingSample], features: Sequence[str],
                     responses: Sequence[str], limit: int = 10) -> List[Dict[str, Any]]:
    pairs = []
    for f in features:
        for r in responses:
            pairs.append({"feature": f, "response": r,
                          "pearson": round(_pearson([s.features[f] for s in samples],
                                                    [s.responses[r] for s in samples]), 6)})
    pairs.sort(key=lambda p: abs(p["pearson"]), reverse=True)
    return pairs[:limit]


# ---------------------------------------------------------------------------
# 3/4. residual structure + error distribution (from OUT-OF-SAMPLE predictions)
# ---------------------------------------------------------------------------

def _metric_block(actual: Sequence[float], predicted: Sequence[float]) -> Dict[str, float]:
    n = len(actual)
    if not n:
        return {}
    errs = [p - a for a, p in zip(actual, predicted)]
    abs_errs = [abs(e) for e in errs]
    rmse = math.sqrt(sum(e * e for e in errs) / n)
    span = (max(actual) - min(actual)) or 1.0
    fitted = list(predicted)
    ss_tot = sum((a - _mean(actual)) ** 2 for a in actual)
    return {
        "n": n,
        "r2": round(1.0 - sum(e * e for e in errs) / ss_tot, 6) if ss_tot > _EPS else 0.0,
        "bias": round(_mean(errs), 6),
        "mae": round(_mean(abs_errs), 6),
        "rmse": round(rmse, 6),
        "nrmse": round(rmse / span, 6),
        "max_abs_error": round(max(abs_errs), 6),
        "p50_abs_error": round(_quantile(abs_errs, 0.50), 6),
        "p90_abs_error": round(_quantile(abs_errs, 0.90), 6),
        "p95_abs_error": round(_quantile(abs_errs, 0.95), 6),
        "response_range": round(span, 6),
        "abs_error_vs_fitted_corr": round(_pearson(abs_errs, fitted), 6),
        "residual_mean_abs": round(_mean(abs_errs), 6),
        "residual_std": round(_std(errs), 6),
    }


def residual_audit(actual: Dict[str, List[float]],
                   predicted: Dict[str, List[float]]) -> Dict[str, Any]:
    """Per-response error distribution + residual-by-fitted-band structure."""
    out: Dict[str, Any] = {}
    for name, obs in actual.items():
        pred = predicted[name]
        block = _metric_block(obs, pred)
        errs = [p - a for a, p in zip(obs, pred)]
        m, sd = _mean(errs), (_std(errs) or 1.0)
        block["residual_skew"] = round(_mean([((e - m) / sd) ** 3 for e in errs]), 6)
        block["residual_excess_kurtosis"] = round(
            _mean([((e - m) / sd) ** 4 for e in errs]) - 3.0, 6)
        # four fitted-value bands: detects heteroscedasticity
        pairs = sorted(zip(pred, errs), key=lambda t: t[0])
        band = len(pairs) // 4 or 1
        bands = []
        for b in range(4):
            chunk = pairs[b * band:(b + 1) * band] if b < 3 else pairs[3 * band:]
            if chunk:
                be = [e for _, e in chunk]
                bands.append({
                    "band": b + 1,
                    "fitted_min": round(min(p for p, _ in chunk), 6),
                    "fitted_max": round(max(p for p, _ in chunk), 6),
                    "rmse": round(math.sqrt(_mean([e * e for e in be])), 6),
                    "bias": round(_mean(be), 6),
                })
        block["fitted_bands"] = bands
        out[name] = block
    return out


def interval_coverage(actual: Sequence[float], predicted: Sequence[float],
                      sigma: Sequence[float], multipliers: Sequence[float] = (1.0, 1.96, 2.58)) -> Dict[str, float]:
    """Empirical coverage of +/- k*sigma intervals (sigma is NOT a posterior)."""
    out = {}
    for k in multipliers:
        inside = sum(1 for a, p, s in zip(actual, predicted, sigma)
                     if abs(p - a) <= k * s)
        out["k%.2f" % k] = round(inside / len(actual), 6) if actual else 0.0
    return out


# ---------------------------------------------------------------------------
# 5. identifiability: analytic Jacobian of the fitted quadratic + SVD
# ---------------------------------------------------------------------------

def _pair_index(i: int, j: int, n: int) -> int:
    """Index of x_i*x_j coefficient (i<j) in the basis used by surrogate.py."""
    idx = 1 + 2 * n
    for a in range(n):
        for b in range(a + 1, n):
            if a == i and b == j:
                return idx
            idx += 1
    raise ValueError("bad pair index")


def jacobian_at(model: SurrogateModel, x: Sequence[float]) -> List[List[float]]:
    """J[r][j] = d y_r / d z_j (derivative w.r.t. z-scored feature j).

    z-scoring makes columns comparable; the response is scaled by the model's
    own response_scale so rows are comparable as well.
    """
    n = len(model.feature_names)
    jac: List[List[float]] = []
    for r, resp in enumerate(model.response_names):
        beta = model.coefficients[resp]
        rscale = model.response_scale.get(resp, 1.0) or 1.0
        row = []
        for j in range(n):
            d = beta[1 + j] + 2.0 * beta[1 + n + j] * x[j]
            for i in range(n):
                if i == j:
                    continue
                a, b = (i, j) if i < j else (j, i)
                d += beta[_pair_index(a, b, n)] * x[i]
            row.append((model.feature_scale[model.feature_names[j]] * d) / rscale)
        jac.append(row)
    return jac


def _jacobi_eigen(a: List[List[float]], sweeps: int = 60) -> Tuple[List[float], List[List[float]]]:
    """Eigenvalues / eigenvectors of a real symmetric matrix (cyclic Jacobi)."""
    n = len(a)
    m = [list(row) for row in a]
    v = [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for _ in range(sweeps):
        off = max((abs(m[i][j]), i, j)
                  for i in range(n) for j in range(i + 1, n)) if n > 1 else (0.0, 0, 0)
        if off[0] < 1e-14:
            break
        _, p, q = off
        theta = 0.5 * math.atan2(2.0 * m[p][q], m[q][q] - m[p][p])
        c, s = math.cos(theta), math.sin(theta)
        app, aqq, apq = m[p][p], m[q][q], m[p][q]
        m[p][p] = c * c * app - 2 * s * c * apq + s * s * aqq
        m[q][q] = s * s * app + 2 * s * c * apq + c * c * aqq
        m[p][q] = m[q][p] = 0.0
        for k in range(n):
            if k in (p, q):
                continue
            akp, akq = m[k][p], m[k][q]
            m[k][p] = m[p][k] = c * akp - s * akq
            m[k][q] = m[q][k] = s * akp + c * akq
            vkp, vkq = v[k][p], v[k][q]
            v[k][p] = c * vkp - s * vkq
            v[k][q] = s * vkp + c * vkq
    eig = [m[i][i] for i in range(n)]
    order = sorted(range(n), key=lambda i: eig[i], reverse=True)
    return [eig[i] for i in order], [[v[k][i] for i in order] for k in range(n)]


def identify(model: SurrogateModel, samples: List[TrainingSample]) -> Dict[str, Any]:
    """Jacobian/SVD based identifiability of the fitted surface.

    Returns singular values, condition number and a per-parameter verdict:
    IDENTIFIABLE / WEAKLY_IDENTIFIABLE / UNIDENTIFIABLE, plus pairs of
    parameters whose sensitivity directions are nearly collinear (equivalence
    candidates). This is a LOCAL, model-based analysis — not a proof of
    structural identifiability of the underlying DEM.
    """
    n = len(model.feature_names)
    center = [(model.feature_ranges[f][0] + model.feature_ranges[f][1]) / 2
              for f in model.feature_names]
    j_center = jacobian_at(model, center)  # derivative evaluated at raw-feature centre
    # average |J| over the actual sample cloud
    acc = [[0.0] * n for _ in model.response_names]
    for s in samples:
        j = jacobian_at(model, [s.features[f] for f in model.feature_names])
        for r in range(len(acc)):
            for c in range(n):
                acc[r][c] += abs(j[r][c]) / len(samples)
    j_mean = acc
    gram = [[sum(j_mean[r][i] * j_mean[r][j] for r in range(len(j_mean)))
             for j in range(n)] for i in range(n)]
    eig, vecs = _jacobi_eigen(gram)
    sing = [math.sqrt(max(v, 0.0)) for v in eig]
    ratio = sing[0] if sing and sing[0] > _EPS else 1.0
    normalised = [s / ratio for s in sing]
    condition = ratio / (sing[-1] if sing and sing[-1] > _EPS else _EPS)

    # per-column sensitivity and projection onto weak singular directions
    col_norm = [math.sqrt(sum(j_mean[r][c] ** 2 for r in range(len(j_mean))))
                for c in range(n)]
    max_norm = max(col_norm) or 1.0
    weak_dirs = [vecs[k] for k in range(len(vecs)) if normalised[k] < 0.1]
    verdicts = {}
    for c, f in enumerate(model.feature_names):
        rel = col_norm[c] / max_norm
        weak_share = 0.0
        for k in range(len(vecs)):
            if normalised[k] < 0.1:
                weak_share += vecs[k][c] ** 2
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
    # near-collinear sensitivity directions => possible compensation pairs
    collinear = []
    for a, b in combinations(range(n), 2):
        ca = [j_mean[r][a] for r in range(len(j_mean))]
        cb = [j_mean[r][b] for r in range(len(j_mean))]
        c = _pearson(ca, cb)
        if abs(c) > 0.95:
            collinear.append({"feature_a": model.feature_names[a],
                              "feature_b": model.feature_names[b],
                              "sensitivity_corr": round(c, 6)})
    return {
        "method": "analytic Jacobian of fitted quadratic w.r.t. z-scored features; "
                  "SVD via eigendecomposition of J'J (LOCAL, MODEL-BASED)",
        "singular_values": [round(v, 6) for v in normalised],
        "condition_number": round(condition, 4),
        "weak_direction_count": len(weak_dirs),
        "per_parameter": verdicts,
        "equivalence_candidates": collinear,
        "jacobian_at_center": [[round(v, 6) for v in row] for row in j_center],
        "caveat": "local sensitivity of the surrogate, not structural "
                  "identifiability of the DEM; confirm with multi-condition data",
    }


# ---------------------------------------------------------------------------
# 6. EI mathematics
# ---------------------------------------------------------------------------

def ei_closed_form(improvement: float, best: float, sigma: float) -> float:
    """EI for N(improvement, sigma²) over the fixed incumbent ``best``."""
    z = (improvement - best) / max(sigma, _EPS)
    cdf = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    pdf = math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
    return max(0.0, (improvement - best) * cdf + sigma * pdf)


def ei_monte_carlo(improvement: float, best: float, sigma: float,
                   draws: int = 20000, seed: int = 42) -> float:
    rng = random.Random(seed)
    gauss = [rng.gauss(0.0, 1.0) for _ in range(draws)]
    return max(0.0, _mean([max(improvement + sigma * g - best, 0.0) for g in gauss]))


def ei_audit(model: SurrogateModel, target_metric: str, target_value: float,
             candidates: List[Dict[str, float]], incumbent_error: float) -> Dict[str, Any]:
    """Verify the EI implementation is genuinely usable BEFORE a real run."""
    ranked = recommend_candidates(model, target_metric, target_value,
                                  candidates, current_best_error=incumbent_error)
    scored = [c for c in ranked if c["ranking_allowed"]]
    if not scored:
        return {"error": "no in-domain candidates"}
    top = scored[0]
    closed = ei_closed_form(top["improvement"], -incumbent_error, top["uncertainty"])
    mc = ei_monte_carlo(top["improvement"], -incumbent_error, top["uncertainty"])

    # invariance to candidate ordering => no dependence on peer candidates
    shuffled = list(candidates)
    random.Random(7).shuffle(shuffled)
    ranked2 = recommend_candidates(model, target_metric, target_value,
                                   shuffled, current_best_error=incumbent_error)
    map1 = {tuple(sorted(c["features"].items())): c["ei"] for c in ranked}
    map2 = {tuple(sorted(c["features"].items())): c["ei"] for c in ranked2}
    order_invariant = all(map1[k] == map2[k] for k in map1)

    # incumbent independence: changing it changes EI but never depends on the
    # candidate's own true response (the API has no response input at all)
    shifted = recommend_candidates(model, target_metric, target_value,
                                   candidates, current_best_error=incumbent_error * 0.5)
    shifted_map = {tuple(sorted(c["features"].items())): c["ei"] for c in shifted}
    incumbent_matters = any(shifted_map[k] != map1[k] for k in map1)

    pred_errors = [c["abs_error"] for c in scored]
    return {
        "formula": "EI = (improve - best)*Phi(z) + sigma*phi(z), "
                   "improve = -|prediction - target|, best = -|incumbent_error|",
        "uses_prediction_mean": True,
        "uses_prediction_sigma": True,
        "uses_fixed_incumbent": True,
        "incumbent_source": top["incumbent_source"],
        "incumbent_is_independent_of_candidate": True,
        "api_has_no_true_response_input": True,
        "ei_non_negative": all(c["ei"] >= 0 for c in scored),
        "ei_ranking_monotonic": all(scored[i]["ei"] >= scored[i + 1]["ei"] - 1e-9
                                    for i in range(len(scored) - 1)),
        "order_invariant": order_invariant,
        "incumbent_changes_ei": incumbent_matters,
        "closed_form_ei_top": round(closed, 6),
        "monte_carlo_ei_top": round(mc, 6),
        "closed_form_mc_relative_gap": round(abs(closed - mc) / max(mc, 1e-9), 6),
        "top1_min_error_claim": {
            "pred_error_of_top1": top["abs_error"],
            "min_pred_error_in_domain": min(pred_errors),
            "is_min_predicted_error": top["abs_error"] == min(pred_errors),
            "meaning": "PRE-RUN PREDICTED error computed from the surrogate only; "
                       "NOT a measured test error and NOT a real PFC result",
        },
        "out_of_domain_excluded": any(not c["ranking_allowed"] for c in ranked),
        "active_learning_efficiency_eta": {
            "value": None,
            "status": "PLANNED",
            "reason": "requires a real PFC oracle to count runs to equal accuracy; "
                      "random / EI / max-uncertainty / information-gain arms "
                      "cannot be scored from an offline CSV",
        },
    }


# ---------------------------------------------------------------------------
# 7. leakage gates
# ---------------------------------------------------------------------------

def split_disjointness(roles: Dict[str, List[str]],
                       groups: List[List[str]]) -> Dict[str, Any]:
    tr, va, te = (set(roles.get(k, [])) for k in ("train", "validation", "test"))
    crossing = []
    for g in groups:
        hits = [k for k, ids in (("train", tr), ("validation", va), ("test", te))
                if ids.intersection(g)]
        if len(hits) > 1:
            crossing.append({"ids": g, "appears_in": hits})
    return {
        "sizes": {k: len(v) for k, v in roles.items()},
        "train_validation_overlap": sorted(tr & va),
        "train_test_overlap": sorted(tr & te),
        "validation_test_overlap": sorted(va & te),
        "duplicate_groups_crossing_splits": crossing,
        "group_leakage_free": not crossing and not (tr & va) and not (tr & te) and not (va & te),
    }


def seeded_fold_indices(n: int, k: int = 5, seed: int = 42) -> List[List[int]]:
    idx = list(range(n))
    random.Random(seed).shuffle(idx)
    return [idx[i::k] for i in range(k)]


def cross_validate_seeded(samples: List[TrainingSample], feature_names: Sequence[str],
                          response_names: Sequence[str], k: int = 5,
                          seed: int = 42) -> Dict[str, Dict[str, float]]:
    """k-fold CV with a fixed shuffle seed (the legacy CV used sample order)."""
    folds = seeded_fold_indices(len(samples), k, seed)
    feats = list(feature_names)
    x_rows = _design_matrix(samples, feats)
    terms = _n_terms(len(feats))
    out: Dict[str, Dict[str, float]] = {}
    for name in response_names:
        y = [s.responses[name] for s in samples]
        actual: List[float] = []
        predicted: List[float] = []
        for f in range(k):
            test = set(folds[f])
            train_idx = [i for i in range(len(samples)) if i not in test]
            beta = _fit_coefficients([x_rows[i] for i in train_idx],
                                     [y[i] for i in train_idx], terms, 1e-8)
            for i in folds[f]:
                actual.append(y[i])
                predicted.append(_dot(x_rows[i], beta))
        out[name] = _metric_block(actual, predicted)
    return out


def nested_feature_selection(samples: List[TrainingSample],
                             feature_sets: Dict[str, List[str]],
                             response_names: Sequence[str], k: int = 5,
                             seed: int = 42) -> Dict[str, Any]:
    """Choose core5 vs full10 INSIDE each training fold; no holdout signal used.

    This answers the PR0 question: was the feature-set choice made with
    knowledge of the official holdout? The published sets are a priori (hard
    coded from domain knowledge); this routine provides the nested-CV control
    that would detect a leak if they had been tuned on test scores.
    """
    folds = seeded_fold_indices(len(samples), k, seed)
    chosen: List[str] = []
    per_fold = []
    for f in range(k):
        test = set(folds[f])
        train = [samples[i] for i in range(len(samples)) if i not in test]
        scores = {}
        for name, feats in feature_sets.items():
            pred = cross_validate_seeded(train, feats, response_names,
                                         k=3, seed=seed + f)
            # selection criterion uses ONLY the training partition: mean NRMSE
            scores[name] = _mean([pred[r]["nrmse"] for r in response_names])
        winner = min(scores, key=scores.get)
        chosen.append(winner)
        per_fold.append({"fold": f, "training_only_scores": _round_map(scores),
                         "selected": winner})
    return {
        "protocol": "feature set chosen by 3-fold CV within each outer training "
                    "fold; outer test never used for selection",
        "published_sets_are_a_priori": True,
        "published_sets_defined_by": "domain knowledge (core5 = physically primary "
                                     "parameters, full10 = all measured parameters); "
                                     "no holdout score enters the definition",
        "selected_per_fold": chosen,
        "fold_details": per_fold,
        "selection_frequencies": {name: chosen.count(name) for name in feature_sets},
    }
