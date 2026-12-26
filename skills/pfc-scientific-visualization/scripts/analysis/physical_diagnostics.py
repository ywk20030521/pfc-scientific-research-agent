"""CC05 offline physical-anomaly diagnostics (synthetic controls; no PFC run).

Five diagnostic classes:
  1. unit_conflict          explicit-unit reversible conversion vs self-
                            contradictory metadata
  2. reaction_mismatch      two platen reaction channels: timestamps, sampling
                            interval, direction/sign checked BEFORE physics;
                            misalignment suspends physical attribution
  3. pre_peak_inertia       pre-peak suspicion only, needs observed channel and
                            a declared criterion threshold; recommends a
                            same-initial-state lower-loading-rate control
  4. post_peak_fracture     post-peak sudden failure, kept separate from pre-
                            peak inertia
  5. missing_crack_events   missing bond-break/fracture events limit initiation
                            location; loading-end local anomaly needs event
                            locations + contact + geometry support

Every diagnosis carries associated frames/channels, observed value+unit,
criterion rule + threshold + source, supporting and opposing evidence,
competing explanations, suggested action (never auto-tuning) and an explicit
statement that it does not change run permits or evidence status.  A diagnosis
output is a *suggestion*; it never smooths or deletes raw records.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .units import conversion_factor, unit_definition

DIAGNOSTIC_VERSION = "cc05-1.3"
CLASSES = [
    "unit_conflict",
    "reaction_mismatch",
    "pre_peak_inertia",
    "post_peak_fracture",
    "missing_crack_events",
]
INDICATORS = [
    "peak_load",
    "peak_nominal_stress",
    "peak_strain",
    "peak_displacement",
    "modulus",
    "post_peak_response",
    "initiation_location",
    "crack_event_count",
]
DATA_FIRST_STATUSES = {"DATA_ISSUE_SUSPECTED"}
UNKNOWN_STATUSES = {"INSUFFICIENT_EVIDENCE", "INSUFFICIENT_CRITERION"}
_INERTIA_METRIC_QUANTITY = {"kinetic_energy_fraction": "dimensionless"}
_LOADING_END_LOCATIONS = {
    "loading_end", "top_loading_end", "bottom_loading_end",
    "upper_loading_end", "lower_loading_end", "top_end", "bottom_end",
    "upper_end", "lower_end", "top_platen", "bottom_platen",
}


def _is_loading_end_location(location: Any) -> bool:
    return _canonical_loading_end(location) is not None


def _canonical_loading_end(location: Any) -> str | None:
    """Explicit location labels only; no substring matching.

    Top/bottom labels map to their end so event and context must agree on the
    same end. Negated labels such as ``not_loading_end`` are not recognised.
    """
    if not isinstance(location, str):
        return None
    text = location.strip().lower()
    if not text:
        return None
    normalized = "_".join(text.replace("-", " ").split())
    if normalized in ("top_loading_end", "upper_loading_end", "top_end",
                      "upper_end", "top_platen"):
        return "top"
    if normalized in ("bottom_loading_end", "lower_loading_end", "bottom_end",
                      "lower_end", "bottom_platen"):
        return "bottom"
    if normalized == "loading_end":
        return "loading_end"
    return None


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _diag(diagnostic_class: str, status: str, code: str, *,
          frames: Sequence[Any] | None = None,
          channels: Sequence[str] | None = None,
          observed: Sequence[Mapping[str, Any]] | None = None,
          criterion: Mapping[str, Any] | None = None,
          supporting: Sequence[str] | None = None,
          opposing: Sequence[str] | None = None,
          competing: Sequence[str] | None = None,
          action: Mapping[str, Any] | None = None,
          extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    out = {
        "class": diagnostic_class,
        "status": status,
        "code": code,
        "data_issue_first": status in DATA_FIRST_STATUSES,
        "associated_frames": list(frames or []),
        "channels": list(channels or []),
        "observed": [dict(o) for o in (observed or [])],
        "criterion": dict(criterion or {"rule": None, "threshold": None,
                                        "source": None}),
        "supporting_evidence": list(supporting or []),
        "opposing_evidence": list(opposing or []),
        "competing_explanations": list(competing or []),
        "suggested_action": dict(action or {
            "operation": "none",
            "single_change": None,
            "expected_change": None,
            "requires_new_run": False,
            "auto_tuning": False,
        }),
        "does_not_change_permit_or_evidence_status": True,
        "raw_records_preserved": True,
    }
    if extra:
        out.update(dict(extra))
    return out


def _unknown_action(why: str) -> dict[str, Any]:
    return {
        "operation": "collect_missing_input_or_criterion",
        "single_change": None,
        "expected_change": why,
        "requires_new_run": False,
        "auto_tuning": False,
    }


def _new_run_action(operation: str, single_change: str,
                    expected_change: str) -> dict[str, Any]:
    return {
        "operation": operation,
        "single_change": single_change,
        "expected_change": expected_change,
        "requires_new_run": True,
        "requires_separate_operation_permit": True,
        "auto_tuning": False,
    }


# ---------------------------------------------------------------------------
# class 1: unit conflict
# ---------------------------------------------------------------------------

def diagnose_unit_conflict(data: Mapping[str, Any]) -> dict[str, Any]:
    channels = list(data.get("channels", []))
    comparisons = list(data.get("comparisons", []))
    issues: list[dict[str, Any]] = []
    observed: list[dict[str, Any]] = []
    affected: set[str] = set()
    names: list[str] = []
    for ch in channels:
        name = str(ch.get("name", "channel"))
        names.append(name)
        before = len(issues)
        col_unit = ch.get("column_unit")
        meta_unit = ch.get("metadata_unit")
        quantity = ch.get("quantity")
        observed.append({"channel": name, "column_unit": col_unit,
                         "metadata_unit": meta_unit, "unit": col_unit})
        if not col_unit and not meta_unit:
            issues.append({"code": "UNIT_MISSING", "channel": name,
                           "detail": "no unit in column name or metadata"})
        elif col_unit and meta_unit and col_unit != meta_unit:
            try:
                conversion_factor(col_unit, meta_unit)
                compatible = True
            except ValueError:
                compatible = False
            issues.append({
                "code": ("UNIT_METADATA_CONTRADICTION" if compatible
                         else "UNIT_DIMENSION_CONFLICT"),
                "channel": name,
                "detail": "column_unit=%s metadata_unit=%s" % (col_unit, meta_unit),
            })
        elif col_unit and meta_unit and col_unit == meta_unit:
            try:
                unit_definition(col_unit)
            except ValueError:
                issues.append({"code": "UNIT_UNKNOWN", "channel": name,
                               "detail": str(col_unit)})
        if len(issues) > before:
            q = quantity or ch.get("quantity")
            if q == "force":
                affected |= {"peak_load", "peak_nominal_stress", "modulus"}
            elif q == "length":
                affected |= {"peak_nominal_stress", "modulus"}
            elif q == "displacement":
                affected |= {"peak_strain", "modulus"}
    for comp in comparisons:
        name = str(comp.get("name", "comparison"))
        names.append(name)
        before = len(issues)
        a_unit, b_unit = comp.get("a_unit"), comp.get("b_unit")
        a_values = [_finite(v) for v in comp.get("a_values", [])]
        b_values = [_finite(v) for v in comp.get("b_values", [])]
        observed.append({"channel": name, "a_unit": a_unit, "b_unit": b_unit,
                         "n_points": len(a_values)})
        if not a_unit or not b_unit:
            issues.append({"code": "UNIT_MISSING", "channel": name,
                           "detail": "comparison side lacks unit"})
        else:
            try:
                factor = conversion_factor(a_unit, b_unit)
            except ValueError as exc:
                issues.append({"code": "UNIT_DIMENSION_CONFLICT",
                               "channel": name, "detail": str(exc)})
            else:
                if len(a_values) != len(b_values) or not a_values or any(
                        v is None for v in a_values + b_values):
                    issues.append({"code": "UNIT_COMPARISON_INPUT_INVALID",
                                   "channel": name,
                                   "detail": "length mismatch or non-finite values"})
                else:
                    worst = 0.0
                    for a, b in zip(a_values, b_values):
                        expected = a * factor
                        denom = max(abs(expected), abs(b), 1.0e-12)
                        worst = max(worst, abs(expected - b) / denom)
                    if worst > 1.0e-9:
                        issues.append({
                            "code": "UNIT_SCALE_MISMATCH", "channel": name,
                            "detail": "reversible conversion differs: max_rel=%.3e"
                                      % worst})
        if len(issues) > before:
            q = comp.get("quantity")
            if q == "force":
                affected |= {"peak_load", "peak_nominal_stress", "modulus"}
            elif q == "length":
                affected |= {"peak_nominal_stress", "modulus"}
            elif q == "displacement":
                affected |= {"peak_strain", "modulus"}
    if issues:
        diag = _diag(
            "unit_conflict", "DATA_ISSUE_SUSPECTED",
            issues[0]["code"], channels=names, observed=observed,
            criterion={"rule": ("explicit units must convert reversibly and "
                                "column/metadata unit declarations must agree"),
                       "threshold": "relative tolerance 1e-9",
                       "source": "analysis.units conversion_factor"},
            supporting=["reported issues: %s" % issues],
            opposing=["explicit reversible unit conversion alone is not an anomaly"],
            competing=["metadata transcription error vs wrong column header"],
            action={
                "operation": "fix_unit_metadata_before_physical_attribution",
                "single_change": "correct the contradicted unit declaration",
                "expected_change": "all conversions become reversible; no "
                                   "stress/strain recomputation ambiguity",
                "requires_new_run": False,
                "auto_tuning": False,
            },
            extra={"issues": issues,
                   "reversible_conversion_only_is_not_anomaly": True})
    else:
        diag = _diag(
            "unit_conflict", "NO_ANOMALY_DETECTED", "UNITS_CONSISTENT",
            channels=names, observed=observed,
            criterion={"rule": ("explicit units convert reversibly and "
                                "column/metadata agree"),
                       "threshold": "relative tolerance 1e-9",
                       "source": "analysis.units conversion_factor"},
            supporting=["all declared units consistent or reversibly equivalent"],
            extra={"reversible_conversion_only_is_not_anomaly": True})
    diag["affected_indicators"] = sorted(affected)
    diag["unaffected_indicators"] = sorted(set(INDICATORS) - affected)
    return diag


# ---------------------------------------------------------------------------
# class 2: two-end reaction consistency
# ---------------------------------------------------------------------------

def diagnose_reaction_mismatch(data: Mapping[str, Any]) -> dict[str, Any]:
    top = data.get("top_force")
    bottom = data.get("bottom_force")
    channels = ["top_force", "bottom_force"]

    def early(status: str, code: str, supporting: list[str], *,
              frames: Sequence[Any] | None = None,
              observed: Sequence[Mapping[str, Any]] | None = None,
              criterion: Mapping[str, Any] | None = None,
              competing: Sequence[str] | None = None,
              action_text: str = "collect/repair required two-end evidence",
              empty_limited: bool = False) -> dict[str, Any]:
        diag = _diag(
            "reaction_mismatch", status, code, frames=frames,
            channels=channels, observed=observed, criterion=criterion,
            supporting=supporting, competing=competing,
            action=_unknown_action(action_text),
            extra={"physical_attribution_allowed": False})
        if empty_limited:
            diag["affected_indicators"] = []
            diag["unaffected_indicators"] = list(INDICATORS)
            diag["limited_indicators"] = ["peak_load", "peak_nominal_stress",
                                          "modulus"]
        else:
            diag["affected_indicators"] = ["modulus", "peak_load",
                                           "peak_nominal_stress"]
            diag["unaffected_indicators"] = sorted(
                set(INDICATORS) - set(diag["affected_indicators"]))
        return diag

    if top is None or bottom is None or not top or not bottom:
        return early(
            "DATA_ISSUE_SUSPECTED", "MISSING_CHANNEL",
            ["one or both platen reaction channels missing/empty"],
            competing=["channel not captured vs failed export"],
            action_text="capture both platen reaction channels")

    frames_top = data.get("frames_top")
    frames_bottom = data.get("frames_bottom")
    timestamps_top = data.get("timestamps_top")
    timestamps_bottom = data.get("timestamps_bottom")
    top_unit = data.get("top_unit")
    bottom_unit = data.get("bottom_unit")
    tolerance = data.get("tolerance")
    tol_map = tolerance if isinstance(tolerance, Mapping) else {}
    sign_convention = data.get("sign_convention")
    axis_top = data.get("axis_top", data.get("direction_top"))
    axis_bottom = data.get("axis_bottom", data.get("direction_bottom"))
    observed = [{"channel": "top_force", "n": len(top), "unit": top_unit},
                {"channel": "bottom_force", "n": len(bottom),
                 "unit": bottom_unit}]

    if ((frames_top is None) != (frames_bottom is None)):
        return early(
            "INSUFFICIENT_EVIDENCE", "PAIRING_KEY_UNAVAILABLE",
            ["frame sequence present for only one end"],
            action_text="provide matching frame indices for both ends",
            empty_limited=True)
    if ((timestamps_top is None) != (timestamps_bottom is None)):
        return early(
            "INSUFFICIENT_EVIDENCE", "TIMESTAMP_UNAVAILABLE",
            ["timestamp sequence present for only one end"],
            criterion={"rule": "check timestamps/sampling before physics",
                       "threshold": None, "source": None},
            action_text="provide matching per-frame timestamps for both ends",
            empty_limited=True)
    if frames_top is None and timestamps_top is None:
        return early(
            "INSUFFICIENT_EVIDENCE", "TIMESTAMP_UNAVAILABLE",
            ["timestamps or frame indices unavailable for both ends"],
            criterion={"rule": "check timestamps/sampling before physics",
                       "threshold": None, "source": None},
            action_text="provide per-frame timestamps or frame indices",
            empty_limited=True)

    def _validate_series(seq: Any, expected_len: int, label: str
                         ) -> tuple[list[float] | None, dict[str, Any] | None]:
        if not isinstance(seq, (list, tuple)):
            return None, early(
                "DATA_ISSUE_SUSPECTED",
                ("INVALID_FRAME_SEQUENCE" if label == "frame"
                 else "INVALID_TIMESTAMP_SEQUENCE"),
                ["%s sequence is not a list/tuple" % label],
                observed=observed,
                criterion={"rule": "finite ordered %s sequence required" % label,
                           "threshold": None,
                           "source": "raw record structure"},
                action_text="repair pairing key sequence")
        if len(seq) != expected_len:
            return None, early(
                "DATA_ISSUE_SUSPECTED", "RECORD_LENGTH_MISMATCH",
                ["%s sequence length %d != %d" % (label, len(seq), expected_len)],
                observed=observed,
                criterion={"rule": "channel/frame length equality",
                           "threshold": None, "source": "raw record structure"},
                competing=["export truncation vs clock drift"],
                action_text="reconcile raw record lengths")
        values: list[float] = []
        for i, item in enumerate(seq):
            number = _finite(item)
            if number is None:
                return None, early(
                    "DATA_ISSUE_SUSPECTED",
                    ("INVALID_FRAME_SEQUENCE" if label == "frame"
                     else "INVALID_TIMESTAMP_SEQUENCE"),
                    ["%s[%d]=%r is missing/non-finite" % (label, i, item)],
                    frames=[i], observed=observed,
                    criterion={"rule": "every %s entry must be finite" % label,
                               "threshold": None,
                               "source": "raw record structure"},
                    action_text="repair pairing key sequence without deletion")
            values.append(number)
        for i in range(1, len(values)):
            if not (values[i] > values[i - 1]):
                return None, early(
                    "DATA_ISSUE_SUSPECTED",
                    ("FRAME_ORDER_INVALID" if label == "frame"
                     else "TIMESTAMP_ORDER_INVALID"),
                    ["%s[%d]=%r does not increase after %s[%d]=%r"
                     % (label, i, values[i], label, i - 1, values[i - 1])],
                    frames=[i], observed=observed,
                    criterion={"rule": "%s sequence must strictly increase" % label,
                               "threshold": None,
                               "source": "raw record structure"},
                    action_text="repair time/frame order before comparison")
        return values, None

    def _intervals(values: list[float]) -> list[float]:
        return [values[i] - values[i - 1] for i in range(1, len(values))]

    frames_t = frames_b = ts_t = ts_b = None
    if frames_top is not None:
        frames_t, error = _validate_series(frames_top, len(top), "frame")
        if error is not None:
            return error
        frames_b, error = _validate_series(frames_bottom, len(bottom), "frame")
        if error is not None:
            return error
    if timestamps_top is not None:
        ts_t, error = _validate_series(timestamps_top, len(top), "timestamp")
        if error is not None:
            return error
        ts_b, error = _validate_series(timestamps_bottom, len(bottom),
                                       "timestamp")
        if error is not None:
            return error
    if frames_t is None and ts_t is None:
        return early(
            "INSUFFICIENT_EVIDENCE", "NO_VALID_PAIRING_KEYS",
            ["no valid frame or timestamp pairing key sequence"],
            observed=observed, action_text="provide valid frame/timestamp keys",
            empty_limited=True)

    def _aligned(a: list[float], b: list[float]) -> bool:
        return len(a) == len(b) and all(
            abs(x - y) <= 1.0e-9 for x, y in zip(a, b))

    misaligned_frames: list[Any] = []
    if frames_t is not None and not _aligned(frames_t, frames_b):
        misaligned_frames = [i for i, (a, b) in enumerate(zip(frames_t, frames_b))
                             if abs(a - b) > 1.0e-9]
    misaligned_times: list[Any] = []
    if ts_t is not None and not _aligned(ts_t, ts_b):
        misaligned_times = [i for i, (a, b) in enumerate(zip(ts_t, ts_b))
                            if abs(a - b) > 1.0e-9]
    if misaligned_frames or misaligned_times:
        return early(
            "DATA_ISSUE_SUSPECTED", "TIMESTAMP_MISALIGNED",
            ["top/bottom frame or timestamp sequences differ"],
            frames=sorted(set(misaligned_frames + misaligned_times)),
            observed=observed,
            criterion={"rule": ("two-end frame numbers and timestamps must "
                                "align before any physical attribution"),
                       "threshold": "abs(dt) <= 1e-9",
                       "source": "task-card two-end alignment precondition"},
            competing=["clock offset vs export row shift"],
            action_text="repair time alignment; physical attribution suspended")

    def _regular(intervals: list[float]) -> bool:
        if not intervals:
            return False
        ref = intervals[0]
        if ref <= 0.0:
            return False
        return all(abs(dt - ref) <= 1.0e-9 * max(abs(ref), 1.0)
                   for dt in intervals)

    frame_intervals = _intervals(frames_t) if frames_t is not None else None
    time_intervals = _intervals(ts_t) if ts_t is not None else None
    if frame_intervals is not None and len(frames_t) > 1:
        if not _regular(frame_intervals) or not _regular(
                _intervals(frames_b)):
            return early(
                "DATA_ISSUE_SUSPECTED", "IRREGULAR_SAMPLING_INTERVAL",
                ["frame sequence is not a regular sampling grid"],
                observed=observed,
                criterion={"rule": "frame grid must have a finite positive "
                                   "constant sampling interval",
                           "threshold": "relative 1e-9",
                           "source": "task-card sampling check"},
                action_text="repair frame sampling grid before comparison")
    if time_intervals is not None and len(ts_t) > 1:
        if not _regular(time_intervals) or not _regular(_intervals(ts_b)):
            return early(
                "DATA_ISSUE_SUSPECTED", "IRREGULAR_SAMPLING_INTERVAL",
                ["timestamp sequence is not a regular sampling grid"],
                observed=observed,
                criterion={"rule": "timestamps must have a finite positive "
                                   "constant sampling interval",
                           "threshold": "relative 1e-9",
                           "source": "task-card sampling check"},
                action_text="repair timestamp sampling grid before comparison")

    raw_dt_top = data.get("sampling_interval_top")
    raw_dt_bottom = data.get("sampling_interval_bottom")
    dt_top = _finite(raw_dt_top) if raw_dt_top is not None else None
    dt_bottom = (_finite(raw_dt_bottom)
                 if raw_dt_bottom is not None else None)
    if ((raw_dt_top is not None and dt_top is None)
            or (raw_dt_bottom is not None and dt_bottom is None)
            or (dt_top is not None and dt_top <= 0.0)
            or (dt_bottom is not None and dt_bottom <= 0.0)):
        return early(
            "DATA_ISSUE_SUSPECTED", "INVALID_SAMPLING_INTERVAL",
            ["sampling intervals must be finite positive values: "
             "dt_top=%r dt_bottom=%r" % (raw_dt_top, raw_dt_bottom)],
            observed=observed,
            criterion={"rule": "sampling intervals must be finite and > 0",
                       "threshold": None,
                       "source": "task-card sampling check"},
            action_text="repair sampling interval metadata before comparison")
    computed_time_dt = time_intervals[0] if time_intervals else None
    computed_frame_dt = frame_intervals[0] if frame_intervals else None
    if dt_top is None:
        dt_top = (computed_time_dt if computed_time_dt is not None
                  else computed_frame_dt)
    if dt_bottom is None:
        dt_bottom = (computed_time_dt if computed_time_dt is not None
                     else computed_frame_dt)
    if dt_top is None or dt_bottom is None:
        return early(
            "DATA_ISSUE_SUSPECTED", "INVALID_SAMPLING_INTERVAL",
            ["sampling interval could not be established for both ends"],
            observed=observed,
            criterion={"rule": "sampling intervals must be finite and > 0",
                       "threshold": None,
                       "source": "task-card sampling check"},
            action_text="provide sampling intervals or a regular time grid")
    if (abs(dt_top - dt_bottom) / max(abs(dt_top), 1.0e-12)
            > 1.0e-9
            or (computed_time_dt is not None and (
                abs(dt_top - computed_time_dt)
                / max(abs(computed_time_dt), 1.0e-12) > 1.0e-9
                or abs(dt_bottom - computed_time_dt)
                / max(abs(computed_time_dt), 1.0e-12) > 1.0e-9))):
        return early(
            "DATA_ISSUE_SUSPECTED", "SAMPLING_FREQUENCY_MISMATCH",
            ["dt_top=%r dt_bottom=%r computed_time_dt=%r"
             % (dt_top, dt_bottom, computed_time_dt)],
            observed=observed + [
                {"channel": "top_dt", "value": dt_top, "unit": "s"},
                {"channel": "bottom_dt", "value": dt_bottom, "unit": "s"}],
            criterion={"rule": "sampling intervals must match",
                       "threshold": "relative 1e-9",
                       "source": "task-card sampling check"},
            action_text=("resample only after verifying clocks; physical "
                         "attribution suspended"))

    def _norm_text(value: Any) -> str:
        return value.strip().lower() if isinstance(value, str) else ""

    sign_text = _norm_text(sign_convention)
    axis_top_text = _norm_text(axis_top)
    axis_bottom_text = _norm_text(axis_bottom)
    if (not sign_text or not axis_top_text or not axis_bottom_text
            or axis_top_text != axis_bottom_text):
        return early(
            "DATA_ISSUE_SUSPECTED", "SIGN_OR_DIRECTION_CONFLICT",
            ["sign_convention=%r axis_top=%r axis_bottom=%r"
             % (sign_convention, axis_top, axis_bottom)],
            observed=observed,
            criterion={"rule": ("direction/sign convention and both axes "
                                "must be declared and agree"),
                       "threshold": None, "source": "task-card sign check"},
            action_text="declare sign and axis for both ends")

    top_unit_text = top_unit.strip() if isinstance(top_unit, str) else ""
    bottom_unit_text = (bottom_unit.strip()
                        if isinstance(bottom_unit, str) else "")
    if not top_unit_text or not bottom_unit_text:
        return early(
            "DATA_ISSUE_SUSPECTED", "UNIT_MISSING",
            ["top_unit=%r bottom_unit=%r; units must be explicit"
             % (top_unit, bottom_unit)],
            observed=observed,
            criterion={"rule": "explicit force units required for both ends",
                       "threshold": None, "source": "raw record metadata"},
            action_text="provide explicit force units for both ends")
    try:
        ft = conversion_factor(top_unit_text, "N")
        fb = conversion_factor(bottom_unit_text, "N")
    except (ValueError, TypeError) as exc:
        return early(
            "DATA_ISSUE_SUSPECTED", "UNIT_CONFLICT", [str(exc)],
            observed=observed, action_text="fix force units")

    sign = 1.0 if sign_text in (
        "positive_is_compression", "both_compression_positive") else (
        -1.0 if sign_text in ("negative_is_compression",
                              "both_tension_positive") else None)
    if sign is None:
        return early(
            "DATA_ISSUE_SUSPECTED", "SIGN_CONVENTION_UNKNOWN",
            ["sign_convention=%r" % sign_convention], observed=observed,
            action_text="declare compression-positive convention")

    values = []
    bad_frames = []
    for i, (a, b) in enumerate(zip(top, bottom)):
        va, vb = _finite(a), _finite(b)
        if va is None or vb is None:
            bad_frames.append(i)
        else:
            values.append((i, va, vb))
    if bad_frames:
        return early(
            "DATA_ISSUE_SUSPECTED", "NON_FINITE_FORCE_VALUES",
            ["non-finite/None force values at frames %s; "
             "no valid pairing for those frames" % bad_frames],
            frames=bad_frames, observed=observed,
            criterion={"rule": "finite paired force values required",
                       "threshold": None, "source": "raw record structure"},
            action_text="repair non-finite force records without deletion")

    sign_conflict_frames = []
    for i, va, vb in values:
        if sign * va * ft < 0.0 or sign * vb * fb < 0.0:
            sign_conflict_frames.append(i)
    if sign_conflict_frames:
        return early(
            "DATA_ISSUE_SUSPECTED", "SIGN_OR_DIRECTION_CONFLICT",
            ["channel force sign contradicts declared %r at frames %s"
             % (sign_convention, sign_conflict_frames)],
            frames=sign_conflict_frames, observed=observed,
            criterion={"rule": "each channel must satisfy declared compression "
                               "sign convention before magnitude comparison",
                       "threshold": None, "source": "task-card sign check"},
            action_text="resolve channel sign contradiction; do not take abs()")

    raw_rel = tol_map.get("relative")
    rel_tol = _finite(raw_rel)
    tol_source = tol_map.get("source")
    if rel_tol is None and raw_rel is not None:
        return early(
            "INSUFFICIENT_CRITERION", "INVALID_DECLARED_TOLERANCE",
            ["declared relative tolerance is non-finite/invalid: %r"
             % (raw_rel,)],
            observed=observed,
            criterion={"rule": "declared finite tolerance required",
                       "threshold": None, "source": tol_source},
            action_text="provide a finite declared reaction tolerance")
    if (rel_tol is None or not isinstance(tol_source, str)
            or not tol_source.strip()):
        return early(
            "INSUFFICIENT_CRITERION", "NO_DECLARED_TOLERANCE",
            ["no declared reaction tolerance/source; no threshold chosen"],
            observed=observed,
            criterion={"rule": ("compare compression-positive magnitudes to "
                                "a declared tolerance with source"),
                       "threshold": None, "source": None},
            action_text="provide declared reaction tolerance and source")
    if rel_tol < 0.0:
        return early(
            "INSUFFICIENT_CRITERION", "INVALID_DECLARED_TOLERANCE",
            ["relative tolerance must be non-negative: %r" % (rel_tol,)],
            observed=observed,
            criterion={"rule": "declared finite non-negative tolerance",
                       "threshold": None, "source": tol_source},
            action_text="provide a valid declared reaction tolerance")

    worst = 0.0
    worst_frame = None
    for i, va, vb in values:
        ma, mb = sign * va * ft, sign * vb * fb
        denom = max(ma, mb, 1.0e-12)
        rel = abs(ma - mb) / denom
        if rel > worst:
            worst, worst_frame = rel, i
    criterion = {"rule": "max relative difference of compression-positive magnitudes",
                 "threshold": float(rel_tol), "source": tol_source}
    if worst > float(rel_tol):
        diag = _diag(
            "reaction_mismatch", "PHYSICAL_ANOMALY_SUSPECTED",
            "REACTION_MISMATCH", frames=[worst_frame], channels=channels,
            observed=observed + [{"channel": "reaction_relative_difference",
                                  "value": worst, "unit": "1",
                                  "frame": worst_frame}],
            criterion=criterion,
            supporting=["relative difference %.6g exceeds declared %.6g"
                        % (worst, rel_tol)],
            opposing=["single load cell noise vs real end friction/inertia"],
            competing=["asymmetric end friction/inertia",
                       "force gauge calibration/zero-offset at one platen"],
            action=_new_run_action(
                "verify platen force gauges and end conditions",
                "re-run same initial state with instrumented end check",
                "reaction difference falls within declared tolerance if "
                "instrumentation artefact; otherwise end friction persists"),
            extra={"physical_attribution_allowed": True})
    else:
        diag = _diag(
            "reaction_mismatch", "NO_ANOMALY_DETECTED", "REACTION_CONSISTENT",
            channels=channels,
            observed=observed + [{"channel": "reaction_relative_difference",
                                  "value": worst, "unit": "1"}],
            criterion=criterion,
            supporting=["two-end magnitudes agree within declared tolerance"],
            extra={"physical_attribution_allowed": True})
    diag["affected_indicators"] = (["modulus", "peak_load",
                                    "peak_nominal_stress"]
                                   if diag["status"] != "NO_ANOMALY_DETECTED"
                                   else [])
    diag["unaffected_indicators"] = sorted(
        set(INDICATORS) - set(diag["affected_indicators"]))
    return diag


# ---------------------------------------------------------------------------
# class 3: pre-peak inertia
# ---------------------------------------------------------------------------

def diagnose_pre_peak_inertia(data: Mapping[str, Any]) -> dict[str, Any]:
    observations = list(data.get("observations") or [])
    criterion = data.get("criterion") or {}
    if not isinstance(criterion, Mapping):
        criterion = {}
    peak_frame = data.get("peak_frame")
    metric = criterion.get("metric")
    threshold = criterion.get("threshold")
    source = criterion.get("source")
    frames = [o.get("frame") for o in observations]
    observed = [{"channel": o.get("metric", metric), "value": o.get("value"),
                 "unit": o.get("unit"), "frame": o.get("frame")}
                for o in observations]
    base = {
        "stage_rule": ("pre-peak only: frame < peak_frame; post-peak transient "
                       "is handled by post_peak_fracture"),
        "physical_attribution_allowed": False,
    }
    if not observations:
        diag = _diag(
            "pre_peak_inertia", "INSUFFICIENT_EVIDENCE",
            "MISSING_OBSERVATION_CHANNEL", frames=frames,
            channels=[metric] if metric else [],
            criterion={"rule": "requires available inertial observation channel",
                       "threshold": threshold, "source": source},
            supporting=["no observation channel/values provided"],
            action=_unknown_action(
                "capture inertial observation channel or lower-rate control"),
            extra=base)
        diag["affected_indicators"] = []
        diag["unaffected_indicators"] = list(INDICATORS)
        diag["limited_indicators"] = ["modulus"]
        return diag

    # metric and dimension checks must run before any threshold/physical logic;
    # a missing/unknown criterion metric or observation metric never skips them
    metric_text = metric.strip() if isinstance(metric, str) else ""
    metric_issues: list[dict[str, Any]] = []
    unit_issues: list[dict[str, Any]] = []
    for o in observations:
        raw_metric = o.get("metric")
        obs_metric = raw_metric.strip() if isinstance(raw_metric, str) else ""
        if not obs_metric:
            metric_issues.append({"frame": o.get("frame"),
                                  "metric": raw_metric,
                                  "reason": "OBSERVATION_METRIC_MISSING"})
            continue
        expected_quantity = _INERTIA_METRIC_QUANTITY.get(obs_metric)
        if expected_quantity is None:
            metric_issues.append({"frame": o.get("frame"),
                                  "metric": raw_metric,
                                  "reason": "OBSERVATION_METRIC_UNKNOWN"})
            continue
        unit = o.get("unit")
        reason = None
        if not isinstance(unit, str) or not unit.strip():
            reason = "UNIT_MISSING"
        else:
            try:
                quantity = unit_definition(unit.strip())["quantity"]
            except ValueError:
                reason = "UNIT_UNKNOWN"
            else:
                if quantity != expected_quantity:
                    reason = "UNIT_QUANTITY_MISMATCH"
        if reason:
            unit_issues.append({"frame": o.get("frame"),
                                "metric": obs_metric, "unit": unit,
                                "expected_quantity": expected_quantity,
                                "reason": reason})
    if unit_issues:
        conflict = any(i["reason"] == "UNIT_QUANTITY_MISMATCH"
                       for i in unit_issues)
        code = ("INERTIA_METRIC_UNIT_CONFLICT" if conflict else
                "INERTIA_METRIC_UNIT_MISSING_OR_UNKNOWN")
        diag = _diag(
            "pre_peak_inertia", "DATA_ISSUE_SUSPECTED", code,
            frames=frames, channels=[metric_text] if metric_text else [],
            observed=observed,
            criterion={"rule": ("observed inertia metric unit must match "
                                "declared dimension"),
                       "threshold": _finite(threshold),
                       "source": source},
            supporting=["unit/dimension issues: %r" % unit_issues],
            action=_unknown_action(
                "provide metric observations with compatible unit/dimension"),
            extra=dict(base, unit_issues=unit_issues))
        diag["affected_indicators"] = ["modulus"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"modulus"})
        return diag
    if metric_text and metric_text not in _INERTIA_METRIC_QUANTITY:
        diag = _diag(
            "pre_peak_inertia", "DATA_ISSUE_SUSPECTED",
            "INERTIA_METRIC_UNKNOWN",
            frames=frames, channels=[metric_text], observed=observed,
            criterion={"rule": "declared inertia metric must be known and "
                               "dimension-checkable",
                       "threshold": _finite(threshold), "source": source},
            supporting=["unknown criterion metric: %r" % (metric,)],
            action=_unknown_action(
                "declare a supported inertia metric and compatible unit"),
            extra=dict(base, metric_issues=metric_issues))
        diag["affected_indicators"] = ["modulus"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"modulus"})
        return diag
    if metric_issues:
        unknown = any(i["reason"] == "OBSERVATION_METRIC_UNKNOWN"
                      for i in metric_issues)
        code = ("INERTIA_METRIC_UNKNOWN" if unknown
                else "OBSERVATION_METRIC_MISSING")
        diag = _diag(
            "pre_peak_inertia", "DATA_ISSUE_SUSPECTED", code,
            frames=frames, channels=[metric_text] if metric_text else [],
            observed=observed,
            criterion={"rule": "observation metric must be declared and known "
                               "for dimension checking",
                       "threshold": _finite(threshold), "source": source},
            supporting=["metric issues: %r" % metric_issues],
            action=_unknown_action(
                "repair observation metric labels before inertia diagnosis"),
            extra=dict(base, metric_issues=metric_issues))
        diag["affected_indicators"] = ["modulus"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"modulus"})
        return diag
    if not metric_text:
        diag = _diag(
            "pre_peak_inertia", "INSUFFICIENT_CRITERION",
            "NO_DECLARED_METRIC", frames=frames,
            channels=[], observed=observed,
            criterion={"rule": "criterion metric must be declared",
                       "threshold": _finite(threshold), "source": source},
            supporting=["criterion metric missing; no metric comparison allowed"],
            action=_unknown_action(
                "predeclare the observed inertia metric and threshold source"),
            extra=base)
        diag["affected_indicators"] = ["modulus"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"modulus"})
        return diag

    bad_obs_frames: list[Any] = []
    for i, o in enumerate(observations):
        if _finite(o.get("frame")) is None:
            bad_obs_frames.append(i)
    if bad_obs_frames:
        diag = _diag(
            "pre_peak_inertia", "DATA_ISSUE_SUSPECTED",
            "INVALID_OBSERVATION_FRAME", frames=frames,
            channels=[metric_text], observed=observed,
            criterion={"rule": "observation frames must be finite numbers",
                       "threshold": _finite(threshold), "source": source},
            supporting=["invalid observation frames at indexes %s"
                        % bad_obs_frames],
            action=_unknown_action(
                "repair observation frames before stage comparison"),
            extra=dict(base, invalid_observation_indexes=bad_obs_frames))
        diag["affected_indicators"] = ["modulus"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"modulus"})
        return diag

    threshold_value = _finite(threshold)
    source_ok = isinstance(source, str) and bool(source.strip())
    if threshold is None or not source_ok:
        diag = _diag(
            "pre_peak_inertia", "INSUFFICIENT_CRITERION",
            "NO_DECLARED_THRESHOLD", frames=frames,
            channels=[metric] if metric else [], observed=observed,
            criterion={"rule": "observed metric must exceed a declared threshold",
                       "threshold": None, "source": source},
            supporting=["threshold/source missing; no threshold was chosen"],
            action=_unknown_action(
                "predeclare threshold and its source before attributing inertia"),
            extra=base)
        diag["affected_indicators"] = ["modulus"]
        diag["unaffected_indicators"] = sorted(set(INDICATORS) - {"modulus"})
        diag["unknown_cause"] = True
        return diag
    if threshold_value is None or threshold_value < 0.0:
        diag = _diag(
            "pre_peak_inertia", "INSUFFICIENT_CRITERION",
            "INVALID_DECLARED_THRESHOLD", frames=frames,
            channels=[metric] if metric else [], observed=observed,
            criterion={"rule": ("observed metric must exceed a finite "
                                "non-negative declared threshold"),
                       "threshold": None, "source": source},
            supporting=["threshold invalid/non-finite: %r" % (threshold,)],
            action=_unknown_action(
                "provide a finite non-negative threshold with source"),
            extra=base)
        diag["affected_indicators"] = ["modulus"]
        diag["unaffected_indicators"] = sorted(set(INDICATORS) - {"modulus"})
        diag["unknown_cause"] = True
        return diag
    if peak_frame is None:
        diag = _diag(
            "pre_peak_inertia", "INSUFFICIENT_EVIDENCE", "PEAK_FRAME_MISSING",
            frames=frames, channels=[metric_text] if metric_text else [],
            observed=observed,
            criterion={"rule": "loading stage needs peak frame",
                       "threshold": float(threshold_value), "source": source},
            action=_unknown_action("provide peak frame to separate stages"),
            extra=base)
        diag["affected_indicators"] = []
        diag["unaffected_indicators"] = list(INDICATORS)
        diag["limited_indicators"] = ["modulus"]
        return diag
    peak_value = _finite(peak_frame)
    if peak_value is None:
        diag = _diag(
            "pre_peak_inertia", "INSUFFICIENT_EVIDENCE", "INVALID_PEAK_FRAME",
            frames=list(frames), channels=[metric_text] if metric_text else [],
            observed=observed,
            criterion={"rule": "loading stage needs a finite peak frame",
                       "threshold": float(threshold_value), "source": source},
            supporting=["peak_frame is missing/non-finite: %r" % (peak_frame,)],
            action=_unknown_action("provide a finite peak frame"),
            extra=base)
        diag["affected_indicators"] = []
        diag["unaffected_indicators"] = list(INDICATORS)
        diag["limited_indicators"] = ["modulus"]
        return diag
    pre = []
    post = []
    for o in observations:
        obs_metric = o.get("metric")
        if (isinstance(obs_metric, str) and obs_metric.strip() != metric_text):
            continue
        value = _finite(o.get("value"))
        frame = o.get("frame")
        if value is None or _finite(frame) is None:
            continue
        (pre if float(frame) < peak_value else post).append((frame, value))
    criterion_out = {"rule": "pre-peak observed inertial metric > declared threshold",
                     "threshold": float(threshold_value), "source": source}
    if not pre:
        diag = _diag(
            "pre_peak_inertia", "INSUFFICIENT_EVIDENCE",
            "NO_PRE_PEAK_OBSERVATION", frames=frames,
            channels=[metric] if metric else [], observed=observed,
            criterion=criterion_out,
            supporting=["observations exist only at/after peak frame"],
            action=_unknown_action("provide pre-peak observations"),
            extra=base)
        diag["affected_indicators"] = []
        diag["unaffected_indicators"] = list(INDICATORS)
        diag["limited_indicators"] = ["modulus"]
        return diag
    worst_frame, worst = max(pre, key=lambda t: t[1])
    if worst > float(threshold_value):
        diag = _diag(
            "pre_peak_inertia", "PHYSICAL_ANOMALY_SUSPECTED",
            "PRE_PEAK_INERTIAL_SUSPECTED", frames=[worst_frame],
            channels=[metric], observed=observed, criterion=criterion_out,
            supporting=["pre-peak %s=%.6g exceeds %.6g at frame %s"
                        % (metric, worst, float(threshold_value), worst_frame)],
            opposing=["heterogeneity/local contact can produce similar "
                      "pre-peak oscillation without inertial effects"],
            competing=["inertial effect from loading rate",
                       "spatial heterogeneity / local contact damage"],
            action=_new_run_action(
                "same-initial-state lower loading-rate control",
                "loading rate only (all other initial conditions identical)",
                "pre-peak inertial metric falls below declared threshold "
                "while stiffness trend is retained if inertia drives it; "
                "otherwise reject inertial explanation"),
            extra=dict(base, physical_attribution_allowed=True,
                       post_peak_excluded=[
                           {"frame": f, "value": v} for f, v in post]))
    else:
        diag = _diag(
            "pre_peak_inertia", "NO_ANOMALY_DETECTED", "NO_PRE_PEAK_INERTIA",
            frames=[worst_frame], channels=[metric], observed=observed,
            criterion=criterion_out,
            supporting=["pre-peak maximum %.6g <= declared %.6g"
                        % (worst, float(threshold_value))],
            extra=dict(base, physical_attribution_allowed=True,
                       post_peak_excluded=[
                           {"frame": f, "value": v} for f, v in post]))
    diag["affected_indicators"] = (["modulus"]
                                   if diag["status"] == "PHYSICAL_ANOMALY_SUSPECTED"
                                   else [])
    diag["unaffected_indicators"] = sorted(
        set(INDICATORS) - set(diag["affected_indicators"]))
    return diag


# ---------------------------------------------------------------------------
# class 4: post-peak fracture
# ---------------------------------------------------------------------------

def diagnose_post_peak_fracture(data: Mapping[str, Any]) -> dict[str, Any]:
    frames = list(data.get("frames") or [])
    force = list(data.get("force") or [])
    unit = data.get("force_unit")
    criterion = data.get("drop_criterion") or {}
    fraction = criterion.get("fraction")
    source = criterion.get("source")
    events = data.get("crack_events")
    events_available = (
        data.get("crack_events_available") is True
        and isinstance(events, (list, tuple))
        and bool(events)
        and all(isinstance(event, Mapping) for event in events))
    channel = ["axial_force"]
    if not force or len(frames) != len(force):
        diag = _diag(
            "post_peak_fracture", "DATA_ISSUE_SUSPECTED", "MISSING_CHANNEL",
            channels=channel, supporting=["force series missing or length mismatch"],
            action=_unknown_action("capture axial force series with frames"))
        diag["affected_indicators"] = ["post_peak_response"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"post_peak_response"})
        return diag
    try:
        factor = conversion_factor(unit, "N")
    except ValueError:
        diag = _diag(
            "post_peak_fracture", "DATA_ISSUE_SUSPECTED", "UNIT_CONFLICT",
            channels=channel, supporting=["force_unit=%r" % unit],
            action=_unknown_action("fix force unit"))
        diag["affected_indicators"] = ["post_peak_response"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"post_peak_response"})
        return diag
    values = [_finite(v) for v in force]
    if any(v is None for v in values):
        diag = _diag(
            "post_peak_fracture", "DATA_ISSUE_SUSPECTED", "NON_FINITE_FORCE",
            channels=channel, supporting=["non-finite force values present"],
            action=_unknown_action("repair raw force records without deleting"))
        diag["affected_indicators"] = ["post_peak_response"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"post_peak_response"})
        return diag
    forces = [abs(v * factor) for v in values]
    peak_index = int(max(range(len(forces)), key=lambda i: (forces[i], -i)))
    peak_frame = frames[peak_index]
    peak_force = forces[peak_index]
    after = [(frames[i], forces[i]) for i in range(peak_index + 1, len(forces))]
    base = {"peak_frame": peak_frame, "peak_force_N": peak_force}
    source_ok = isinstance(source, str) and bool(source.strip())
    fraction_value = _finite(fraction)
    if fraction is None or fraction_value is None or not source_ok:
        if fraction is not None and fraction_value is None:
            diag = _diag(
                "post_peak_fracture", "INSUFFICIENT_CRITERION",
                "INVALID_DECLARED_THRESHOLD", frames=[peak_frame],
                channels=channel,
                observed=[{"channel": "peak_force", "value": peak_force,
                           "unit": "N", "frame": peak_frame}],
                criterion={"rule": ("post-peak drop fraction must be finite "
                                    "and within (0, 1] with source"),
                           "threshold": None, "source": source},
                supporting=["drop threshold non-finite/invalid: %r"
                            % (fraction,)],
                action=_unknown_action(
                    "provide a finite drop fraction in (0, 1] with source"),
                extra=base)
            diag["affected_indicators"] = ["post_peak_response"]
            diag["unaffected_indicators"] = sorted(
                set(INDICATORS) - {"post_peak_response"})
            diag["unknown_cause"] = True
            return diag
        diag = _diag(
            "post_peak_fracture", "INSUFFICIENT_CRITERION",
            "NO_DECLARED_THRESHOLD", frames=[peak_frame], channels=channel,
            observed=[{"channel": "peak_force", "value": peak_force,
                       "unit": "N", "frame": peak_frame}],
            criterion={"rule": "post-peak drop fraction >= declared threshold",
                       "threshold": None, "source": source},
            supporting=["drop threshold/source missing; no threshold chosen"],
            action=_unknown_action("predeclare post-peak drop criterion"),
            extra=base)
        diag["affected_indicators"] = ["post_peak_response"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"post_peak_response"})
        diag["unknown_cause"] = True
        return diag
    if not (0.0 < fraction_value <= 1.0):
        diag = _diag(
            "post_peak_fracture", "INSUFFICIENT_CRITERION",
            "INVALID_DECLARED_THRESHOLD", frames=[peak_frame],
            channels=channel,
            observed=[{"channel": "peak_force", "value": peak_force,
                       "unit": "N", "frame": peak_frame}],
            criterion={"rule": ("post-peak drop fraction must be within "
                                "(0, 1] with source"),
                       "threshold": None, "source": source},
            supporting=["drop threshold out of range (0, 1]: %r" % (fraction,)],
            action=_unknown_action(
                "provide a finite drop fraction in (0, 1] with source"),
            extra=base)
        diag["affected_indicators"] = ["post_peak_response"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"post_peak_response"})
        diag["unknown_cause"] = True
        return diag
    if not after or peak_force <= 0:
        diag = _diag(
            "post_peak_fracture", "INSUFFICIENT_EVIDENCE",
            "NO_POST_PEAK_RESPONSE", frames=[peak_frame], channels=channel,
            criterion={"rule": "post-peak drop fraction >= declared threshold",
                       "threshold": float(fraction_value), "source": source},
            supporting=["no frames after peak or zero peak force"],
            action=_unknown_action("capture post-peak response"),
            extra=base)
        diag["affected_indicators"] = []
        diag["unaffected_indicators"] = list(INDICATORS)
        diag["limited_indicators"] = ["post_peak_response"]
        return diag
    min_frame, min_force = min(after, key=lambda t: t[1])
    drop = (peak_force - min_force) / peak_force
    criterion_out = {"rule": "max post-peak relative drop from peak force",
                     "threshold": float(fraction_value), "source": source}
    location_limited = not events_available
    if drop >= float(fraction_value):
        diag = _diag(
            "post_peak_fracture", "PHYSICAL_ANOMALY_SUSPECTED",
            "POST_PEAK_SUDDEN_FAILURE_OBSERVED", frames=[peak_frame, min_frame],
            channels=channel + ([] if events_available else ["crack_events"]),
            observed=[{"channel": "peak_force", "value": peak_force,
                       "unit": "N", "frame": peak_frame},
                      {"channel": "post_peak_min_force", "value": min_force,
                       "unit": "N", "frame": min_frame},
                      {"channel": "post_peak_drop_fraction", "value": drop,
                       "unit": "1"}],
            criterion=criterion_out,
            supporting=["post-peak drop %.6g >= declared %.6g"
                        % (drop, float(fraction_value))],
            opposing=([] if not location_limited else
                      ["crack/bond-break events unavailable: initiation or "
                       "fracture location cannot be attributed"]),
            competing=["brittle fracture event", "control instability/post-peak snap"],
            action=_new_run_action(
                "verify post-peak fracture with event capture" if location_limited
                else "confirm post-peak fracture mechanism",
                "enable bond-break/fracture event capture with location and mode",
                "event sequence marks the post-peak drop frame and location"),
            extra=dict(base, post_peak_drop_fraction=drop,
                       location_interpretation_limited=location_limited,
                       stage="post_peak"))
        affected = ["post_peak_response"]
    else:
        diag = _diag(
            "post_peak_fracture", "NO_ANOMALY_DETECTED",
            "POST_PEAK_GRADUAL_SOFTENING", frames=[peak_frame, min_frame],
            channels=channel,
            observed=[{"channel": "peak_force", "value": peak_force,
                       "unit": "N", "frame": peak_frame},
                      {"channel": "post_peak_drop_fraction", "value": drop,
                       "unit": "1"}],
            criterion=criterion_out,
            supporting=["post-peak drop %.6g < declared %.6g"
                        % (drop, float(fraction_value))],
            extra=dict(base, post_peak_drop_fraction=drop,
                       location_interpretation_limited=location_limited,
                       stage="post_peak"))
        affected = []
    diag["affected_indicators"] = affected
    diag["unaffected_indicators"] = sorted(set(INDICATORS) - set(affected))
    if location_limited:
        diag["limited_indicators"] = ["initiation_location"]
        diag["unaffected_indicators"] = sorted(
            set(diag["unaffected_indicators"]) - {"initiation_location"})
    return diag


# ---------------------------------------------------------------------------
# class 5: missing crack events / loading-end local anomaly
# ---------------------------------------------------------------------------

def diagnose_missing_crack_events(data: Mapping[str, Any]) -> dict[str, Any]:
    available = data.get("crack_event_channel_available") is True
    events = data.get("crack_events")
    context = data.get("loading_end_context")
    if not isinstance(context, Mapping):
        context = {}
    local_declared = "local_deformation_observed" in context
    local_raw = context.get("local_deformation_observed")
    local_deformation = local_raw if type(local_raw) is bool else None
    contact = context.get("contact_force_concentration") is True
    geometry = context.get("geometry_support") is True
    locations = context.get("event_locations")
    frames = context.get("frames") or data.get("frames") or []
    channels = ["bond.break_event", "fracture.event", "loading_end_geometry"]
    events_present = bool(events) and available
    if not events_present:
        diag = _diag(
            "missing_crack_events", "INSUFFICIENT_EVIDENCE",
            "CRACK_EVENTS_NOT_CAPTURED", frames=frames,
            channels=channels,
            observed=[{"channel": "loading_end_local_deformation",
                       "value": local_deformation, "unit": "bool"}],
            criterion={"rule": ("crack events are required for initiation/"
                                "location attribution; empty channel is not zero damage"),
                       "threshold": None, "source": "channels.py bond.break_event"},
            supporting=["event channel available=%s events_present=%s"
                        % (available, bool(events))],
            opposing=["local deformation exists but event locations/contact/"
                      "geometry evidence is incomplete"] if local_deformation else [],
            competing=["loading-end contact stress concentration",
                       "boundary/geometry artefact",
                       "real localised damage"],
            action=_unknown_action(
                "capture bond-break/fracture events with location and mode "
                "before interpreting initiation location"),
            extra={"initiation_location_interpretation": "LIMITED",
                   "data_gap": True,
                   "data_issue_first": True})
        diag["affected_indicators"] = []
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"initiation_location", "crack_event_count"})
        diag["limited_indicators"] = ["initiation_location",
                                      "crack_event_count"]
        return diag
    if local_deformation is None:
        missing = not local_declared or local_raw is None
        if missing:
            diag = _diag(
                "missing_crack_events", "INSUFFICIENT_EVIDENCE",
                "MISSING_LOCAL_DEFORMATION_OBSERVATION", frames=frames,
                channels=channels,
                observed=[{"channel": "loading_end_local_deformation",
                           "value": local_raw, "unit": "bool"}],
                criterion={"rule": ("local_deformation_observed must be an "
                                    "explicit boolean observation"),
                           "threshold": None,
                           "source": "declared observation"},
                supporting=["local_deformation_observed is missing or None; "
                            "no valid observation"],
                action=_unknown_action(
                    "record local_deformation_observed as strict true/false"),
                extra={"initiation_location_interpretation": "LIMITED",
                       "data_gap": True, "data_issue_first": True})
        else:
            diag = _diag(
                "missing_crack_events", "DATA_ISSUE_SUSPECTED",
                "INVALID_LOCAL_DEFORMATION_OBSERVATION", frames=frames,
                channels=channels,
                observed=[{"channel": "loading_end_local_deformation",
                           "value": local_raw, "unit": "invalid"}],
                criterion={"rule": ("local_deformation_observed must be an "
                                    "explicit boolean observation"),
                           "threshold": None,
                           "source": "declared observation"},
                supporting=["local_deformation_observed has invalid type %s"
                            % type(local_raw).__name__],
                action=_unknown_action(
                    "replace invalid local_deformation_observed with strict "
                    "true/false from verified evidence"),
                extra={"initiation_location_interpretation": "LIMITED",
                       "data_gap": True})
        diag["affected_indicators"] = []
        diag["limited_indicators"] = ["initiation_location"]
        diag["unaffected_indicators"] = sorted(
            set(INDICATORS) - {"initiation_location"})
        return diag
    event_locations = []
    for ev in (events or []):
        if isinstance(ev, Mapping) and ev.get("location"):
            event_locations.append(ev.get("location"))
    context_locations = []
    if isinstance(locations, (list, tuple)):
        context_locations = list(locations)
    elif locations:
        context_locations = [locations]
    event_ends = set()
    for loc in event_locations:
        end = _canonical_loading_end(loc)
        if end is not None:
            event_ends.add(end)
    context_ends = set()
    for loc in context_locations:
        end = _canonical_loading_end(loc)
        if end is not None:
            context_ends.add(end)
    matched_ends = sorted(event_ends & context_ends)
    if local_deformation:
        supported = bool(matched_ends) and contact and geometry
        if supported:
            diag = _diag(
                "missing_crack_events", "PHYSICAL_ANOMALY_SUSPECTED",
                "LOADING_END_LOCAL_ANOMALY_SUPPORTED", frames=frames,
                channels=channels,
                observed=[{"channel": "event_locations",
                           "value": list(context_locations),
                           "unit": "frame/location"}],
                criterion={"rule": ("loading-end anomaly needs event location + "
                                    "contact + geometry support"),
                           "threshold": "all three present",
                           "source": "task-card evidence requirement"},
                supporting=["loading-end event/context locations present: %r"
                            % (event_locations,),
                            "loading-end context locations: %r"
                            % (context_locations,),
                            "matched loading end labels: %r" % matched_ends,
                            "contact concentration", "geometry support"],
                opposing=["purely geometric artefact cannot be excluded without "
                          "a controlled geometry/contact check"],
                competing=["localised cracking at loading end",
                           "contact stress concentration"],
                action=_new_run_action(
                    "controlled contact/geometry check after fixing other data issues",
                    "contact or geometry condition only",
                    "event cluster follows the changed contact/geometry if "
                    "contact-driven; persists if material damage"),
                extra={"initiation_location_interpretation": "SUPPORTED",
                       "matched_loading_end_labels": matched_ends})
            affected = ["initiation_location"]
        else:
            diag = _diag(
                "missing_crack_events", "INSUFFICIENT_EVIDENCE",
                "LOADING_END_ANOMALY_UNSUPPORTED", frames=frames,
                channels=channels,
                observed=[{"channel": "loading_end_local_deformation",
                           "value": True, "unit": "bool"}],
                criterion={"rule": ("loading-end anomaly needs event location + "
                                    "contact + geometry support"),
                           "threshold": "all three present",
                           "source": "task-card evidence requirement"},
                supporting=["local deformation observed at loading end"],
                opposing=["event_locations=%r contact=%r geometry=%r"
                          % (locations, contact, geometry)],
                competing=["contact stress concentration",
                           "geometry/boundary artefact"],
                action=_unknown_action(
                    "collect event locations, contact and geometry evidence"),
                extra={"initiation_location_interpretation": "LIMITED"})
            affected = []
            diag["limited_indicators"] = ["initiation_location"]
    else:
        diag = _diag(
            "missing_crack_events", "NO_ANOMALY_DETECTED",
            "LOADING_END_NO_LOCAL_ANOMALY", frames=frames, channels=channels,
            criterion={"rule": "loading-end local anomaly observation",
                       "threshold": None, "source": "declared observation"},
            supporting=["events captured and no loading-end local anomaly flagged"])
        affected = []
    diag["affected_indicators"] = affected
    diag["unaffected_indicators"] = sorted(
        set(INDICATORS) - set(affected) - set(diag.get("limited_indicators", [])))
    return diag


_DISPATCH = {
    "unit_conflict": diagnose_unit_conflict,
    "reaction_mismatch": diagnose_reaction_mismatch,
    "pre_peak_inertia": diagnose_pre_peak_inertia,
    "post_peak_fracture": diagnose_post_peak_fracture,
    "missing_crack_events": diagnose_missing_crack_events,
}


def run_diagnostics(case: Mapping[str, Any]) -> dict[str, Any]:
    """Run one case or a compound case (data issues reported first)."""
    cls = case.get("diagnostic_class")
    if cls == "compound":
        subs = case.get("input", {}).get("cases", [])
        diagnoses = [run_diagnostics(dict(sub, case_id=case.get("case_id")))
                     for sub in subs]
        flat = [d for sub in diagnoses for d in sub["diagnoses"]]
    else:
        if cls not in _DISPATCH:
            raise ValueError("unknown diagnostic_class: %r" % (cls,))
        flat = [_DISPATCH[cls](dict(case.get("input") or {}))]
        diagnoses = []
    for d in flat:
        if d["status"] in ("DATA_ISSUE_SUSPECTED", "DATA_ISSUE_FIRST",
                           "INSUFFICIENT_EVIDENCE", "INSUFFICIENT_CRITERION"):
            d["physical_attribution_allowed"] = False
        elif "physical_attribution_allowed" not in d:
            d["physical_attribution_allowed"] = d["status"] in (
                "PHYSICAL_ANOMALY_SUSPECTED", "NO_ANOMALY_DETECTED")
    data_first = any(d.get("data_issue_first") for d in flat)
    physical = [d for d in flat if d["status"] == "PHYSICAL_ANOMALY_SUSPECTED"]
    if cls == "compound":
        if any(d["status"] == "DATA_ISSUE_SUSPECTED" for d in flat) or data_first:
            primary = "DATA_ISSUE_FIRST"
        elif physical:
            primary = "PHYSICAL_ANOMALY_SUSPECTED"
        elif any(d["status"] in UNKNOWN_STATUSES for d in flat):
            primary = next(d["status"] for d in flat
                           if d["status"] in UNKNOWN_STATUSES)
        else:
            primary = "NO_ANOMALY_DETECTED"
    else:
        primary = flat[0]["status"] if flat else "NOT_EVALUATED"
    physical_allowed = (
        not data_first
        and all(d["status"] in ("PHYSICAL_ANOMALY_SUSPECTED",
                                "NO_ANOMALY_DETECTED")
                and d.get("physical_attribution_allowed") is not False
                for d in flat)
        and bool(flat))
    affected = sorted({i for d in flat for i in d.get("affected_indicators", [])})
    limited = sorted({i for d in flat for i in d.get("limited_indicators", [])})
    unaffected = sorted(set(INDICATORS) - set(affected) - set(limited))
    return {
        "case_id": case.get("case_id"),
        "diagnostic_class": cls,
        "diagnostic_version": DIAGNOSTIC_VERSION,
        "synthetic_flag": case.get("synthetic_flag", "SYNTHETIC"),
        "primary_status": primary,
        "data_issue_first": data_first,
        "physical_attribution_allowed": bool(physical_allowed),
        "diagnoses": flat,
        "sub_results": diagnoses,
        "affected_indicators": affected,
        "limited_indicators": limited,
        "unaffected_indicators": unaffected,
        "does_not_change_permit_or_evidence_status": True,
        "raw_records_preserved": True,
        "note": ("Offline synthetic diagnostics only; does not establish real "
                 "anomaly detection rates or change permits/evidence status."),
    }


def evaluate_cases(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Per-case comparison table: expected vs actual, FP/FN/unknown."""
    rows = []
    for case in cases:
        res = run_diagnostics(case)
        expected = case.get("expected") or {}
        exp_primary = expected.get("primary_status")
        exp_data = expected.get("data_issue_first")
        act = res["primary_status"]
        anomaly_like = {"DATA_ISSUE_SUSPECTED", "DATA_ISSUE_FIRST",
                        "PHYSICAL_ANOMALY_SUSPECTED"}
        fp = (act in anomaly_like and exp_primary == "NO_ANOMALY_DETECTED")
        fn = (exp_primary in ("DATA_ISSUE_FIRST", "DATA_ISSUE_SUSPECTED",
                              "PHYSICAL_ANOMALY_SUSPECTED")
              and act in ("NO_ANOMALY_DETECTED", "INSUFFICIENT_EVIDENCE",
                          "INSUFFICIENT_CRITERION"))
        unknown = (act in UNKNOWN_STATUSES or
                   any(d.get("unknown_cause") for d in res["diagnoses"]))
        rows.append({
            "case_id": res["case_id"],
            "diagnostic_class": res["diagnostic_class"],
            "expected_primary_status": exp_primary,
            "actual_primary_status": act,
            "expected_data_issue_first": exp_data,
            "actual_data_issue_first": res["data_issue_first"],
            "match": (act == exp_primary and
                      (exp_data is None or res["data_issue_first"] == exp_data)),
            "false_positive": bool(fp),
            "false_negative": bool(fn),
            "unknown_cause": bool(unknown),
            "actual_codes": [d["code"] for d in res["diagnoses"]],
            "affected_indicators": res["affected_indicators"],
            "limited_indicators": res["limited_indicators"],
            "unaffected_indicators": res["unaffected_indicators"],
            "suggested_action": res["diagnoses"][0]["suggested_action"]
            if res["diagnoses"] else None,
        })
    return {
        "version": DIAGNOSTIC_VERSION,
        "n_inputs": len(rows),
        "n_match": sum(1 for r in rows if r["match"]),
        "n_false_positive": sum(1 for r in rows if r["false_positive"]),
        "n_false_negative": sum(1 for r in rows if r["false_negative"]),
        "n_unknown_cause": sum(1 for r in rows if r["unknown_cause"]),
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# synthetic, replayable fixtures (clearly labelled SYNTHETIC; not real runs)
# ---------------------------------------------------------------------------

def synthetic_diagnostic_cases() -> list[dict[str, Any]]:
    top = [0.0, 10.0, 30.0, 55.0, 80.0, 100.0, 60.0]
    frames = [0, 1, 2, 3, 4, 5, 6]
    return [
        {"case_id": "unit_control_01", "diagnostic_class": "unit_conflict",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "NO_ANOMALY_DETECTED",
                      "data_issue_first": False},
         "input": {
             "channels": [{"name": "axial_load_kN", "column_unit": "kN",
                           "metadata_unit": "kN", "quantity": "force"}],
             "comparisons": [{"name": "load_kN_vs_N", "quantity": "force",
                              "a_unit": "kN", "b_unit": "N",
                              "a_values": [1.0, 12.4], "b_values": [1000.0, 12400.0]}]}},
        {"case_id": "unit_anomaly_scale_01", "diagnostic_class": "unit_conflict",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "DATA_ISSUE_SUSPECTED",
                      "data_issue_first": True},
         "input": {
             "channels": [{"name": "axial_load_kN", "column_unit": "kN",
                           "metadata_unit": "kN", "quantity": "force"}],
             "comparisons": [{"name": "load_kN_vs_N", "quantity": "force",
                              "a_unit": "kN", "b_unit": "N",
                              "a_values": [1.0], "b_values": [1.0]}]}},
        {"case_id": "unit_anomaly_metadata_01",
         "diagnostic_class": "unit_conflict", "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "DATA_ISSUE_SUSPECTED",
                      "data_issue_first": True},
         "input": {"channels": [{"name": "axial_load", "column_unit": "kN",
                                 "metadata_unit": "N", "quantity": "force"}]}},
        {"case_id": "unit_missing_01", "diagnostic_class": "unit_conflict",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "DATA_ISSUE_SUSPECTED",
                      "data_issue_first": True},
         "input": {"channels": [{"name": "axial_load", "column_unit": None,
                                 "metadata_unit": None, "quantity": "force"}]}},
        {"case_id": "reaction_control_01", "diagnostic_class": "reaction_mismatch",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "NO_ANOMALY_DETECTED",
                      "data_issue_first": False},
         "input": {"top_force": top,
                   "bottom_force": [v * 1000.0 * 1.01 for v in top],
                   "frames_top": frames, "frames_bottom": frames,
                   "top_unit": "kN", "bottom_unit": "N",
                   "sign_convention": "positive_is_compression",
                   "axis_top": "z", "axis_bottom": "z",
                   "tolerance": {"relative": 0.05, "source": "declared_protocol"}}},
        {"case_id": "reaction_anomaly_magnitude_01",
         "diagnostic_class": "reaction_mismatch", "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "PHYSICAL_ANOMALY_SUSPECTED",
                      "data_issue_first": False},
         "input": {"top_force": top, "bottom_force": [v * 0.8 for v in top],
                   "frames_top": frames, "frames_bottom": frames,
                   "top_unit": "kN", "bottom_unit": "kN",
                   "sign_convention": "positive_is_compression",
                   "axis_top": "z", "axis_bottom": "z",
                   "tolerance": {"relative": 0.05, "source": "declared_protocol"}}},
        {"case_id": "reaction_anomaly_timestamp_01",
         "diagnostic_class": "reaction_mismatch", "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "DATA_ISSUE_SUSPECTED",
                      "data_issue_first": True},
         "input": {"top_force": top, "bottom_force": [v * 0.8 for v in top],
                   "frames_top": frames, "frames_bottom": [0, 1, 2, 3, 4, 5, 7],
                   "top_unit": "kN", "bottom_unit": "kN",
                   "sign_convention": "positive_is_compression",
                   "axis_top": "z", "axis_bottom": "z",
                   "tolerance": {"relative": 0.05, "source": "declared_protocol"}}},
        {"case_id": "reaction_missing_channel_01",
         "diagnostic_class": "reaction_mismatch", "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "DATA_ISSUE_SUSPECTED",
                      "data_issue_first": True},
         "input": {"top_force": top, "bottom_force": None,
                   "frames_top": frames, "frames_bottom": None}},
        {"case_id": "inertia_control_01", "diagnostic_class": "pre_peak_inertia",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "NO_ANOMALY_DETECTED",
                      "data_issue_first": False},
         "input": {"peak_frame": 5,
                   "observations": [
                       {"frame": 2, "metric": "kinetic_energy_fraction",
                        "value": 0.01, "unit": "1"},
                       {"frame": 5, "metric": "kinetic_energy_fraction",
                        "value": 0.20, "unit": "1"}],
                   "criterion": {"metric": "kinetic_energy_fraction",
                                 "threshold": 0.05,
                                 "source": "declared_protocol_v1"}}},
        {"case_id": "inertia_anomaly_01", "diagnostic_class": "pre_peak_inertia",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "PHYSICAL_ANOMALY_SUSPECTED",
                      "data_issue_first": False},
         "input": {"peak_frame": 5,
                   "observations": [
                       {"frame": 2, "metric": "kinetic_energy_fraction",
                        "value": 0.12, "unit": "1"}],
                   "criterion": {"metric": "kinetic_energy_fraction",
                                 "threshold": 0.05,
                                 "source": "declared_protocol_v1"}}},
        {"case_id": "inertia_missing_threshold_01",
         "diagnostic_class": "pre_peak_inertia", "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "INSUFFICIENT_CRITERION",
                      "data_issue_first": False},
         "input": {"peak_frame": 5,
                   "observations": [
                       {"frame": 2, "metric": "kinetic_energy_fraction",
                        "value": 0.12, "unit": "1"}],
                   "criterion": {"metric": "kinetic_energy_fraction",
                                 "threshold": None, "source": None}}},
        {"case_id": "inertia_missing_channel_01",
         "diagnostic_class": "pre_peak_inertia", "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "INSUFFICIENT_EVIDENCE",
                      "data_issue_first": False},
         "input": {"peak_frame": 5, "observations": [],
                   "criterion": {"metric": "kinetic_energy_fraction",
                                 "threshold": 0.05,
                                 "source": "declared_protocol_v1"}}},
        {"case_id": "postpeak_control_01", "diagnostic_class": "post_peak_fracture",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "NO_ANOMALY_DETECTED",
                      "data_issue_first": False},
         "input": {"frames": frames, "force": [0.0, 10.0, 30.0, 55.0, 80.0,
                                               100.0, 90.0],
                   "force_unit": "kN",
                   "drop_criterion": {"fraction": 0.20,
                                      "source": "declared_protocol"},
                   "crack_events_available": True,
                   "crack_events": [{"frame": 6, "mode": "tension"}]}},
        {"case_id": "postpeak_anomaly_01", "diagnostic_class": "post_peak_fracture",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "PHYSICAL_ANOMALY_SUSPECTED",
                      "data_issue_first": False},
         "input": {"frames": frames, "force": top, "force_unit": "kN",
                   "drop_criterion": {"fraction": 0.20,
                                      "source": "declared_protocol"},
                   "crack_events_available": False, "crack_events": None}},
        {"case_id": "cracks_missing_01", "diagnostic_class": "missing_crack_events",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "INSUFFICIENT_EVIDENCE",
                      "data_issue_first": True},
         "input": {"crack_event_channel_available": False, "crack_events": [],
                   "loading_end_context": {
                       "local_deformation_observed": True, "frames": [5, 6],
                       "contact_force_concentration": True,
                       "geometry_support": False, "event_locations": None}}},
        {"case_id": "cracks_control_01", "diagnostic_class": "missing_crack_events",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "NO_ANOMALY_DETECTED",
                      "data_issue_first": False},
         "input": {"crack_event_channel_available": True,
                   "crack_events": [{"frame": 6, "mode": "tension",
                                     "location": "mid_height"}],
                   "loading_end_context": {
                       "local_deformation_observed": False, "frames": []}}},
        {"case_id": "loading_end_supported_01",
         "diagnostic_class": "missing_crack_events", "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "PHYSICAL_ANOMALY_SUSPECTED",
                      "data_issue_first": False},
         "input": {"crack_event_channel_available": True,
                   "crack_events": [{"frame": 6, "mode": "tension",
                                     "location": "top_loading_end"}],
                   "loading_end_context": {
                       "local_deformation_observed": True, "frames": [5, 6],
                       "contact_force_concentration": True,
                       "geometry_support": True,
                       "event_locations": ["top_loading_end"]}}},
        {"case_id": "loading_end_unsupported_01",
         "diagnostic_class": "missing_crack_events", "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "INSUFFICIENT_EVIDENCE",
                      "data_issue_first": False},
         "input": {"crack_event_channel_available": True,
                   "crack_events": [{"frame": 6, "mode": "tension",
                                     "location": "mid_height"}],
                   "loading_end_context": {
                       "local_deformation_observed": True, "frames": [5, 6],
                       "contact_force_concentration": False,
                       "geometry_support": False,
                       "event_locations": ["mid_height"]}}},
        {"case_id": "compound_data_first_01", "diagnostic_class": "compound",
         "synthetic_flag": "SYNTHETIC",
         "expected": {"primary_status": "DATA_ISSUE_FIRST",
                      "data_issue_first": True},
         "input": {"cases": [
             {"diagnostic_class": "unit_conflict",
              "input": {"channels": [
                  {"name": "axial_load", "column_unit": "kN",
                   "metadata_unit": "N", "quantity": "force"}]}},
             {"diagnostic_class": "pre_peak_inertia",
              "input": {"peak_frame": 5,
                        "observations": [
                            {"frame": 2, "metric": "kinetic_energy_fraction",
                             "value": 0.12, "unit": "1"}],
                        "criterion": {"metric": "kinetic_energy_fraction",
                                      "threshold": 0.05,
                                      "source": "declared_protocol_v1"}}}]}},
    ]


__all__ = [
    "DIAGNOSTIC_VERSION", "CLASSES", "INDICATORS",
    "diagnose_unit_conflict", "diagnose_reaction_mismatch",
    "diagnose_pre_peak_inertia", "diagnose_post_peak_fracture",
    "diagnose_missing_crack_events", "run_diagnostics", "evaluate_cases",
    "synthetic_diagnostic_cases",
]
