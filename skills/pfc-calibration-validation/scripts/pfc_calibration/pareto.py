"""CV-PR5 offline multi-objective Pareto search, hypervolume archive and
multi-dimensional identifiability components (R2 §7).

Non-negotiable design anchors (R2, all mandatory):
  - hard constraints and soft objectives are strictly separated. A candidate
    violating any preregistered hard constraint can NEVER enter the Pareto
    front, is reported as ``INFEASIBLE_HARD_CONSTRAINT`` and can never be
    rescued by a weighted total score;
  - the hypervolume reference point is preregistered before the run and shared
    by every algorithm, every seed and every generation; recomputation on the
    same objective vectors must be bit-identical;
  - an external nondominated archive keeps every historically nondominated
    candidate; members are only ever removed by being explicitly dominated by
    a newer candidate, never by generational replacement;
  - identifiability is reported as multiple separate components and never
    compressed into a single decision score;
  - every candidate stays ``SURROGATE_PREDICTED`` / ``verification_status=
    NOT_RUN``; explanations (see ``explain.py``) attribute the *surrogate
    model*, not physical causality.

The hypervolume implementation is exact: a 2-D sweep plus recursive slicing
(HSO-style) for higher dimensions, no Monte Carlo, no seed dependence.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .bo import _predict as _predict_model

_EPS = 1e-12

HONESTY = {
    "is_calibration_result": False,
    "is_independent_validation": False,
    "data_status": "SURROGATE_PREDICTED",
    "verification_status": "NOT_RUN",
    "attribution_not_causal": True,
}


# ---------------------------------------------------------------------------
# objectives, dominance, fronts
# ---------------------------------------------------------------------------

def normalized_channel_errors(responses: Mapping[str, float],
                              targets: Mapping[str, float],
                              channels: Sequence[str],
                              scales: Mapping[str, float]) -> Dict[str, float]:
    """Per-channel normalized error ẽ_r = |F_r(x) - Y*_r| / s_r (R2 §7.2.1).

    All channels must use the SAME preregistered normalization definition so
    no channel is magnitude-masked by another.
    """
    out: Dict[str, float] = {}
    for c in channels:
        if c not in responses or c not in targets:
            raise KeyError("缺少响应/目标通道: %s" % c)
        s = float(scales.get(c, 1.0))
        if not (s > 0.0) or not math.isfinite(s):
            raise ValueError("通道 %s 的归一化尺度必须为正有限数" % c)
        out[c] = abs(float(responses[c]) - float(targets[c])) / s
    return out


def dominates(a: Sequence[float], b: Sequence[float]) -> bool:
    """Minimization dominance: a <= b everywhere and strictly better somewhere."""
    le = all(float(x) <= float(y) + _EPS for x, y in zip(a, b))
    strict = any(float(x) < float(y) - _EPS for x, y in zip(a, b))
    return le and strict


def pareto_front(objectives: Sequence[Sequence[float]]) -> List[int]:
    """Indices of the nondominated (first-front) candidates."""
    return nondominated_sort(objectives)[0]


def nondominated_sort(objectives: Sequence[Sequence[float]]) -> List[List[int]]:
    """NSGA-II style fast nondominated sorting (minimization)."""
    n = len(objectives)
    domination: List[List[int]] = [[] for _ in range(n)]
    dominated_count = [0] * n
    for i in range(n):
        for j in range(i + 1, n):
            oi, oj = objectives[i], objectives[j]
            if dominates(oi, oj):
                domination[i].append(j)
                dominated_count[j] += 1
            elif dominates(oj, oi):
                domination[j].append(i)
                dominated_count[i] += 1
    fronts: List[List[int]] = []
    current = [i for i in range(n) if dominated_count[i] == 0]
    while current:
        fronts.append(sorted(current))
        nxt: List[int] = []
        for i in current:
            for j in domination[i]:
                dominated_count[j] -= 1
                if dominated_count[j] == 0:
                    nxt.append(j)
        current = nxt
    return fronts


def crowding_distance(front: Sequence[Sequence[float]]) -> List[float]:
    """NSGA-II crowding distance for one front (boundary members = +inf)."""
    m = len(front)
    if m == 0:
        return []
    if m <= 2:
        return [math.inf] * m
    d = [0.0] * m
    n_obj = len(front[0])
    for k in range(n_obj):
        order = sorted(range(m), key=lambda i: front[i][k])
        lo, hi = front[order[0]][k], front[order[-1]][k]
        span = (hi - lo) or 1.0
        d[order[0]] = math.inf
        d[order[-1]] = math.inf
        for pos in range(1, m - 1):
            i = order[pos]
            if math.isinf(d[i]):
                continue
            d[i] += (front[order[pos + 1]][k] - front[order[pos - 1]][k]) / span
    return d


def spacing_metric(front: Sequence[Sequence[float]]) -> float:
    """Mean absolute nearest-neighbour distance (diversity, lower = spread)."""
    if len(front) < 2:
        return 0.0
    dists: List[float] = []
    for i, p in enumerate(front):
        best = min(math.sqrt(sum((a - b) ** 2 for a, b in zip(p, q)))
                   for j, q in enumerate(front) if j != i)
        dists.append(best)
    return sum(dists) / len(dists)


# ---------------------------------------------------------------------------
# exact hypervolume (fixed reference point; deterministic, no sampling)
# ---------------------------------------------------------------------------

def hypervolume(points: Sequence[Sequence[float]],
                ref_point: Sequence[float]) -> float:
    """Exact hypervolume of minimization points w.r.t. a fixed reference point.

    Points outside the reference box contribute nothing. Recomputation on the
    same inputs is bit-identical (pure arithmetic, no RNG).
    """
    d = len(ref_point)
    kept: List[Tuple[float, ...]] = []
    for p in points:
        if len(p) != d:
            raise ValueError("目标向量维度与参考点不一致")
        if all(float(p[k]) <= float(ref_point[k]) + _EPS for k in range(d)):
            kept.append(tuple(float(p[k]) for k in range(d)))
    if not kept:
        return 0.0
    unique = sorted(set(kept))
    return _hv_recursive(unique, tuple(float(r) for r in ref_point), d)


def _hv_2d(pts: List[Tuple[float, float]], ref: Tuple[float, float]) -> float:
    """Exact 2-D hypervolume via the nondominated staircase sweep."""
    front: List[Tuple[float, float]] = []
    for p in sorted(set(pts)):
        if any((f[0] <= p[0] + _EPS and f[1] <= p[1] + _EPS) for f in front):
            continue
        front = [f for f in front
                 if not (p[0] <= f[0] + _EPS and p[1] <= f[1] + _EPS)]
        front.append(p)
    front.sort()
    area = 0.0
    for k, (x, y) in enumerate(front):
        next_x = front[k + 1][0] if k + 1 < len(front) else ref[0]
        if next_x > x:
            area += (next_x - x) * max(0.0, ref[1] - y)
    return area


def _hv_recursive(pts: List[Tuple[float, ...]], ref: Tuple[float, ...],
                  d: int) -> float:
    if d == 2:
        return _hv_2d([(p[0], p[1]) for p in pts], (ref[0], ref[1]))
    values = sorted({p[d - 1] for p in pts})
    total = 0.0
    for j, u in enumerate(values):
        hi = values[j + 1] if j + 1 < len(values) else ref[d - 1]
        if hi <= u:
            continue
        subset = [p[:d - 1] for p in pts if p[d - 1] <= u]
        if subset:
            total += (hi - u) * _hv_recursive(subset, ref[:d - 1], d - 1)
    return total


def reference_point_digest(ref_point: Sequence[float],
                           channels: Sequence[str],
                           hard_caps: Optional[Mapping[str, float]] = None) -> str:
    """SHA-256 of the preregistered reference point / protocol (R2 §7.2.2)."""
    payload = {
        "ref_point": [float(r) for r in ref_point],
        "channels": [str(c) for c in channels],
        "hard_caps": {str(k): float(v) for k, v in (hard_caps or {}).items()},
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# external nondominated archive
# ---------------------------------------------------------------------------

@dataclass
class ArchiveMember:
    features: Dict[str, float]
    objectives: Tuple[float, ...]
    payload: Dict[str, Any] = field(default_factory=dict)


class NondominatedArchive:
    """External archive: historical nondominated solutions are never dropped
    unless explicitly dominated by a newer candidate (R2 §7.2.2)."""

    def __init__(self) -> None:
        self.members: List[ArchiveMember] = []
        self._keys: set = set()

    def add(self, features: Mapping[str, float],
            objectives: Sequence[float],
            payload: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        o = tuple(float(v) for v in objectives)
        key = tuple(sorted((str(k), round(float(v), 12))
                           for k, v in features.items()))
        if key in self._keys:
            return {"accepted": False, "reason": "duplicate_candidate",
                    "archive_size": len(self.members)}
        if any(dominates(m.objectives, o) for m in self.members):
            return {"accepted": False, "reason": "dominated_by_archive",
                    "archive_size": len(self.members)}
        before = len(self.members)
        self.members = [m for m in self.members if not dominates(o, m.objectives)]
        removed = before - len(self.members)
        self.members.append(ArchiveMember(
            features={str(k): float(v) for k, v in features.items()},
            objectives=o,
            payload=dict(payload or {})))
        self._keys.add(key)
        return {"accepted": True, "removed_dominated": removed,
                "archive_size": len(self.members)}

    def objectives(self) -> List[Tuple[float, ...]]:
        return [m.objectives for m in self.members]

    def __len__(self) -> int:
        return len(self.members)


# ---------------------------------------------------------------------------
# feasibility: hard constraints separated from soft objectives
# ---------------------------------------------------------------------------

def evaluate_feasibility(normalized_errors: Mapping[str, float],
                         hard_channel_caps: Optional[Mapping[str, float]] = None,
                         extra_constraints: Optional[Callable[[Mapping[str, float]], Sequence[str]]] = None,
                         features: Optional[Mapping[str, float]] = None) -> Dict[str, Any]:
    """Hard-constraint check. Violations are reported, never folded into a
    weighted score. An infeasible candidate can never enter the Pareto front."""
    violations: List[Dict[str, Any]] = []
    for channel, cap in (hard_channel_caps or {}).items():
        value = float(normalized_errors.get(channel, math.inf))
        if value > float(cap) + _EPS:
            violations.append({
                "type": "HARD_CHANNEL_CAP",
                "channel": str(channel),
                "cap": float(cap),
                "value": round(value, 8),
            })
    if extra_constraints is not None and features is not None:
        for label in extra_constraints({str(k): float(v)
                                        for k, v in features.items()}):
            violations.append({"type": "EXTRA_CONSTRAINT",
                               "channel": str(label), "cap": None, "value": None})
    return {
        "feasible": not violations,
        "violations": violations,
        "label": "" if not violations else "INFEASIBLE_HARD_CONSTRAINT",
    }


# ---------------------------------------------------------------------------
# multi-dimensional identifiability components (R2 §7.2.4)
# ---------------------------------------------------------------------------

def identifiability_components(
        local_min_singular_values: Optional[Sequence[float]] = None,
        effective_ranks: Optional[Sequence[int]] = None,
        local_effective_dofs: Optional[Sequence[int]] = None,
        solution_spread: Optional[Mapping[str, Any]] = None,
        model_disagreement: Optional[Mapping[str, Any]] = None,
        independent_condition_stability: Optional[Mapping[str, Any]] = None,
        singular_threshold: float = 0.1) -> Dict[str, Any]:
    """Five separate identifiability components; a summary score, if shown at
    all, is display-only and must not replace the components (R2 §7.2.4)."""
    mins = [float(v) for v in (local_min_singular_values or [])]
    ranks = [int(v) for v in (effective_ranks or [])]
    dofs = [int(v) for v in (local_effective_dofs or [])]
    return {
        "component_1_local_singular_values": {
            "min_singular_values": [round(v, 6) for v in mins],
            "min_of_mins": round(min(mins), 6) if mins else None,
            "threshold": float(singular_threshold),
            "near_zero_direction_points": sum(1 for v in mins if v < singular_threshold),
        },
        "component_2_effective_rank": {
            "effective_ranks": ranks,
            "local_effective_dofs": dofs,
            "note": "d_local = n - rank_eff(J); n-m 计数下界另行并列",
        },
        "component_3_solution_spread": dict(solution_spread or {}) or {
            "status": "NOT_PROVIDED"},
        "component_4_model_disagreement": dict(model_disagreement or {}) or {
            "status": "NOT_PROVIDED"},
        "component_5_independent_condition_stability": dict(
            independent_condition_stability or {}) or {"status": "NOT_RUN"},
        "summary_score_policy": "DISPLAY_ONLY_NOT_FOR_DECISIONS",
        "note": "可辨识性按分量分别报告；不得压缩为单一评分或把不可辨识方向压成单点值",
    }


# ---------------------------------------------------------------------------
# surrogate-assisted Pareto search (offline; never starts PFC)
# ---------------------------------------------------------------------------

def _feature_key(features: Mapping[str, float], names: Sequence[str]) -> tuple:
    return tuple(round(float(features[n]), 12) for n in names)


def run_pareto_search(model: Any,
                      bounds: Mapping[str, Sequence[float]],
                      targets: Mapping[str, float],
                      channels: Sequence[str],
                      scales: Mapping[str, float],
                      ref_point: Sequence[float],
                      hard_channel_caps: Optional[Mapping[str, float]] = None,
                      extra_constraints: Optional[Callable[[Mapping[str, float]], Sequence[str]]] = None,
                      candidate_pool: Optional[Sequence[Mapping[str, float]]] = None,
                      seed: int = 42,
                      pop_size: int = 40,
                      n_gen: int = 15,
                      n_new_per_gen: int = 12) -> Dict[str, Any]:
    """Surrogate-assisted multi-objective search with a nondominated archive.

    Candidates are sampled in the normalized parameter box and pooled with any
    provided candidate pool; every candidate is scored by the surrogate only
    (no PFC execution). Hard constraints are enforced before dominance; the
    hypervolume of the archive is recorded per generation against the fixed
    preregistered reference point.
    """
    names = list(bounds)
    if not names:
        raise ValueError("参数边界为空")
    ref = [float(r) for r in ref_point]
    if len(ref) != len(channels):
        raise ValueError("参考点维度必须与目标通道数一致")
    for r in ref:
        if not (r > 0.0) or not math.isfinite(r):
            raise ValueError("参考点分量必须为正有限数（运行前预注册）")
    if pop_size < 2 or n_gen < 1:
        raise ValueError("pop_size>=2 且 n_gen>=1")

    rng = random.Random(int(seed))
    archive = NondominatedArchive()
    hv_curve: List[float] = []
    infeasible_records: List[Dict[str, Any]] = []
    n_evaluated = 0
    n_infeasible = 0

    def evaluate(features: Mapping[str, float]) -> Optional[Dict[str, Any]]:
        nonlocal n_evaluated, n_infeasible
        phys = {n: float(features[n]) for n in names}
        pred = _predict_model(model, phys)
        errors = normalized_channel_errors(pred["responses"], targets,
                                           channels, scales)
        feas = evaluate_feasibility(errors, hard_channel_caps,
                                    extra_constraints, phys)
        n_evaluated += 1
        obj_vec = tuple(round(errors[c], 10) for c in channels)
        record: Dict[str, Any] = {
            "features": phys,
            "predicted_response": {c: round(float(pred["responses"][c]), 8)
                                   for c in channels},
            "predicted_uncertainty": {c: round(float(v), 8) for c, v in
                                      (pred.get("uncertainty") or {}).items()
                                      if c in channels},
            "normalized_errors": {c: round(errors[c], 8) for c in channels},
            "objectives": list(obj_vec),
            "domain_status": pred["domain_status"],
            "feasible": feas["feasible"],
            "hard_constraint_label": feas["label"],
            "violations": feas["violations"],
            "honesty": dict(HONESTY),
        }
        if not feas["feasible"]:
            n_infeasible += 1
            infeasible_records.append(record)
            return record
        if pred["domain_status"] == "HIGH_EXTRAPOLATION":
            # same guard as PR4: out-of-domain candidates never enter the front
            record["archive_update"] = {"accepted": False,
                                        "reason": "HIGH_EXTRAPOLATION",
                                        "archive_size": len(archive)}
            n_infeasible += 1
            infeasible_records.append(record)
            return record
        update = archive.add(phys, obj_vec, {"domain_status": pred["domain_status"]})
        record["archive_update"] = update
        return record

    # initial population: pool candidates + normalized-box samples
    population: List[Dict[str, float]] = []
    seen: set = set()
    for cand in (candidate_pool or []):
        f = {n: float(cand[n]) for n in names}
        k = _feature_key(f, names)
        if k not in seen:
            seen.add(k)
            population.append(f)
    def _rand_point() -> Dict[str, float]:
        return {n: float(bounds[n][0]) + (float(bounds[n][1]) - float(bounds[n][0])) * rng.random()
                for n in names}
    while len(population) < pop_size:
        f = _rand_point()
        k = _feature_key(f, names)
        if k not in seen:
            seen.add(k)
            population.append(f)

    for gen in range(int(n_gen)):
        for f in population:
            evaluate(f)
        hv_curve.append(round(hypervolume(archive.objectives(), ref), 10))
        if gen == n_gen - 1:
            break
        # next generation: archive members + survivors by (front, crowding)
        # + fresh samples for diversity; infeasible points never propagate.
        survivors: List[Dict[str, float]] = []
        for m in archive.members:
            survivors.append(dict(m.features))
        fresh: List[Dict[str, float]] = []
        for _ in range(max(0, int(n_new_per_gen))):
            fresh.append(_rand_point())
        candidate_next = survivors + fresh
        if len(candidate_next) > pop_size:
            objs = []
            keys = []
            for f in candidate_next:
                pred = _predict_model(model, {n: float(f[n]) for n in names})
                errors = normalized_channel_errors(pred["responses"], targets,
                                                   channels, scales)
                objs.append([round(errors[c], 10) for c in channels])
                keys.append(_feature_key(f, names))
            fronts = nondominated_sort(objs)
            crowd: Dict[tuple, float] = {}
            for fr in fronts:
                cds = crowding_distance([objs[i] for i in fr])
                for i, cd in zip(fr, cds):
                    crowd[keys[i]] = cd
            # keep highest-crowding candidates first (diversity preserving)
            ranked = sorted(range(len(candidate_next)),
                            key=lambda i: -crowd.get(keys[i], 0.0))
            candidate_next = [candidate_next[i] for i in ranked[:pop_size]]
        population = []
        for f in candidate_next:
            k = _feature_key(f, names)
            if k not in seen:
                seen.add(k)
                population.append(f)
        if not population:
            population = [_rand_point() for _ in range(min(4, pop_size))]

    final_hv = hypervolume(archive.objectives(), ref)
    front_objs = list(archive.objectives())
    report: Dict[str, Any] = {
        "method": "surrogate_assisted_archive_search (hard constraints separated; "
                  "nondominated archive; fixed preregistered reference point)",
        "method_version": "pareto-1.0.0",
        "channels": [str(c) for c in channels],
        "scales": {c: float(scales.get(c, 1.0)) for c in channels},
        "targets": {c: float(targets[c]) for c in channels},
        "reference_point": ref,
        "reference_point_digest": reference_point_digest(ref, channels, hard_channel_caps),
        "hard_channel_caps": {str(k): float(v)
                              for k, v in (hard_channel_caps or {}).items()},
        "seed": int(seed),
        "pop_size": int(pop_size),
        "n_gen": int(n_gen),
        "n_evaluated": n_evaluated,
        "n_infeasible": n_infeasible,
        "hypervolume_curve": hv_curve,
        "final_hypervolume": final_hv,
        "hypervolume_monotone_non_decreasing": all(
            hv_curve[i] <= hv_curve[i + 1] + 1e-9
            for i in range(len(hv_curve) - 1)),
        "archive_size": len(archive),
        "spacing": round(spacing_metric(front_objs), 8),
        "front": [dict(m.features) for m in archive.members],
        "front_objectives": [list(o) for o in front_objs],
        "front_details": [_front_member_dict(m) for m in archive.members],
        "infeasible_examples": infeasible_records[:20],
        "honesty": dict(HONESTY),
        "note": "离线代理 Pareto 搜索；候选均为代理预测，不是标定结果，"
                "不自动选择唯一点（交给协商模块）",
    }
    return report


def _front_member_dict(member: ArchiveMember) -> Dict[str, Any]:
    return {
        "features": dict(member.features),
        "objectives": list(member.objectives),
        "domain_status": member.payload.get("domain_status"),
        "honesty": dict(HONESTY),
    }


__all__ = [
    "normalized_channel_errors", "dominates", "pareto_front",
    "nondominated_sort", "crowding_distance", "spacing_metric",
    "hypervolume", "reference_point_digest", "NondominatedArchive",
    "ArchiveMember", "evaluate_feasibility", "identifiability_components",
    "run_pareto_search", "HONESTY",
]
