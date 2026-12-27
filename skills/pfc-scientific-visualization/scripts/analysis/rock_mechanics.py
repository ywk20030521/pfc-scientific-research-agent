"""Trusted UCS / BTS index metrics (CC04, offline only; no PFC execution).

Scope: nominal uniaxial-compression indices and Brazilian-disc nominal
conversion / evidence-gated splitting strength, computed from explicitly
declared units, sign convention and geometry.  Missing inputs never fabricate
a value: every requested index is either COMPUTED or NOT_COMPUTED with an
explicit reason, so a peak can be reported even when the modulus is not.

Reuses ``analysis.units`` for all unit conversions and ``sample.axial_stress``
/ ``sample.axial_strain`` conventions from ``analysis.channels`` (compression
positive, nominal load over initial area, engineering strain).  It is not
wired into chart selection or the requested-scope pipeline; that wiring stays
with Codex.  Method notes: docs/trusted-modeling/methods/cc04_ucs_bts_metrics.md
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np

from .units import conversion_factor, unit_definition

METHOD_VERSION = "cc04-1.1"
UCS_FORMULA = "peak_nominal_stress = P / A0; A0 = pi * D^2 / 4; strain = d / H0"
BTS_FORMULA = "nominal_brazilian_stress = 2 * P / (pi * D * t)"

_POSITIVE_SIGN = "positive_is_compression"
_NEGATIVE_SIGN = "negative_is_compression"
_ACCEPTED_BTS_FAILURE = "splitting_along_loading_diameter"
_ACCEPTED_BTS_CONTACT = "diametral_line"
_BTS_CONTACT_UNKNOWN = {"unknown", "unspecified", "not_reported", "unreported"}


def _bts_contact_status(contact_geometry: str | None) -> tuple[str, str | None]:
    """Classify contact evidence: omitted / unknown / unsupported / confirmed."""
    if contact_geometry is None:
        return "NOT_DECLARED", "CONTACT_GEOMETRY_NOT_DECLARED"
    text = str(contact_geometry).strip()
    if not text:
        return "NOT_DECLARED", "CONTACT_GEOMETRY_NOT_DECLARED"
    if text.lower() in _BTS_CONTACT_UNKNOWN:
        return "UNKNOWN", "CONTACT_GEOMETRY_UNKNOWN"
    if text == _ACCEPTED_BTS_CONTACT:
        return "CONFIRMED_DIAMETRAL_LINE", None
    return "UNSUPPORTED", "UNSUPPORTED_LOADING_CONTACT"


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _resolve_sign(compression_sign: str | None) -> tuple[float | None, str | None]:
    if compression_sign == _POSITIVE_SIGN:
        return 1.0, None
    if compression_sign == _NEGATIVE_SIGN:
        return -1.0, None
    if not compression_sign:
        return None, "SIGN_CONVENTION_UNKNOWN"
    return None, "SIGN_CONVENTION_UNKNOWN"


def _convert(value: float, source_unit: str | None, target_unit: str) -> tuple[float | None, str | None]:
    if not source_unit:
        return None, "UNIT_MISSING"
    try:
        unit_definition(source_unit)
    except ValueError:
        return None, "UNIT_UNKNOWN"
    try:
        return value * conversion_factor(source_unit, target_unit), None
    except ValueError:
        return None, "UNIT_INCOMPATIBLE"


def _compression_series(
    frames: Sequence[Any],
    loads: Sequence[Any],
    *,
    compression_sign: str | None,
    paired_loads: Sequence[Any] | None,
) -> dict[str, Any]:
    """Validate each channel under one declared compression sign, then average.

    Each raw channel is sign-normalised first: under the declared convention a
    compressed channel must yield a non-negative compression magnitude.  Only
    after that per-channel check are dual-platen channels averaged as
    0.5 * (sign*load + sign*paired).  Raw channel readings are kept separate
    from the synthesized compression series; abs() is never used to hide a
    sign conflict.
    """
    n = len(frames)
    frames_list = list(frames)
    if n == 0:
        return {"status": "NOT_COMPUTED", "reason": "NO_RECORDS", "frames": [],
                "compression": None, "synthesized_source": None,
                "peak_index": None, "source_values": [],
                "paired_source_values": (list(paired_loads)
                                         if paired_loads is not None else None)}
    if len(loads) != n or (paired_loads is not None and len(paired_loads) != n):
        return {"status": "NOT_COMPUTED", "reason": "RECORD_LENGTH_MISMATCH",
                "frames": frames_list, "compression": None,
                "synthesized_source": None, "peak_index": None,
                "source_values": None,
                "paired_source_values": (list(paired_loads)
                                         if paired_loads is not None else None)}
    raw = [_finite(v) for v in loads]
    partner = ([_finite(v) for v in paired_loads]
               if paired_loads is not None else None)
    sign, sign_reason = _resolve_sign(compression_sign)
    if sign is None:
        return {"status": "NOT_COMPUTED", "reason": sign_reason,
                "frames": frames_list, "compression": None,
                "synthesized_source": None, "peak_index": None,
                "source_values": raw, "paired_source_values": partner}
    if any(v is None for v in raw) or (partner is not None and any(v is None for v in partner)):
        return {"status": "NOT_COMPUTED", "reason": "NON_FINITE_LOAD",
                "frames": frames_list, "compression": None,
                "synthesized_source": None, "peak_index": None,
                "source_values": raw, "paired_source_values": partner}
    signed_raw = [sign * v for v in raw]
    signed_partner = ([sign * v for v in partner]
                      if partner is not None else None)
    if (any(v < 0.0 for v in signed_raw)
            or (signed_partner is not None
                and any(v < 0.0 for v in signed_partner))):
        return {"status": "NOT_COMPUTED", "reason": "INVALID_COMPRESSION_SIGN",
                "frames": frames_list, "compression": None,
                "synthesized_source": None, "peak_index": None,
                "source_values": raw, "paired_source_values": partner}
    if signed_partner is not None:
        compression = [0.5 * (a + b)
                       for a, b in zip(signed_raw, signed_partner)]
    else:
        compression = list(signed_raw)
    peak_index = int(np.argmax(np.asarray(compression, dtype=np.float64)))
    return {"status": "COMPUTED", "reason": None, "frames": frames_list,
            "compression": compression, "synthesized_source": compression,
            "peak_index": peak_index, "source_values": raw,
            "paired_source_values": partner}


def _record(status: str, value: Any = None, unit: str | None = None,
            reason: str | None = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"status": status, "value": value, "unit": unit}
    if reason:
        out["reason"] = reason
    out.update(extra)
    return out


def _geometry(
    dimension: float | None,
    dimension_unit: str | None,
) -> tuple[float | None, str | None]:
    """Return (length in metres, reason) for a strictly positive dimension."""
    if dimension is None:
        return None, "INVALID_DIMENSION"
    number = _finite(dimension)
    if number is None or number <= 0.0:
        return None, "INVALID_DIMENSION"
    if not dimension_unit:
        return None, "DIMENSION_UNIT_MISSING"
    try:
        unit_definition(dimension_unit)
    except ValueError:
        return None, "DIMENSION_UNIT_UNKNOWN"
    if unit_definition(dimension_unit)["quantity"] != "length":
        return None, "INVALID_DIMENSION"
    return number * conversion_factor(dimension_unit, "m"), None


def _displacement_strain(
    frames: Sequence[Any],
    displacements: Sequence[Any] | None,
    displacement_unit: str | None,
    initial_height: float | None,
    height_unit: str | None,
) -> dict[str, Any]:
    """Engineering strain with zero at the first recorded frame, compression positive."""
    n = len(frames)
    if n == 0:
        return {"status": "NOT_COMPUTED", "reason": "NO_RECORDS",
                "strain": None, "displacement_m": []}
    if displacements is None or len(displacements) != n:
        return {"status": "NOT_COMPUTED", "reason": "MISSING_DISPLACEMENT",
                "strain": None, "displacement_m": None}
    disp_raw = [_finite(v) for v in displacements]
    if any(v is None for v in disp_raw):
        return {"status": "NOT_COMPUTED", "reason": "NON_FINITE_DISPLACEMENT",
                "strain": None, "displacement_m": None}
    if not displacement_unit:
        return {"status": "NOT_COMPUTED", "reason": "DISPLACEMENT_UNIT_MISSING",
                "strain": None, "displacement_m": None}
    disp_m = []
    for value in disp_raw:
        converted, reason = _convert(value, displacement_unit, "m")
        if converted is None:
            return {"status": "NOT_COMPUTED", "reason": reason,
                    "strain": None, "displacement_m": None}
        disp_m.append(converted)
    height_m, height_reason = _geometry(initial_height, height_unit)
    if height_m is None:
        return {"status": "NOT_COMPUTED",
                "reason": ("MISSING_INITIAL_HEIGHT" if initial_height is None
                           else height_reason),
                "strain": None, "displacement_m": disp_m}
    zero = disp_m[0]
    strain = [(value - zero) / height_m for value in disp_m]
    return {"status": "COMPUTED", "reason": None, "strain": strain,
            "displacement_m": disp_m, "zero_reference": "first_recorded_frame",
            "initial_height_m": height_m, "displacement_at_peak_m": None}


def _peak_load_record(load: dict[str, Any], load_unit: str | None
                      ) -> tuple[dict[str, Any], Any, int | None, float | None, dict[str, Any] | None]:
    """Build the peak record from the synthesized compression series only."""
    if load["status"] != "COMPUTED":
        return (_record("NOT_COMPUTED", None, "N", load["reason"],
                        source_value=None, source_unit=load_unit,
                        raw_channel_values=None,
                        synthesized_source_value=None), None, None, None, None)
    peak_index = load["peak_index"]
    frames_list = load["frames"]
    peak_frame = frames_list[peak_index]
    raw_peak = load["source_values"][peak_index]
    partner_values = load["paired_source_values"]
    partner_peak = (partner_values[peak_index]
                    if partner_values is not None else None)
    synth_peak = load["synthesized_source"][peak_index]
    peak_n, unit_reason = _convert(synth_peak, load_unit, "N")
    raw_channels = {"channel_1": raw_peak}
    if partner_values is not None:
        raw_channels["channel_2"] = partner_peak
    if peak_n is None:
        peak_load = _record(
            "NOT_COMPUTED", None, "N",
            "LOAD_UNIT_MISSING"
            if unit_reason in ("UNIT_MISSING", "UNIT_UNKNOWN") else unit_reason,
            source_value=raw_peak, source_unit=load_unit, frame=peak_frame,
            raw_channel_values=raw_channels,
            synthesized_source_value=synth_peak)
        return peak_load, peak_frame, peak_index, None, raw_channels
    peak_load = _record(
        "COMPUTED", peak_n, "N", source_value=raw_peak, source_unit=load_unit,
        frame=peak_frame, raw_channel_values=raw_channels,
        synthesized_source_value=synth_peak,
        conversion_factor_to_N=(peak_n / synth_peak) if synth_peak else None)
    return peak_load, peak_frame, peak_index, peak_n, raw_channels


def compute_ucs_metrics(
    frames: Sequence[Any],
    loads: Sequence[Any],
    *,
    load_unit: str | None,
    compression_sign: str | None,
    diameter: float | None,
    diameter_unit: str | None = "mm",
    displacements: Sequence[Any] | None = None,
    displacement_unit: str | None = "mm",
    initial_height: float | None = None,
    height_unit: str | None = "mm",
    paired_loads: Sequence[Any] | None = None,
    fit_interval: tuple[float, float] = (0.10, 0.50),
    min_fit_points: int = 3,
    failure_evidence: str | None = None,
) -> dict[str, Any]:
    """Compute nominal UCS peak indices and a declared-interval modulus."""
    frames_list = list(frames)
    n = len(frames_list)
    load = _compression_series(
        frames_list, loads, compression_sign=compression_sign,
        paired_loads=paired_loads)
    missing: list[str] = []
    reasons: dict[str, str | None] = {}

    # ---- peak load / frame (from the synthesized compression series) ----
    peak_load, peak_frame, peak_index, _peak_n, peak_raw_channels = \
        _peak_load_record(load, load_unit)
    if load["status"] != "COMPUTED":
        compression = None
        reasons["peak_load"] = load["reason"]
        reasons["peak_frame"] = load["reason"]
        missing.append("compression_load")
    else:
        compression = load["compression"]
        if peak_load["status"] != "COMPUTED":
            reasons["peak_load"] = peak_load["reason"]
            missing.append("load_unit")
        else:
            reasons["peak_load"] = None
        reasons["peak_frame"] = None

    # ---- initial area ----
    diameter_m, diameter_reason = _geometry(diameter, diameter_unit)
    if diameter_m is None:
        area = _record("NOT_COMPUTED", None, "m^2", diameter_reason)
        area_m2 = None
        reasons["initial_area"] = diameter_reason
        missing.append("initial_diameter")
    else:
        area_m2 = math.pi * diameter_m * diameter_m / 4.0
        area = _record("COMPUTED", area_m2, "m^2",
                       diameter_m=diameter_m,
                       formula="pi * D^2 / 4")
        reasons["initial_area"] = None

    # ---- peak nominal stress ----
    if peak_load["status"] == "COMPUTED" and area_m2 is not None:
        peak_stress = peak_load["value"] / area_m2
        nominal = _record("COMPUTED", peak_stress, "Pa", mpa=peak_stress / 1.0e6,
                          formula="P / A0", peak_frame=peak_frame,
                          basis="nominal_peak_stress_compression_positive",
                          failure_evidence=failure_evidence,
                          interpretation=(
                              "NOMINAL_PEAK_STRESS_ONLY"
                              if not failure_evidence else
                              "NOMINAL_PEAK_STRESS_WITH_DECLARED_EVIDENCE"))
        reasons["peak_nominal_stress"] = None
    else:
        reason = (reasons.get("peak_load") if peak_load["status"] != "COMPUTED"
                  else diameter_reason)
        nominal = _record("NOT_COMPUTED", None, "Pa", reason,
                          formula="P / A0", peak_frame=peak_frame)
        reasons["peak_nominal_stress"] = reason

    # ---- displacement at peak / strain ----
    strain_info = _displacement_strain(
        frames_list, displacements, displacement_unit, initial_height,
        height_unit)
    displacement_at_peak = None
    if strain_info.get("displacement_m") is not None and peak_frame is not None:
        displacement_at_peak = strain_info["displacement_m"][peak_index]
    compression_n = None
    if load["status"] == "COMPUTED" and load_unit:
        try:
            factor = conversion_factor(load_unit, "N")
        except ValueError:
            factor = None
        if factor is not None:
            compression_n = [value * factor for value in load["compression"]]
    if strain_info["status"] == "COMPUTED" and peak_frame is not None:
        peak_strain = strain_info["strain"][peak_index]
        peak_strain_rec = _record("COMPUTED", peak_strain, "1",
                                  frame=peak_frame, formula="(d - d0) / H0")
        reasons["peak_strain"] = None
        strain = strain_info["strain"]
    else:
        reason = strain_info["reason"]
        if strain_info["status"] == "COMPUTED" and peak_frame is None:
            reason = reasons.get("peak_frame") or "PEAK_UNAVAILABLE"
        strain = None
        peak_strain_rec = _record("NOT_COMPUTED", None, "1", reason)
        reasons["peak_strain"] = reason

    # ---- interval modulus ----
    fit_bounds: list[float] | None = None
    fit_problem: str | None = None
    if fit_interval is None:
        fit_problem = "FIT_INTERVAL_MISSING"
    else:
        try:
            low, high = float(fit_interval[0]), float(fit_interval[1])
            if (math.isfinite(low) and math.isfinite(high)
                    and 0.0 < low < high <= 1.0):
                fit_bounds = [low, high]
            else:
                fit_problem = "INVALID_FIT_INTERVAL"
        except (TypeError, ValueError, IndexError, KeyError):
            fit_problem = "INVALID_FIT_INTERVAL"
    stress_series = None
    if strain is not None and nominal["status"] == "COMPUTED":
        stress_series = [value / area_m2 for value in compression_n]
        peak_value = nominal["value"]
        if not math.isfinite(peak_value) or peak_value <= 0.0:
            modulus = _record("NOT_COMPUTED", None, "Pa", "ZERO_PEAK_STRESS",
                              fit_interval=fit_bounds)
            reasons["modulus"] = "ZERO_PEAK_STRESS"
        elif fit_problem:
            modulus = _record("NOT_COMPUTED", None, "Pa", fit_problem,
                              fit_interval=fit_bounds)
            reasons["modulus"] = fit_problem
        else:
            low, high = fit_bounds
            idx = []
            # closed interval [low, high] of peak stress; a 1e-12 relative
            # floating-point epsilon keeps exact boundary points inclusive
            # after unit conversions (the interval itself is not widened)
            eps = 1.0e-12 * peak_value
            low_bound = low * peak_value - eps
            high_bound = high * peak_value + eps
            for i in range(load["peak_index"] + 1):
                s = stress_series[i]
                if (math.isfinite(strain[i]) and low_bound <= s
                        <= high_bound):
                    idx.append(i)
            distinct = len({round(strain[i], 15) for i in idx})
            if len(idx) < int(min_fit_points) or distinct < 2:
                modulus = _record(
                    "NOT_COMPUTED", None, "Pa", "INSUFFICIENT_FIT_POINTS",
                    fit_points=len(idx), fit_interval=[low, high],
                    min_fit_points=int(min_fit_points),
                    fit_frames=[frames_list[i] for i in idx])
                reasons["modulus"] = "INSUFFICIENT_FIT_POINTS"
            else:
                slope = float(np.polyfit(
                    np.asarray([strain[i] for i in idx], dtype=np.float64),
                    np.asarray([stress_series[i] for i in idx],
                               dtype=np.float64), 1)[0])
                modulus = _record(
                    "COMPUTED", slope, "Pa",
                    formula=("least-squares slope of nominal stress over "
                             "engineering strain in declared interval"),
                    method="LEAST_SQUARES_DECLARED_INTERVAL",
                    fit_points=len(idx), fit_interval=[low, high],
                    fit_frames=[frames_list[i] for i in idx],
                    fit_strain=[strain[i] for i in idx],
                    fit_stress_pa=[stress_series[i] for i in idx],
                    no_fallback=True)
                reasons["modulus"] = None
    else:
        if strain is None:
            reason = reasons.get("peak_strain") or strain_info["reason"]
        else:
            reason = reasons.get("peak_nominal_stress") or "PEAK_UNAVAILABLE"
        modulus = _record("NOT_COMPUTED", None, "Pa", reason,
                          fit_interval=fit_bounds)
        reasons["modulus"] = reason

    return {
        "metric_family": "UCS",
        "method_version": METHOD_VERSION,
        "formula": UCS_FORMULA,
        "n_records": n,
        "conventions": {
            "compression_positive": True,
            "compression_sign": compression_sign,
            "force_source": ("single_axial_load_cell" if paired_loads is None
                             else "mean_of_two_platen_channels"),
            "stress_basis": "nominal engineering stress P/A0 using initial area",
            "area_basis": "initial cross-section pi*D^2/4 (undeformed)",
            "strain_zero": "first recorded frame displacement",
            "strain_basis": "(d - d0)/H0, compression positive",
            "modulus_interval_of_peak": fit_bounds,
            "modulus_fallback": "none (modulus is NOT_COMPUTED when < min points)",
        },
        "status": {
            "peak_load": peak_load["status"],
            "peak_nominal_stress": nominal["status"],
            "peak_strain": peak_strain_rec["status"],
            "modulus": modulus["status"],
        },
        "reasons": reasons,
        "values": {
            "peak_frame": peak_frame,
            "peak_load_N": peak_load["value"],
            "peak_load_source_value": peak_load.get("source_value"),
            "peak_load_source_unit": load_unit,
            "peak_load_raw_channel_values": peak_raw_channels,
            "peak_load_synthesized_source_value":
                peak_load.get("synthesized_source_value"),
            "peak_displacement_m": displacement_at_peak,
            "initial_area_m2": area_m2,
            "peak_nominal_stress_pa": nominal["value"],
            "peak_strain": peak_strain_rec["value"],
            "modulus_pa": modulus["value"],
        },
        "records": {
            "peak_load": peak_load,
            "peak_frame": _record("COMPUTED" if peak_frame is not None
                                  else "NOT_COMPUTED", peak_frame, None,
                                  reasons.get("peak_frame")),
            "initial_area": area,
            "peak_nominal_stress": nominal,
            "peak_strain": peak_strain_rec,
            "modulus": modulus,
        },
        "series": {
            "frames": frames_list,
            "compression_load_N": compression_n,
            "raw_channel_1_source": load.get("source_values"),
            "raw_channel_2_source": load.get("paired_source_values"),
            "synthesized_compression_source": load.get("synthesized_source"),
            "strain": strain,
            "nominal_stress_pa": stress_series,
        },
        "missing_inputs": sorted(set(missing)),
        "failure_evidence": failure_evidence,
        "synthetic_scope_note": ("Nominal index formulas only; synthetic or "
                                 "declared-input results do not establish "
                                 "real material strength."),
    }


def compute_bts_metrics(
    frames: Sequence[Any],
    loads: Sequence[Any],
    *,
    load_unit: str | None,
    compression_sign: str | None,
    diameter: float | None,
    diameter_unit: str | None = "mm",
    thickness: float | None,
    thickness_unit: str | None = "mm",
    paired_loads: Sequence[Any] | None = None,
    contact_geometry: str | None = None,
    failure_evidence: str | None = None,
) -> dict[str, Any]:
    """Brazilian-disc nominal tensile stress and evidence-gated splitting strength."""
    frames_list = list(frames)
    n = len(frames_list)
    load = _compression_series(
        frames_list, loads, compression_sign=compression_sign,
        paired_loads=paired_loads)
    reasons: dict[str, str | None] = {}
    missing: list[str] = []

    # peak load from the synthesized compression-positive series
    peak_load, peak_frame, peak_index, _peak_n, peak_raw_channels = \
        _peak_load_record(load, load_unit)
    if load["status"] != "COMPUTED":
        reasons["peak_load"] = load["reason"]
        reasons["peak_frame"] = load["reason"]
        missing.append("compression_load")
    else:
        if peak_load["status"] != "COMPUTED":
            reasons["peak_load"] = peak_load["reason"]
            missing.append("load_unit")
        else:
            reasons["peak_load"] = None
        reasons["peak_frame"] = None

    diameter_m, diameter_reason = _geometry(diameter, diameter_unit)
    thickness_m, thickness_reason = _geometry(thickness, thickness_unit)
    geometry_reason = diameter_reason or thickness_reason
    if diameter_m is None:
        missing.append("diameter")
    if thickness_m is None:
        missing.append("thickness")

    contact_status, contact_reason = _bts_contact_status(contact_geometry)

    nominal_reason = None
    if contact_reason:
        nominal_reason = contact_reason
    elif peak_load["status"] != "COMPUTED":
        nominal_reason = reasons.get("peak_load")
    elif geometry_reason:
        nominal_reason = geometry_reason
    if nominal_reason:
        nominal = _record("NOT_COMPUTED", None, "Pa", nominal_reason,
                          formula=BTS_FORMULA)
        reasons["nominal_brazilian_stress"] = nominal_reason
    else:
        value = 2.0 * peak_load["value"] / (
            math.pi * diameter_m * thickness_m)
        nominal = _record(
            "COMPUTED", value, "Pa", mpa=value / 1.0e6,
            formula=BTS_FORMULA, peak_frame=peak_frame,
            basis="nominal Brazilian disc conversion (diametral line load)")
        reasons["nominal_brazilian_stress"] = None

    # evidence-gated splitting strength
    if nominal["status"] != "COMPUTED":
        strength = _record("NOT_COMPUTED", None, "Pa",
                           reasons["nominal_brazilian_stress"],
                           evidence_status="NOT_EVALUATED")
        reasons["brazilian_splitting_strength"] = \
            reasons["nominal_brazilian_stress"]
        strength_status = "NOT_EVALUATED"
    elif failure_evidence != _ACCEPTED_BTS_FAILURE:
        strength = _record(
            "NOT_COMPUTED", None, "Pa", "INSUFFICIENT_FAILURE_EVIDENCE",
            evidence_status="INSUFFICIENT_FAILURE_EVIDENCE",
            failure_evidence=failure_evidence,
            nominal_value_pa=nominal["value"])
        reasons["brazilian_splitting_strength"] = \
            "INSUFFICIENT_FAILURE_EVIDENCE"
        strength_status = "INSUFFICIENT_FAILURE_EVIDENCE"
    else:
        strength = _record(
            "COMPUTED", nominal["value"], "Pa",
            evidence_status="ACCEPTED_WITH_FAILURE_EVIDENCE",
            failure_evidence=failure_evidence,
            contact_geometry=contact_geometry)
        reasons["brazilian_splitting_strength"] = None
        strength_status = "ACCEPTED_WITH_FAILURE_EVIDENCE"

    bts_compression_n = None
    if load["status"] == "COMPUTED" and load_unit:
        try:
            bts_factor = conversion_factor(load_unit, "N")
        except ValueError:
            bts_factor = None
        if bts_factor is not None:
            bts_compression_n = [value * bts_factor
                                 for value in load["compression"]]

    return {
        "metric_family": "BTS",
        "method_version": METHOD_VERSION,
        "formula": BTS_FORMULA,
        "n_records": n,
        "conventions": {
            "compression_positive": True,
            "compression_sign": compression_sign,
            "load_definition": "peak diametral compressive load P",
            "loading_contact": contact_geometry,
            "contact_status": contact_status,
            "accepted_loading_contact": _ACCEPTED_BTS_CONTACT,
            "failure_evidence_accepted": _ACCEPTED_BTS_FAILURE,
            "assumptions": [
                "homogeneous, isotropic, linear-elastic disc",
                "diametral line loading between rigid platens",
                "splitting failure along the loaded diameter",
                "local contact stresses ignored",
            ],
            "ucs_area_conversion_used": False,
        },
        "status": {
            "peak_load": peak_load["status"],
            "nominal_brazilian_stress": nominal["status"],
            "brazilian_splitting_strength": strength["status"],
        },
        "reasons": reasons,
        "values": {
            "peak_frame": peak_frame,
            "peak_load_N": peak_load["value"],
            "peak_load_source_value": peak_load.get("source_value"),
            "peak_load_source_unit": load_unit,
            "peak_load_raw_channel_values": peak_raw_channels,
            "peak_load_synthesized_source_value":
                peak_load.get("synthesized_source_value"),
            "contact_status": contact_status,
            "diameter_m": diameter_m,
            "thickness_m": thickness_m,
            "nominal_brazilian_stress_pa": nominal["value"],
            "brazilian_splitting_strength_pa": strength["value"],
            "strength_evidence_status": strength_status,
        },
        "records": {
            "peak_load": peak_load,
            "peak_frame": _record("COMPUTED" if peak_frame is not None
                                  else "NOT_COMPUTED", peak_frame, None,
                                  reasons.get("peak_frame")),
            "nominal_brazilian_stress": nominal,
            "brazilian_splitting_strength": strength,
        },
        "series": {
            "frames": frames_list,
            "compression_load_N": bts_compression_n,
            "raw_channel_1_source": load.get("source_values"),
            "raw_channel_2_source": load.get("paired_source_values"),
            "synthesized_compression_source": load.get("synthesized_source"),
        },
        "missing_inputs": sorted(set(missing)),
        "failure_evidence": failure_evidence,
        "contact_geometry": contact_geometry,
        "contact_status": contact_status,
        "synthetic_scope_note": ("Nominal Brazilian-disc conversion and "
                                 "evidence-gated splitting strength; never "
                                 "establishes real material strength."),
    }


__all__ = ["compute_ucs_metrics", "compute_bts_metrics", "METHOD_VERSION"]
