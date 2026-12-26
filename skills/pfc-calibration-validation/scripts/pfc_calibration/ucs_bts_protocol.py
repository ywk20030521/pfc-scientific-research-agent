"""CC06 draft protocol: UCS development / BTS holdout (offline draft only).

The draft leaves every researcher-supplied numeric value (channel tolerances,
threshold source, repeatability dispersion, candidate families, failure-
location prediction method, applicability scope) BLANK until the researcher
provides it.  A draft cannot be converted to a ValidationProtocol or locked
while required fields are blank (PROTOCOL_DRAFT_INCOMPLETE).  No prediction or
truth is fabricated when observations are missing (NO_VALID_OBSERVATION).

CC never unseals blind answers; the draft is a protocol handover artifact for
the researcher/independent custodian and Codex integration.
"""
from __future__ import annotations

import copy
import math
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .closure import ValidationProtocol

DRAFT_VERSION = "cc06-1.3"
DRAFT_ID = "DRAFT-UCS-DEV-BTS-HOLDOUT"
CHANNEL_TOLERANCE_KEYS = [
    "UCS_peak_nominal_stress_MPa",
    "UCS_modulus_GPa",
    "BTS_nominal_strength_MPa",
    "BTS_splitting_strength_MPa",
]
SUPPORTED_AGGREGATION_RULES = {"ALL_CHANNELS"}


