"""Compute the analysis items the user approved for P4.

The workflow gate only proves that an analysis/plot scope was confirmed; it
does not tell the analysis where that scope is.  This module turns the approved
scope into named, auditable results so a request cannot silently disappear:
every requested item is either COMPUTED with its formula and inputs, or
NOT_CAPTURED / UNSUPPORTED with a reason.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

ALIASES = {
    "peak_axial_stress": "peak_axial_stress_pa",
    "peak_axial_stress_pa": "peak_axial_stress_pa",
    "peak_stress": "peak_axial_stress_pa",
    "peak_axial_strain": "peak_axial_strain",
    "initial_axial_stiffness": "initial_axial_stiffness_pa",
    "initial_axial_stiffness_pa": "initial_axial_stiffness_pa",
    "bond_break_statistics": "bond_break_statistics",
    "bond_break": "bond_break_statistics",
    "residual_axial_stress": "residual_axial_stress_pa",
    "residual_axial_stress_pa": "residual_axial_stress_pa",
    "final_axial_strain": "final_axial_strain",
}

FORMULAS = {
    "peak_axial_stress_pa": {
        "formula": "max(axial_stress_pa)",
        "unit": "Pa",
        "inputs": ["axial_stress_pa"],
    },
    "peak_axial_strain": {
        "formula": "axial_strain[argmax(axial_stress_pa)]",
        "unit": "1",
        "inputs": ["axial_strain", "axial_stress_pa"],
    },
    "initial_axial_stiffness_pa": {
        "formula": (
            "least-squares slope of axial_stress_pa over 10%-50% of the peak "
            "on the rising branch"
        ),
        "unit": "Pa",
        "inputs": ["axial_strain", "axial_stress_pa", "peak_axial_stress_pa"],
    },
    "bond_break_statistics": {
        "formula": (
            "final cumulative parallel-bond break count by mode; requires a "
            "captured fracture/bond-break event channel"
        ),
        "unit": "event",
        "inputs": [
            "crack_count_cumulative",
            "crack_tension_cumulative",
            "crack_shear_cumulative",
        ],
    },
    "residual_axial_stress_pa": {
        "formula": "axial_stress_pa[-1]",
        "unit": "Pa",
        "inputs": ["axial_stress_pa"],
    },
    "final_axial_strain": {
        "formula": "axial_strain[-1]",
        "unit": "1",
        "inputs": ["axial_strain"],
    },
}


def _as_float_list(values: Iterable[Any]) -> np.ndarray:
    array = np.asarray(list(values), dtype=np.float64)
    if array.ndim != 1:
        raise ValueError("REQUESTED_SCOPE_SERIES_NOT_ONE_DIMENSIONAL")
    return array


def _arr(series: dict[str, Any], key: str) -> np.ndarray | None:
    if key not in series:
        return None
    try:
        array = _as_float_list(series[key])
    except (TypeError, ValueError):
        return None
    return array if array.size else None


def _peak(stress: np.ndarray) -> int:
    finite = np.where(np.isfinite(stress))[0]
    if not finite.size:
        raise ValueError("REQUESTED_SCOPE_NO_FINITE_STRESS")
    return int(finite[np.argmax(stress[finite])])


def _stiffness(strain: np.ndarray, stress: np.ndarray, peak_index: int) -> tuple[float, str, int]:
    peak = float(stress[peak_index])
    pre_strain = strain[: peak_index + 1]
    pre_stress = stress[: peak_index + 1]
    finite = np.isfinite(pre_strain) & np.isfinite(pre_stress)

    def _fit(low_fraction: float, high_fraction: float) -> tuple[float, int] | None:
        mask = (
            finite
            & (pre_stress >= low_fraction * peak)
            & (pre_stress <= high_fraction * peak)
        )
        if int(mask.sum()) < 3:
            return None
        return float(np.polyfit(pre_strain[mask], pre_stress[mask], 1)[0]), int(mask.sum())

    primary = _fit(0.10, 0.50)
    if primary is not None:
        return primary[0], "LEAST_SQUARES_10_50_PERCENT_PEAK", primary[1]
    # Sparse sampling often leaves fewer than three points in 10-50% of peak.
    # Widen the rising branch instead of silently degrading to a secant that
    # starts at zero stress (the specimen is not in contact at the start).
    widened = _fit(0.05, 0.95)
    if widened is not None:
        return widened[0], "LEAST_SQUARES_5_95_PERCENT_PEAK_WIDENED", widened[1]
    positive = finite & (pre_stress > 0.0)
    if int(positive.sum()) >= 3:
        slope = float(np.polyfit(pre_strain[positive], pre_stress[positive], 1)[0])
        return slope, "LEAST_SQUARES_POSITIVE_RISING_BRANCH", int(positive.sum())
    # Fallback is disclosed: it is a secant, not a tangent stiffness.
    denominator = strain[peak_index]
    if math.isfinite(denominator) and denominator != 0.0:
        return float(peak / denominator), "SECANT_0_TO_PEAK_FALLBACK", 0
    raise ValueError("REQUESTED_SCOPE_STIFFNESS_UNAVAILABLE")


def _item(
    status: str,
    item_id: str,
    *,
    value: Any = None,
    reason: str | None = None,
    method: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spec = FORMULAS[item_id]
    record = {
        "id": item_id,
        "status": status,
        "value": value,
        "unit": spec["unit"],
        "formula": spec["formula"],
        "inputs": list(spec["inputs"]),
    }
    if method:
        record["method"] = method
    if reason:
        record["reason"] = reason
    if extra:
        record.update(extra)
    return record


def _case_items(case: dict[str, Any], metric_ids: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    series = case.get("series") or {}
    strain = _arr(series, "axial_strain")
    stress = _arr(series, "axial_stress_pa")
    items: list[dict[str, Any]] = []
    missing: list[str] = []
    peak_index: int | None = None
    if stress is not None:
        try:
            peak_index = _peak(stress)
        except ValueError:
            peak_index = None
    for metric_id in metric_ids:
        if metric_id == "peak_axial_stress_pa":
            if stress is None or peak_index is None:
                items.append(_item("NOT_CAPTURED", metric_id, reason="CHANNEL_axial_stress_pa_NOT_CAPTURED"))
            else:
                items.append(_item("COMPUTED", metric_id, value=float(stress[peak_index])))
        elif metric_id == "peak_axial_strain":
            if strain is None or peak_index is None or peak_index >= strain.size:
                items.append(_item("NOT_CAPTURED", metric_id, reason="CHANNEL_axial_strain_NOT_CAPTURED"))
            elif not math.isfinite(float(strain[peak_index])):
                items.append(_item("NOT_CAPTURED", metric_id, reason="NON_FINITE_VALUE"))
            else:
                items.append(_item("COMPUTED", metric_id, value=float(strain[peak_index])))
        elif metric_id == "initial_axial_stiffness_pa":
            if strain is None or stress is None or peak_index is None:
                items.append(_item("NOT_CAPTURED", metric_id, reason="CHANNELS_NOT_CAPTURED"))
            else:
                try:
                    value, method, points = _stiffness(strain, stress, peak_index)
                except ValueError as exc:
                    items.append(_item("NOT_CAPTURED", metric_id, reason=str(exc)))
                else:
                    items.append(_item(
                        "COMPUTED",
                        metric_id,
                        value=value,
                        method=method,
                        extra={"fit_points": points},
                    ))
        elif metric_id == "bond_break_statistics":
            if not case.get("crack_available"):
                items.append(_item(
                    "NOT_CAPTURED",
                    metric_id,
                    reason=(
                        "EVENT_CHANNEL_NOT_CAPTURED: No fracture/bond-break events "
                        "were captured. A zero count would be a missing-channel "
                        "artefact, not a measurement."
                    ),
                ))
            else:
                tension = _arr(series, "crack_tension_cumulative")
                shear = _arr(series, "crack_shear_cumulative")
                total = _arr(series, "crack_count_cumulative")
                if total is None or not math.isfinite(float(total[-1])):
                    items.append(_item("NOT_CAPTURED", metric_id, reason="EVENT_CHANNEL_EMPTY"))
                else:
                    items.append(_item(
                        "COMPUTED",
                        metric_id,
                        value={
                            "total": int(total[-1]),
                            "tension": int(tension[-1]) if tension is not None else None,
                            "shear": int(shear[-1]) if shear is not None else None,
                        },
                        extra={"unit": "event"},
                    ))
        elif metric_id == "residual_axial_stress_pa":
            if stress is None:
                items.append(_item("NOT_CAPTURED", metric_id, reason="CHANNEL_axial_stress_pa_NOT_CAPTURED"))
            else:
                items.append(_item("COMPUTED", metric_id, value=float(stress[-1])))
        elif metric_id == "final_axial_strain":
            if strain is None:
                items.append(_item("NOT_CAPTURED", metric_id, reason="CHANNEL_axial_strain_NOT_CAPTURED"))
            else:
                items.append(_item("COMPUTED", metric_id, value=float(strain[-1])))
        else:
            missing.append(metric_id)
    return items, missing


def normalize_scope(scope: Any) -> dict[str, Any] | None:
    if scope is None:
        return None
    plot = None
    if isinstance(scope, str):
        metrics: list[Any] = [scope]
    elif isinstance(scope, dict):
        metrics = scope.get("metrics") or scope.get("items") or scope.get("questions") or []
        plot = scope.get("plot_authorization") or scope.get("plots")
    elif isinstance(scope, (list, tuple)):
        metrics = list(scope)
    else:
        raise ValueError("ANALYSIS_SCOPE_INVALID")
    normalized: list[str] = []
    for entry in metrics:
        raw = entry.get("id") if isinstance(entry, dict) else entry
        if raw is None:
            continue
        key = str(raw).strip()
        target = ALIASES.get(key, key)
        if target not in normalized:
            normalized.append(target)
    return {
        "metrics": normalized,
        "plot_authorization": plot if plot is None or isinstance(plot, str) else str(plot),
    }


def compute_requested_scope(analysis: dict[str, Any], scope: Any) -> dict[str, Any]:
    normalized = normalize_scope(scope)
    if normalized is None:
        return {"status": "NOT_REQUESTED", "items": []}
    cases_out: list[dict[str, Any]] = []
    unsupported: list[str] = []
    for case in analysis.get("cases", []):
        items, missing = _case_items(case, normalized["metrics"])
        for metric_id in missing:
            if metric_id not in unsupported:
                unsupported.append(metric_id)
        cases_out.append({
            "case_id": int(case.get("case_id", 0)),
            "items": items,
        })
    return {
        "status": "GENERATED",
        "scope_source": "user_approved_p4_scope",
        "plot_authorization": normalized["plot_authorization"],
        "requested_metrics": list(normalized["metrics"]),
        "unsupported_metrics": unsupported,
        "cases": cases_out,
    }