def _timestamp_valid(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def build_draft(researcher_inputs: Optional[Mapping[str, Any]] = None
                ) -> Dict[str, Any]:
    """Build the UCS-development / BTS-holdout draft; blanks stay blank."""
    supplied = dict(researcher_inputs or {})
    tolerances_supplied = dict(supplied.get("channel_tolerances") or {})
    channel_tolerances = {
        key: (_finite(tolerances_supplied.get(key))
              if key in tolerances_supplied else None)
        for key in CHANNEL_TOLERANCE_KEYS}
    repeatability = dict(supplied.get("repeatability") or {})
    draft: Dict[str, Any] = {
        "draft_version": DRAFT_VERSION,
        "protocol_id": str(supplied.get("protocol_id", DRAFT_ID)),
        "status": "DRAFT_UNLOCKED",
        "version": 1,
        "locked": False,
        "protocol_hash": "",
        "registered_at": str(supplied.get("registered_at", "")),
        "conditions": {
            "development_condition": "UCS (uniaxial compression, cylinder)",
            "holdout_condition": "BTS (Brazilian disc, diametral line loading)",
            "material_batch_id": supplied.get("material_batch_id"),
            "identity_requirement": (
                "material batch / physical specimen / test condition / raw "
                "source must be registered via closure.SampleIdentity and "
                "IndependenceRegistry; same specimen or raw data is not reused"),
        },
        "calibration_target_ids": ["UCS"],
        "validation_target_ids": ["BTS"],
        "development_sample_ids": list(supplied.get("development_sample_ids") or []),
        "validation_sample_ids": list(supplied.get("validation_sample_ids") or []),
        "selection_input_ids": list(supplied.get("selection_input_ids") or []),
        "requires_independence_check": True,
        "candidate_families": list(supplied.get("candidate_families") or []),
        "candidate_selection_rationale":
            supplied.get("candidate_selection_rationale"),
        "candidate_cost": supplied.get("candidate_cost"),
        "prediction_interval_basis": (
            "CC03 INTERVAL_BOUND (interval_conservative / interval_optimistic "
            "residual-leverage interval; not a calibrated probabilistic "
            "distribution; deterministic point+interval basis must be stated "
            "before locking)"),
        "failure_location_prediction_method":
            supplied.get("failure_location_prediction_method"),
        "aggregation_rule": str(supplied.get("aggregation_rule",
                                             "ALL_CHANNELS")),
        "aggregation_source": (
            "closure.ValidationProtocol.acceptance_rule default ALL_CHANNELS; "
            "no post-hoc channel dropping"),
        "channel_tolerances": channel_tolerances,
        "threshold_source": supplied.get("threshold_source"),
        "failure_mode_criteria": supplied.get("failure_mode_criteria"),
        "repeatability": repeatability,
        "applicability_scope": supplied.get("applicability_scope"),
        "unsealing": (
            "researcher or independent custodian only; CC never unseals blind "
            "answers or signs scientific conclusions"),
        "failure_handling": (
            "record VALIDATION_FAILED; no re-tuning on validation data; "
            "recalibrate or create a new request and a new protocol version; "
            "validation data moved to development requires a NEW holdout group "
            "and old decisions are retained"),
        "fabricate_when_missing": False,
        "sealed_answers_access": "FORBIDDEN_FOR_CC",
    }
    draft["readiness"] = draft_readiness(draft)
    return draft


def draft_readiness(draft: Mapping[str, Any]) -> Dict[str, Any]:
    """List missing/invalid fields that block converting to a locked protocol."""
    missing: List[str] = []
    invalid: List[str] = []
    families = draft.get("candidate_families")
    if not families:
        missing.append("candidate_families")
    elif (not isinstance(families, list)
          or any(not isinstance(f, Mapping) or not str(f.get("family_id", "")).strip()
                 for f in families)):
        invalid.append("candidate_families")
    for field in ("candidate_selection_rationale",
                  "failure_location_prediction_method",
                  "applicability_scope", "failure_mode_criteria",
                  "threshold_source"):
        value = draft.get(field)
        if not value:
            missing.append(field)
        elif not isinstance(value, str) or not value.strip():
            invalid.append(field)
    repeat = draft.get("repeatability") or {}
    if not isinstance(repeat, Mapping):
        invalid.append("repeatability")
        repeat = {}
    if "n_repeats" not in repeat or repeat.get("n_repeats") is None:
        missing.append("repeatability.n_repeats")
    else:
        n_rep = repeat.get("n_repeats")
        if (isinstance(n_rep, bool) or not isinstance(n_rep, int) or n_rep < 1):
            invalid.append("repeatability.n_repeats")
    if "allowed_dispersion" not in repeat or repeat.get("allowed_dispersion") is None:
        missing.append("repeatability.allowed_dispersion")
    else:
        disp = _finite(repeat.get("allowed_dispersion"))
        if disp is None or disp < 0.0:
            invalid.append("repeatability.allowed_dispersion")
    tolerances = draft.get("channel_tolerances")
    if not isinstance(tolerances, Mapping):
        invalid.append("channel_tolerances")
        tolerances = {}
    for key in CHANNEL_TOLERANCE_KEYS:
        if key not in tolerances or tolerances.get(key) is None:
            missing.append("channel_tolerances.%s" % key)
        else:
            tol = _finite(tolerances.get(key))
            if tol is None or tol <= 0.0:
                invalid.append("channel_tolerances.%s" % key)
    if not draft.get("registered_at"):
        missing.append("registered_at")
    elif not _timestamp_valid(draft.get("registered_at")):
        invalid.append("registered_at")
    rule = draft.get("aggregation_rule")
    if not isinstance(rule, str) or rule not in SUPPORTED_AGGREGATION_RULES:
        invalid.append("aggregation_rule")
    if draft.get("requires_independence_check") is not True:
        invalid.append("requires_independence_check")
    return {"ready_to_lock": not missing and not invalid,
            "missing_required_fields": missing,
            "invalid_fields": invalid,
            "rule": ("researcher-supplied numeric fields stay blank until "
                     "provided; invalid values/repeatability/tolerances/time/"
                     "aggregation rules block locking")}


def to_validation_protocol(draft: Mapping[str, Any]
                           ) -> ValidationProtocol:
    """Convert a COMPLETE VALID draft to an UNLOCKED ValidationProtocol.

    Raises ValueError when required fields are blank (PROTOCOL_DRAFT_INCOMPLETE)
    or invalid (PROTOCOL_DRAFT_INVALID).  The caller must explicitly lock()
    before registration; nothing is auto-locked and no validation status is
    inferred.
    """
    readiness = draft_readiness(draft)
    if readiness["missing_required_fields"]:
        raise ValueError("PROTOCOL_DRAFT_INCOMPLETE: missing=%s"
                         % readiness["missing_required_fields"])
    if readiness["invalid_fields"]:
        raise ValueError("PROTOCOL_DRAFT_INVALID: invalid=%s"
                         % readiness["invalid_fields"])
    repeat = copy.deepcopy(dict(draft["repeatability"]))
    condition_definition = copy.deepcopy(dict(draft["conditions"], **{
        "prediction_interval_basis": draft["prediction_interval_basis"],
        "failure_location_prediction_method":
            draft["failure_location_prediction_method"],
        "aggregation_rule": draft["aggregation_rule"],
        "aggregation_source": draft.get("aggregation_source"),
        "candidate_families": draft["candidate_families"],
        "candidate_selection_rationale":
            draft["candidate_selection_rationale"],
        "candidate_cost": draft.get("candidate_cost"),
        "threshold_source": draft["threshold_source"],
        "unsealing": draft["unsealing"],
        "failure_handling": draft["failure_handling"],
    }))
    proto = ValidationProtocol.create(
        protocol_id=str(draft["protocol_id"]),
        condition_definition=condition_definition,
        channel_tolerances=copy.deepcopy(dict(draft["channel_tolerances"])),
        calibration_target_ids=list(draft["calibration_target_ids"]),
        validation_target_ids=list(draft["validation_target_ids"]),
        failure_mode_criteria=str(draft["failure_mode_criteria"]),
        repeatability=repeat,
        applicability_scope=str(draft["applicability_scope"]),
        registered_at=str(draft["registered_at"]),
        acceptance_rule=str(draft["aggregation_rule"]),
        development_sample_ids=list(draft.get("development_sample_ids") or []),
        validation_sample_ids=list(draft.get("validation_sample_ids") or []),
        selection_input_ids=list(draft.get("selection_input_ids") or []),
        requires_independence_check=True,
    )
    proto._draft_derived = True  # type: ignore[attr-defined]
    return proto


def require_valid_observations(records: Optional[Sequence[Mapping[str, Any]]]
                               ) -> List[Dict[str, Any]]:
    """Reject missing/empty/non-finite observations; never fabricate truth."""
    valid: List[Dict[str, Any]] = []
    for record in records or []:
        if not isinstance(record, Mapping):
            continue
        if _finite(record.get("value")) is None:
            continue
        if not record.get("channel"):
            continue
        valid.append(dict(record))
    if not valid:
        raise ValueError("NO_VALID_OBSERVATION: 未提供有效观测/预测输入；禁止虚构")
    return valid


__all__ = [
    "DRAFT_VERSION", "DRAFT_ID", "CHANNEL_TOLERANCE_KEYS",
    "SUPPORTED_AGGREGATION_RULES", "build_draft", "draft_readiness",
    "to_validation_protocol", "require_valid_observations",
]
