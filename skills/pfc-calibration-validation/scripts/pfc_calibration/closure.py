"""CV-PR6 real-PFC closed-loop contracts and state-machine skeleton (R2 §8).

This module is the OFFLINE contract layer only: it records candidates, user
decisions, execution permits, run receipts, run-quality classification,
preregistered independent-validation protocols and the three-level evidence
stage transitions. It NEVER starts PFC, never fabricates a receipt and never
auto-promotes evidence:

  SURROGATE_PREDICTED -> PFC_VERIFIED
      requires a real run receipt (tool_task_id + data_ref + metrics hash),
      quality NORMAL_CONVERGED and an approved audit; synthetic/mock refs are
      rejected by the spec-contract evidence guard.
  PFC_VERIFIED -> SCIENTIFICALLY_VALIDATED
      requires a preregistered independent-validation protocol that was
      REGISTERED AND LOCKED BEFORE the run was executed, with every clause
      (channel tolerances, failure-mode criteria, repeatability, applicability
      scope) satisfied; otherwise the status stays PFC_VERIFIED and the ledger
      records VALIDATION_FAILED / NOT_VERIFIED. Frozen remains a user decision.

Run quality follows the R2 five-class table; only audited NORMAL_CONVERGED
runs may backflow into training data. Uncertain quality defaults to no
backflow. Historical snapshots are never overwritten.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from datetime import datetime, timezone
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional

from .spec_contracts import (
    TargetUse,
    assert_target_isolation,
    promote_evidence,
    EvidenceLabel,
)

CONTRACT_VERSION = "cc06-1.3"


class EvidenceStage(str, Enum):
    """R2 §8 three-level evidence stages; transitions are guarded."""

    SURROGATE_PREDICTED = "SURROGATE_PREDICTED"
    PFC_VERIFIED = "PFC_VERIFIED"
    SCIENTIFICALLY_VALIDATED = "SCIENTIFICALLY_VALIDATED"


class RunQuality(str, Enum):
    """R2 §8.2.1 five-class real-run quality classification."""

    NORMAL_CONVERGED = "NORMAL_CONVERGED"
    METRIC_EXTRACTION_FAILED = "METRIC_EXTRACTION_FAILED"
    NUMERICAL_INSTABILITY = "NUMERICAL_INSTABILITY"
    CONFIG_INCONSISTENT = "CONFIG_INCONSISTENT"
    FAILURE_MODE_ANOMALY = "FAILURE_MODE_ANOMALY"


# backflow policy: quality class -> rule (R2 §8.2.1)
BACKFLOW_POLICY: Dict[str, str] = {
    RunQuality.NORMAL_CONVERGED.value: "ALLOWED_AFTER_AUDIT",
    RunQuality.METRIC_EXTRACTION_FAILED.value: "NOT_ALLOWED_HOLD_FOR_EXTRACTION_FIX",
    RunQuality.NUMERICAL_INSTABILITY.value: "NOT_ALLOWED_FAULT_RECORD_ONLY",
    RunQuality.CONFIG_INCONSISTENT.value: "NOT_ALLOWED_WRONG_CONDITION_SYSTEM",
    RunQuality.FAILURE_MODE_ANOMALY.value: "MANUAL_REVIEW_REQUIRED",
}


def _canonical_hash(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False,
                   default=str).encode("utf-8")).hexdigest()


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_iso_timestamp(value: Any) -> Optional[datetime]:
    """Parse ISO-8601 timestamp to timezone-aware UTC; naive means UTC."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


_SUPPORTED_ACCEPTANCE_RULES = {"ALL_CHANNELS"}


def _content_from_binding(binding: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "protocol_id": binding.get("protocol_id"),
        "version": binding.get("version"),
        "condition_definition": binding.get("condition_definition"),
        "channel_tolerances": binding.get("channel_tolerances"),
        "acceptance_rule": binding.get("acceptance_rule"),
        "failure_mode_criteria": binding.get("failure_mode_criteria"),
        "repeatability": binding.get("repeatability"),
        "applicability_scope": binding.get("applicability_scope"),
        "calibration_target_ids": binding.get("calibration_target_ids"),
        "validation_target_ids": binding.get("validation_target_ids"),
        "development_sample_ids": binding.get("development_sample_ids"),
        "validation_sample_ids": binding.get("validation_sample_ids"),
        "selection_input_ids": binding.get("selection_input_ids"),
        "requires_independence_check": binding.get("requires_independence_check"),
        "registered_at": binding.get("registered_at"),
    }


def _protocol_snapshot(proto: "ValidationProtocol") -> Dict[str, Any]:
    """Independent snapshot of protocol content at binding/judgment time."""
    return {
        "protocol_id": proto.protocol_id,
        "version": proto.version,
        "protocol_hash": proto.protocol_hash,
        "locked": proto.locked,
        "registered_at": proto.registered_at,
        "condition_definition": copy.deepcopy(proto.condition_definition),
        "channel_tolerances": copy.deepcopy(proto.channel_tolerances),
        "acceptance_rule": proto.acceptance_rule,
        "failure_mode_criteria": proto.failure_mode_criteria,
        "repeatability": copy.deepcopy(proto.repeatability),
        "applicability_scope": proto.applicability_scope,
        "calibration_target_ids": list(proto.calibration_target_ids),
        "validation_target_ids": list(proto.validation_target_ids),
        "development_sample_ids": list(proto.development_sample_ids),
        "validation_sample_ids": list(proto.validation_sample_ids),
        "selection_input_ids": list(proto.selection_input_ids),
        "requires_independence_check": bool(proto.requires_independence_check),
        "revision_history": copy.deepcopy(proto.revision_history),
    }


# ---------------------------------------------------------------------------
# CC06 identity / independence contract (synthetic ids allowed for tests)
# ---------------------------------------------------------------------------

@dataclass
class SampleIdentity:
    """Distinguishes material batch, physical specimen, test condition and raw
    data source.  Different specimens of the same batch may be split across
    development and validation; the same specimen or the same raw data under
    another name may not.
    """

    sample_id: str
    material_batch_id: str = ""
    physical_specimen_id: str = ""
    test_condition_id: str = ""
    raw_source_ref: str = ""
    raw_data_sha256: str = ""
    data_origin: str = "UNKNOWN"        # SYNTHETIC / REAL_PFC / ...


class IndependenceRegistry:
    """Checks development/validation independence and records evidence gaps.

    Rules:
      - same physical_specimen_id on both sides -> SPECIMEN_REUSED
        (even when sample_id differs, i.e. renamed reuse);
      - same non-empty raw_data_sha256 or raw_source_ref on both sides ->
        RAW_DATA_REUSED;
      - validation ids listed as selection inputs ->
        VALIDATION_TRUTH_USED_IN_SELECTION;
      - missing required identity fields -> INDEPENDENCE_UNPROVEN (gaps are
        reported, never silently passed);
      - same material_batch_id with different specimens and different raw
        sources is allowed and reported as same-batch pairing.
    """

    def __init__(self) -> None:
        self.samples: Dict[str, SampleIdentity] = {}

    def register(self, identity: SampleIdentity) -> None:
        if not identity.sample_id:
            raise ValueError("identity 必须有 sample_id")
        if identity.sample_id in self.samples:
            raise ValueError("sample_id 已登记: %s" % identity.sample_id)
        self.samples[identity.sample_id] = identity

    def _gaps(self, identity: SampleIdentity) -> List[str]:
        missing: List[str] = []
        for field in ("material_batch_id", "physical_specimen_id",
                      "test_condition_id"):
            if not getattr(identity, field):
                missing.append(field)
        if not identity.raw_source_ref and not identity.raw_data_sha256:
            missing.append("raw_source_ref_or_raw_data_sha256")
        return missing

    def check_split(self, development_ids: List[str], validation_ids: List[str],
                    selection_input_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        dev_ids = [str(i) for i in development_ids]
        val_ids = [str(i) for i in validation_ids]
        selection_ids = [str(i) for i in (selection_input_ids or [])]
        conflicts: List[Dict[str, Any]] = []
        gaps: List[Dict[str, Any]] = []
        if not dev_ids:
            gaps.append({"sample_id": None, "missing_fields": ["development_ids"],
                         "detail": "开发组为空，缺少独立性证据"})
        if not val_ids:
            gaps.append({"sample_id": None, "missing_fields": ["validation_ids"],
                         "detail": "独立验证组为空，缺证"})
        for sid in dev_ids + val_ids + selection_ids:
            ident = self.samples.get(sid)
            if ident is None:
                gaps.append({"sample_id": sid,
                             "missing_fields": ["identity_not_registered"],
                             "detail": "未登记身份，独立性无法证明"})
                continue
            missing = self._gaps(ident)
            if missing:
                gaps.append({"sample_id": sid, "missing_fields": missing})
        dev = [self.samples[i] for i in dev_ids if i in self.samples]
        val = [self.samples[i] for i in val_ids if i in self.samples]
        for a in dev:
            for b in val:
                if (a.physical_specimen_id and b.physical_specimen_id
                        and a.physical_specimen_id == b.physical_specimen_id):
                    conflicts.append({
                        "code": "SPECIMEN_REUSED",
                        "development_sample": a.sample_id,
                        "validation_sample": b.sample_id,
                        "physical_specimen_id": a.physical_specimen_id,
                        "detail": "同一物理试件跨开发/验证（含换名复用）"})
                same_sha = (a.raw_data_sha256 and b.raw_data_sha256
                            and a.raw_data_sha256 == b.raw_data_sha256)
                same_ref = (a.raw_source_ref and b.raw_source_ref
                            and a.raw_source_ref == b.raw_source_ref)
                if same_sha or same_ref:
                    conflicts.append({
                        "code": "RAW_DATA_REUSED",
                        "development_sample": a.sample_id,
                        "validation_sample": b.sample_id,
                        "detail": "同一原始数据来源/哈希跨开发/验证（含换名复用）"})
        # selection inputs must also be checked by registered identity,
        # physical specimen, raw source and data digest (renamed leakage)
        selection_registered = [self.samples[i] for i in selection_ids
                                if i in self.samples]
        leaked_ids: List[str] = []
        for sel in selection_registered:
            matched: List[str] = []
            for b in val:
                if sel.sample_id == b.sample_id:
                    matched.append(b.sample_id)
                elif (sel.physical_specimen_id and b.physical_specimen_id
                      and sel.physical_specimen_id == b.physical_specimen_id):
                    matched.append(b.sample_id)
                elif ((sel.raw_data_sha256 and b.raw_data_sha256
                       and sel.raw_data_sha256 == b.raw_data_sha256)
                      or (sel.raw_source_ref and b.raw_source_ref
                          and sel.raw_source_ref == b.raw_source_ref)):
                    matched.append(b.sample_id)
            if matched:
                leaked_ids.extend(matched)
                if sel.sample_id in val_ids:
                    leaked_ids.append(sel.sample_id)
                    continue
                conflicts.append({
                    "code": "VALIDATION_TRUTH_USED_IN_SELECTION",
                    "selection_sample": sel.sample_id,
                    "validation_sample_ids": sorted(set(matched)),
                    "physical_specimen_id": sel.physical_specimen_id,
                    "detail": "筛选输入按身份/试件/原始来源/数据摘要与验证样本重合（换名泄漏）"})
        direct_leak = sorted({i for i in selection_ids if i in set(val_ids)})
        if direct_leak:
            leaked_ids.extend(direct_leak)
        leaked = sorted(set(leaked_ids) | set(direct_leak))
        if leaked and not any(c["code"] == "VALIDATION_TRUTH_USED_IN_SELECTION"
                              for c in conflicts):
            conflicts.append({
                "code": "VALIDATION_TRUTH_USED_IN_SELECTION",
                "validation_sample_ids": leaked,
                "detail": "验证真值/验证样本参与了候选或参数选择"})
        same_batch = [
            {"development_sample": a.sample_id, "validation_sample": b.sample_id,
             "material_batch_id": a.material_batch_id}
            for a in dev for b in val
            if a.material_batch_id and a.material_batch_id == b.material_batch_id
            and a.physical_specimen_id != b.physical_specimen_id]
        if conflicts:
            status, allowed = "REUSE_OR_LEAKAGE_DETECTED", False
        elif gaps:
            status, allowed = "INDEPENDENCE_UNPROVEN", False
        else:
            status, allowed = "INDEPENDENT", True
        return {
            "status": status,
            "allowed": allowed,
            "conflicts": conflicts,
            "evidence_gaps": gaps,
            "same_batch_pairs": same_batch,
            "rule_note": ("same material batch with different physical "
                          "specimens and different raw sources is allowed; "
                          "same specimen or same raw data is not; development "
                          "and validation groups must both have evidence and "
                          "selection inputs are checked for renamed leakage"),
        }

def assert_split_independence(registry: IndependenceRegistry,
                              development_ids: List[str],
                              validation_ids: List[str],
                              selection_input_ids: Optional[List[str]] = None
                              ) -> Dict[str, Any]:
    """Raise unless the split is provably independent (no silent pass)."""
    result = registry.check_split(development_ids, validation_ids,
                                  selection_input_ids)
    if not result["allowed"]:
        raise ValueError("独立性检查未通过: %s conflicts=%s gaps=%s"
                         % (result["status"], result["conflicts"],
                            result["evidence_gaps"]))
    return result


# ---------------------------------------------------------------------------
# data contracts
# ---------------------------------------------------------------------------

@dataclass
class ModelConditionSnapshot:
    """Model-condition fingerprint the run config must match exactly."""

    pfc_version: str
    dimension: str                      # "2D" / "3D", unique per system
    contact_model: str
    particle_generation: str
    condition_fingerprint: str
    dataset_id: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "pfc_version": self.pfc_version, "dimension": self.dimension,
            "contact_model": self.contact_model,
            "particle_generation": self.particle_generation,
            "condition_fingerprint": self.condition_fingerprint,
            "dataset_id": self.dataset_id,
        }


@dataclass
class OperationPermit:
    """Execution authorization. Approving parameters is NOT approving a run:
    a separate OPERATION_PERMIT with scope REAL_PFC_EXECUTION is mandatory."""

    permit_id: str
    operator: str
    decision: str                       # "APPROVED" / "REJECTED"
    scope: str = "REAL_PFC_EXECUTION"
    parameter_snapshot_hash: str = ""
    condition_fingerprint: str = ""
    issued_at: str = ""

    def __post_init__(self) -> None:
        if self.decision not in ("APPROVED", "REJECTED"):
            raise ValueError("许可决定只能是 APPROVED / REJECTED")
        if self.scope != "REAL_PFC_EXECUTION":
            raise ValueError("许可 scope 必须是 REAL_PFC_EXECUTION")


@dataclass
class RunReceipt:
    """Real run receipt from HL. Missing provenance fields stay UNKNOWN and
    make the record non-promotable; they are never fabricated."""

    tool_task_id: str
    data_ref: str
    data_sha256: str
    pfc_version: str
    dimension: str
    contact_model: str
    parameter_snapshot: Dict[str, float]
    executed_at: str
    seed: Optional[int] = None
    converged: bool = False
    numerical_stable: bool = True
    metrics: Dict[str, float] = field(default_factory=dict)
    metrics_hash: str = ""
    failure_mode: str = ""              # SV-derived failure-mode descriptor
    failure_mode_normal: bool = True
    provenance_complete: bool = True


@dataclass
class ValidationProtocol:
    """Preregistered independent-validation protocol (R2 §8.2.2).

    Registered and locked BEFORE any validation result is seen; locked content
    is immutable. A revision creates a new version and never retroactively
    re-judges historical results.
    """

    protocol_id: str
    version: int
    condition_definition: Dict[str, Any]
    channel_tolerances: Dict[str, float]
    acceptance_rule: str = "ALL_CHANNELS"
    failure_mode_criteria: str = ""
    repeatability: Dict[str, Any] = field(default_factory=dict)
    applicability_scope: str = ""
    calibration_target_ids: List[str] = field(default_factory=list)
    validation_target_ids: List[str] = field(default_factory=list)
    registered_at: str = ""
    locked: bool = False
    protocol_hash: str = ""
    revision_history: List[Dict[str, Any]] = field(default_factory=list)
    development_sample_ids: List[str] = field(default_factory=list)
    validation_sample_ids: List[str] = field(default_factory=list)
    selection_input_ids: List[str] = field(default_factory=list)
    requires_independence_check: bool = False

    @classmethod
    def create(cls, protocol_id: str, condition_definition: Mapping[str, Any],
               channel_tolerances: Mapping[str, float],
               calibration_target_ids: List[str],
               validation_target_ids: List[str],
               failure_mode_criteria: str = "",
               repeatability: Optional[Mapping[str, Any]] = None,
               applicability_scope: str = "",
               registered_at: str = "",
               acceptance_rule: str = "ALL_CHANNELS",
               development_sample_ids: Optional[List[str]] = None,
               validation_sample_ids: Optional[List[str]] = None,
               selection_input_ids: Optional[List[str]] = None,
               requires_independence_check: bool = False) -> "ValidationProtocol":
        """Create a protocol; target isolation between calibration and
        independent-validation conditions is asserted at creation time."""
        if acceptance_rule not in _SUPPORTED_ACCEPTANCE_RULES:
            raise ValueError("UNSUPPORTED_ACCEPTANCE_RULE: %s" % acceptance_rule)
        if not isinstance(channel_tolerances, Mapping) or not channel_tolerances:
            raise ValueError("EMPTY_CHANNEL_CRITERIA: 至少需要一个锁定判据通道")
        tolerances: Dict[str, float] = {}
        for key, value in channel_tolerances.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("INVALID_CHANNEL_KEY: %r" % (key,))
            number = _finite_number(value)
            if number is None or number <= 0.0:
                raise ValueError(
                    "INVALID_CHANNEL_TOLERANCE: %s=%r (must be finite and > 0)"
                    % (key, value))
            tolerances[key] = number
        repeat = copy.deepcopy(dict(repeatability or {}))
        if "n_repeats" in repeat:
            n_rep = repeat["n_repeats"]
            if (isinstance(n_rep, bool) or not isinstance(n_rep, int)
                    or n_rep < 1):
                raise ValueError(
                    "INVALID_REPEATABILITY_N_REPEATS: %r" % (n_rep,))
        if "allowed_dispersion" in repeat:
            disp = _finite_number(repeat["allowed_dispersion"])
            if disp is None or disp < 0.0:
                raise ValueError(
                    "INVALID_REPEATABILITY_DISPERSION: %r"
                    % (repeat["allowed_dispersion"],))
        if registered_at is None:
            registered_at = ""
        if not isinstance(registered_at, str):
            raise ValueError("INVALID_REGISTERED_AT: %r" % (registered_at,))
        if registered_at and _parse_iso_timestamp(registered_at) is None:
            raise ValueError("INVALID_REGISTERED_AT: %r" % (registered_at,))
        if not isinstance(requires_independence_check, bool):
            raise ValueError("INVALID_REQUIRES_INDEPENDENCE_CHECK: %r"
                             % (requires_independence_check,))
        summary = assert_target_isolation(
            [TargetUse(t, "calibration") for t in calibration_target_ids]
            + [TargetUse(t, "validation") for t in validation_target_ids])
        proto = cls(
            protocol_id=protocol_id, version=1,
            condition_definition=copy.deepcopy(dict(condition_definition)),
            channel_tolerances=tolerances,
            acceptance_rule=acceptance_rule,
            failure_mode_criteria=failure_mode_criteria,
            repeatability=copy.deepcopy(repeat),
            applicability_scope=applicability_scope,
            calibration_target_ids=list(summary["calibration"]),
            validation_target_ids=list(summary["validation"]),
            registered_at=registered_at,
            development_sample_ids=[str(i) for i in (development_sample_ids or [])],
            validation_sample_ids=[str(i) for i in (validation_sample_ids or [])],
            selection_input_ids=[str(i) for i in (selection_input_ids or [])],
            requires_independence_check=requires_independence_check)
        return proto

    def _validate_lock_content(self) -> None:
        """Recheck every lockable rule on create/revise/re-lock."""
        if self.acceptance_rule not in _SUPPORTED_ACCEPTANCE_RULES:
            raise ValueError("UNSUPPORTED_ACCEPTANCE_RULE: %s"
                             % self.acceptance_rule)
        if (not isinstance(self.channel_tolerances, Mapping)
                or not self.channel_tolerances):
            raise ValueError("EMPTY_CHANNEL_CRITERIA: 锁定协议至少需要一个判据通道")
        tolerances: Dict[str, float] = {}
        for key, value in self.channel_tolerances.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("INVALID_CHANNEL_KEY: %r" % (key,))
            number = _finite_number(value)
            if number is None or number <= 0.0:
                raise ValueError(
                    "INVALID_CHANNEL_TOLERANCE: %s=%r (must be finite and > 0)"
                    % (key, value))
            tolerances[key] = number
        self.channel_tolerances = tolerances
        if self.repeatability is None:
            self.repeatability = {}
        if not isinstance(self.repeatability, Mapping):
            raise ValueError("INVALID_REPEATABILITY: %r" % (self.repeatability,))
        repeat = copy.deepcopy(dict(self.repeatability))
        if "n_repeats" in repeat:
            n_rep = repeat["n_repeats"]
            if (isinstance(n_rep, bool) or not isinstance(n_rep, int)
                    or n_rep < 1):
                raise ValueError(
                    "INVALID_REPEATABILITY_N_REPEATS: %r" % (n_rep,))
        if "allowed_dispersion" in repeat:
            disp = _finite_number(repeat["allowed_dispersion"])
            if disp is None or disp < 0.0:
                raise ValueError(
                    "INVALID_REPEATABILITY_DISPERSION: %r"
                    % (repeat["allowed_dispersion"],))
        self.repeatability = repeat
        if self.registered_at is None:
            self.registered_at = ""
        if not isinstance(self.registered_at, str):
            raise ValueError("INVALID_REGISTERED_AT: %r" % (self.registered_at,))
        if self.registered_at and _parse_iso_timestamp(self.registered_at) is None:
            raise ValueError("INVALID_REGISTERED_AT: %r" % (self.registered_at,))
        if not isinstance(self.requires_independence_check, bool):
            raise ValueError("INVALID_REQUIRES_INDEPENDENCE_CHECK: %r"
                             % (self.requires_independence_check,))
        if (getattr(self, "_draft_derived", False)
                and self.requires_independence_check is not True):
            raise ValueError(
                "MANDATORY_INDEPENDENCE_CHECK_CANNOT_BE_DISABLED: 草案协议必须"
                "保留强制独立性核查")

    def _verify_locked_integrity(self) -> None:
        if not self.locked:
            raise ValueError("协议未锁定")
        if (not self.protocol_hash
                or _canonical_hash(self.content()) != self.protocol_hash):
            raise ValueError(
                "LOCKED_PROTOCOL_TAMPERED: 锁定协议内容与摘要不一致，拒绝继续使用")

    def content(self) -> Dict[str, Any]:
        return {
            "protocol_id": self.protocol_id, "version": self.version,
            "condition_definition": self.condition_definition,
            "channel_tolerances": self.channel_tolerances,
            "acceptance_rule": self.acceptance_rule,
            "failure_mode_criteria": self.failure_mode_criteria,
            "repeatability": self.repeatability,
            "applicability_scope": self.applicability_scope,
            "calibration_target_ids": self.calibration_target_ids,
            "validation_target_ids": self.validation_target_ids,
            "development_sample_ids": self.development_sample_ids,
            "validation_sample_ids": self.validation_sample_ids,
            "selection_input_ids": self.selection_input_ids,
            "requires_independence_check": self.requires_independence_check,
            "registered_at": self.registered_at,
        }

    def lock(self) -> str:
        """Lock the protocol and record its content hash; irreversible."""
        self._validate_lock_content()
        if self.locked:
            self._verify_locked_integrity()
            return self.protocol_hash
        self.protocol_hash = _canonical_hash(self.content())
        self.locked = True
        return self.protocol_hash

    def revise(self, reason: str, registered_at: str = "") -> "ValidationProtocol":
        """Create a NEW version; the old protocol object stays untouched."""
        if not self.locked:
            raise ValueError("未锁定协议不得修订；请先 lock() 再 revise()")
        self._verify_locked_integrity()
        if not isinstance(registered_at, str):
            if registered_at is None:
                registered_at = ""
            else:
                raise ValueError("INVALID_REGISTERED_AT: %r" % (registered_at,))
        if registered_at and _parse_iso_timestamp(registered_at) is None:
            raise ValueError("INVALID_REGISTERED_AT: %r" % (registered_at,))
        new = copy.deepcopy(self)
        new.version = self.version + 1
        new.locked = False
        new.protocol_hash = ""
        new.registered_at = registered_at
        new.revision_history = self.revision_history + [{
            "from_version": self.version, "from_hash": self.protocol_hash,
            "reason": str(reason), "note": "修订不追溯改判历史结果",
        }]
        return new

    def move_validation_to_development(
        self, target_ids: List[str], new_validation_target_ids: List[str],
        reason: str, registered_at: str = "") -> "ValidationProtocol":
        """Move validation targets into development and require a NEW holdout.

        Creates a NEW locked-able version; the old protocol object (hash,
        target lists, revision history) is never mutated, so historical
        decisions remain attached to the old version.  Moved targets cannot be
        reused as the new validation holdout (target isolation is asserted).
        """
        if not self.locked:
            raise ValueError("未锁定协议不得将验证数据转为开发数据；请先 lock()")
        self._verify_locked_integrity()
        if not isinstance(registered_at, str):
            if registered_at is None:
                registered_at = ""
            else:
                raise ValueError("INVALID_REGISTERED_AT: %r" % (registered_at,))
        if registered_at and _parse_iso_timestamp(registered_at) is None:
            raise ValueError("INVALID_REGISTERED_AT: %r" % (registered_at,))
        if not target_ids:
            raise ValueError("必须指明要转为开发数据的验证目标")
        moving = {str(t) for t in target_ids}
        current_val = set(self.validation_target_ids)
        if not moving <= current_val:
            raise ValueError("目标不在当前验证目标列表中: %s"
                             % sorted(moving - current_val))
        if not new_validation_target_ids:
            raise ValueError("验证数据转为开发数据后必须提供新的留出验证组")
        new_targets = [str(t) for t in new_validation_target_ids]
        if len(set(new_targets)) != len(new_targets):
            raise ValueError("新的留出验证组包含重复目标")
        old_val_set = set(self.validation_target_ids)
        reused = sorted(set(new_targets) & old_val_set)
        if reused:
            raise ValueError(
                "新的留出验证组不得复用旧验证成员（含剩余成员重新列举）: %s"
                % reused)
        cal_set = set(self.calibration_target_ids)
        overlap_cal = sorted(set(new_targets) & cal_set)
        if overlap_cal:
            raise ValueError("新的留出验证组与校准目标重合: %s" % overlap_cal)
        remaining_validation = [t for t in self.validation_target_ids
                                if t not in moving]
        combined = (
            [TargetUse(t, "calibration")
             for t in list(self.calibration_target_ids) + sorted(moving)]
            + [TargetUse(t, "validation")
               for t in remaining_validation + new_targets])
        summary = assert_target_isolation(combined)
        new = copy.deepcopy(self)
        new.version = self.version + 1
        new.locked = False
        new.protocol_hash = ""
        new.registered_at = registered_at
        new.calibration_target_ids = list(summary["calibration"])
        new.validation_target_ids = list(summary["validation"])
        new.revision_history = self.revision_history + [{
            "from_version": self.version, "from_hash": self.protocol_hash,
            "reason": str(reason),
            "moved_to_development": sorted(moving),
            "new_validation_target_ids": list(summary["validation"]),
            "note": ("验证数据转开发后旧判定保留；必须使用新留出组，"
                     "不得把已转开发的目标当新验证组"),
        }]
        return new


@dataclass
class TrialRequest:
    """A candidate forwarded to IT for decision (never auto-executed)."""

    request_id: str
    candidate_id: str
    parameters: Dict[str, float]
    condition: ModelConditionSnapshot
    model_id: str
    expected_responses: Dict[str, float]
    expected_intervals: Dict[str, float]
    uncertainty_source: str
    domain_status: str
    rationale: str
    parameter_snapshot_hash: str = ""
    stage: EvidenceStage = EvidenceStage.SURROGATE_PREDICTED
    status: str = "REQUESTED"           # REQUESTED/PARAMS_APPROVED/AUTHORIZED/REJECTED
    parameters_approved: Optional[bool] = None
    permit: Optional[OperationPermit] = None
    receipt: Optional[RunReceipt] = None
    quality: Optional[RunQuality] = None
    quality_reasons: List[str] = field(default_factory=list)
    audit_approved: bool = False
    validation_status: str = "NOT_VERIFIED"
    history: List[Dict[str, Any]] = field(default_factory=list)
    validation_protocol_binding: Optional[Dict[str, Any]] = None
    validation_attempts: List[Dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.parameter_snapshot_hash:
            self.parameter_snapshot_hash = _canonical_hash(self.parameters)

    def log(self, event: str, detail: Dict[str, Any]) -> None:
        self.history.append({"event": event, "detail": detail})


# ---------------------------------------------------------------------------
# run quality classification (R2 §8.2.1)
# ---------------------------------------------------------------------------

def classify_run_quality(receipt: RunReceipt,
                         request: TrialRequest) -> Dict[str, Any]:
    """Five-class quality classification; uncertain records default to
    non-backflow. Config consistency is checked first: a run whose dimension /
    contact model / PFC version / parameter snapshot differs from the model
    condition must never enter this data system's training set."""
    reasons: List[str] = []
    cfg_mismatch = []
    if receipt.dimension != request.condition.dimension:
        cfg_mismatch.append("dimension: %s != %s" % (
            receipt.dimension, request.condition.dimension))
    if receipt.contact_model != request.condition.contact_model:
        cfg_mismatch.append("contact_model: %s != %s" % (
            receipt.contact_model, request.condition.contact_model))
    if receipt.pfc_version != request.condition.pfc_version:
        cfg_mismatch.append("pfc_version: %s != %s" % (
            receipt.pfc_version, request.condition.pfc_version))
    snap_hash = _canonical_hash(receipt.parameter_snapshot)
    if snap_hash != request.parameter_snapshot_hash:
        cfg_mismatch.append("parameter_snapshot_hash mismatch")
    if cfg_mismatch:
        return {"quality": RunQuality.CONFIG_INCONSISTENT,
                "reasons": ["运行配置与模型条件指纹不一致: %s" % "; ".join(cfg_mismatch)],
                "provenance_complete": receipt.provenance_complete}
    if not receipt.converged or not receipt.numerical_stable:
        reasons.append("数值不稳定或未收敛（无稳定求解）")
        return {"quality": RunQuality.NUMERICAL_INSTABILITY,
                "reasons": reasons,
                "provenance_complete": receipt.provenance_complete}
    if not receipt.metrics or receipt.metrics_hash == "":
        reasons.append("运行完成但 SV 指标提取失败/不完整")
        return {"quality": RunQuality.METRIC_EXTRACTION_FAILED,
                "reasons": reasons,
                "provenance_complete": receipt.provenance_complete}
    if not receipt.failure_mode_normal:
        reasons.append("破坏模式与协议/物理预期异常；保留记录等待人工审核")
        return {"quality": RunQuality.FAILURE_MODE_ANOMALY,
                "reasons": reasons,
                "provenance_complete": receipt.provenance_complete}
    reasons.append("正常收敛且指标完整")
    return {"quality": RunQuality.NORMAL_CONVERGED, "reasons": reasons,
            "provenance_complete": receipt.provenance_complete}


def backflow_decision(quality: RunQuality,
                      audit_approved: bool = False,
                      manual_review: Optional[str] = None) -> Dict[str, Any]:
    """Backflow-into-training decision per the R2 quality table. Ambiguous
    cases default to NOT allowed."""
    rule = BACKFLOW_POLICY[quality.value]
    allowed = False
    status = rule
    reason = ""
    if quality is RunQuality.NORMAL_CONVERGED:
        if audit_approved:
            allowed, status = True, "ALLOWED"
            reason = "质量审核通过；允许回流训练集（保留旧版本快照）"
        else:
            status = "PENDING_AUDIT"
            reason = "质量分类正常但审核未通过，暂不回流"
    elif quality is RunQuality.FAILURE_MODE_ANOMALY:
        if manual_review == "INCLUDE":
            allowed, status = True, "ALLOWED_BY_MANUAL_REVIEW"
            reason = "人工审核后明确纳入"
        elif manual_review == "EXCLUDE":
            status = "EXCLUDED_BY_MANUAL_REVIEW"
            reason = "人工审核后排除；记录保留"
        else:
            reason = "等待人工审核；默认不回流"
    else:
        reason = "该质量分类不允许作为物理响应回流；仅保留记录"
    return {"allowed": allowed, "status": status, "reason": reason,
            "policy_rule": rule, "quality": quality.value}


# ---------------------------------------------------------------------------
# ledger: the offline closed-loop state machine
# ---------------------------------------------------------------------------

class ClosureLedger:
    """Records candidates, decisions, permits, receipts and stage transitions.

    The ledger never executes anything and never invents missing evidence:
    without authorization a request stays pending; without a receipt a
    candidate stays SURROGATE_PREDICTED; without a locked preregistered
    protocol a PFC_VERIFIED record cannot be validated.
    """

    def __init__(self) -> None:
        self.requests: Dict[str, TrialRequest] = {}
        self.protocols: Dict[str, ValidationProtocol] = {}
        self.protocol_history: Dict[str, List[ValidationProtocol]] = {}
        self.independence_checks: List[Dict[str, Any]] = []
        self._protocol_snapshots: Dict[tuple, ValidationProtocol] = {}
        self.events: List[Dict[str, Any]] = []

    # -- candidate -> trial request ----------------------------------------
    def create_trial_request(self, request_id: str, candidate_id: str,
                             parameters: Mapping[str, float],
                             condition: ModelConditionSnapshot,
                             model_id: str,
                             expected_responses: Mapping[str, float],
                             expected_intervals: Optional[Mapping[str, float]] = None,
                             uncertainty_source: str = "INTERVAL_BOUND_CONSERVATIVE",
                             domain_status: str = "IN_DOMAIN",
                             rationale: str = "") -> TrialRequest:
        if request_id in self.requests:
            raise ValueError("request_id 已存在: %s" % request_id)
        req = TrialRequest(
            request_id=request_id, candidate_id=candidate_id,
            parameters={str(k): float(v) for k, v in parameters.items()},
            condition=condition, model_id=model_id,
            expected_responses={str(k): float(v)
                                for k, v in expected_responses.items()},
            expected_intervals={str(k): float(v) for k, v
                                in (expected_intervals or {}).items()},
            uncertainty_source=str(uncertainty_source),
            domain_status=str(domain_status), rationale=str(rationale))
        req.log("CREATE_REQUEST", {"stage": req.stage.value,
                                   "note": "候选仅代理预测；交 IT 审批，不自动执行"})
        self.requests[request_id] = req
        self.events.append({"event": "CREATE_REQUEST", "request_id": request_id})
        return req

    # -- two-step authorization --------------------------------------------
    def approve_parameters(self, request_id: str, approved: bool,
                           operator: str) -> TrialRequest:
        req = self._get(request_id)
        req.parameters_approved = bool(approved)
        req.status = "PARAMS_APPROVED" if approved else "REJECTED"
        req.log("APPROVE_PARAMETERS", {"approved": bool(approved),
                                       "operator": operator,
                                       "note": "批准参数不等于批准运行；"
                                               "运行需单独 OPERATION_PERMIT"})
        self.events.append({"event": "APPROVE_PARAMETERS",
                            "request_id": request_id})
        return req

    def issue_operation_permit(self, request_id: str,
                               permit: OperationPermit) -> TrialRequest:
        req = self._get(request_id)
        if req.permit is not None:
            raise ValueError("该请求已有执行许可，不得重复签发")
        if req.parameters_approved is not True:
            raise ValueError("未批准参数前不得签发执行许可（两步授权）")
        if permit.parameter_snapshot_hash != req.parameter_snapshot_hash:
            raise ValueError("许可的参数快照哈希与请求不一致")
        if permit.condition_fingerprint != req.condition.condition_fingerprint:
            raise ValueError("许可的条件指纹与请求不一致")
        if permit.decision != "APPROVED":
            raise ValueError("仅 APPROVED 许可可以授权运行")
        req.permit = permit
        req.status = "AUTHORIZED"
        req.log("ISSUE_PERMIT", {"permit_id": permit.permit_id,
                                 "operator": permit.operator,
                                 "scope": permit.scope})
        self.events.append({"event": "ISSUE_PERMIT", "request_id": request_id})
        return req

    # -- run receipt ---------------------------------------------------------
    def record_run(self, request_id: str, receipt: RunReceipt) -> TrialRequest:
        req = self._get(request_id)
        if req.permit is None or req.status not in ("AUTHORIZED", "EXECUTED"):
            raise ValueError("无执行授权，不得记录真实运行结果")
        if not receipt.tool_task_id or not receipt.data_ref:
            raise ValueError("真实运行回执必须带 tool_task_id 与 data_ref")
        classification = classify_run_quality(receipt, req)
        req.receipt = receipt
        req.quality = classification["quality"]
        req.quality_reasons = classification["reasons"]
        req.status = "EXECUTED"
        req.log("RECORD_RUN", {"tool_task_id": receipt.tool_task_id,
                               "quality": req.quality.value,
                               "reasons": req.quality_reasons})
        self.events.append({"event": "RECORD_RUN", "request_id": request_id,
                            "quality": req.quality.value})
        return req

    # -- evidence stage promotion --------------------------------------------
    def promote(self, request_id: str, target: EvidenceStage) -> TrialRequest:
        req = self._get(request_id)
        if target is EvidenceStage.PFC_VERIFIED:
            self._promote_to_pfc_verified(req)
        elif target is EvidenceStage.SCIENTIFICALLY_VALIDATED:
            self._promote_to_validated(req)
        else:
            raise ValueError("不能提升到 %s（该级为起点级）" % target.value)
        req.log("PROMOTE", {"target": target.value, "stage": req.stage.value})
        self.events.append({"event": "PROMOTE", "request_id": request_id,
                            "target": target.value})
        return req

    def _promote_to_pfc_verified(self, req: TrialRequest) -> None:
        if req.stage is not EvidenceStage.SURROGATE_PREDICTED:
            raise ValueError("只有 SURROGATE_PREDICTED 可提升为 PFC_VERIFIED")
        receipt = req.receipt
        if receipt is None:
            raise ValueError("缺少真实运行回执，不得离开 SURROGATE_PREDICTED")
        if req.quality is not RunQuality.NORMAL_CONVERGED:
            raise ValueError("运行质量分类为 %s，不得提升为 PFC_VERIFIED"
                             % (req.quality.value if req.quality else "UNKNOWN"))
        if not receipt.provenance_complete:
            raise ValueError("运行回执溯源字段不完整，不得提升为 PFC_VERIFIED")
        if not req.audit_approved:
            raise ValueError("质量审核未通过，不得提升为 PFC_VERIFIED")
        # spec-contract guard: real refs required, synthetic/mock refs rejected
        promote_evidence(EvidenceLabel.TESTED_NOT_REAL_ENV,
                         EvidenceLabel.REAL_PFC_EXECUTED,
                         real_run_refs=[receipt.tool_task_id, receipt.data_ref])
        req.stage = EvidenceStage.PFC_VERIFIED
        req.validation_status = "NOT_VERIFIED"

    def _bind_request_protocol(self, request_id: str,
                               proto: ValidationProtocol) -> None:
        """Bind a request to the protocol version/hash at association time.

        Existing bindings are never overwritten by a later revision.
        """
        req = self.requests.get(request_id)
        if req is None or not proto.locked:
            return
        if req.validation_protocol_binding is None:
            req.validation_protocol_binding = _protocol_snapshot(proto)

    def _find_current_protocol_for_request(
            self, request_id: str) -> Optional[ValidationProtocol]:
        for p in self.protocols.values():
            if request_id in getattr(p, "_request_ids", []):
                snap = self._protocol_snapshots.get((p.protocol_id, p.version))
                return snap if snap is not None else p
        return None

    def _promote_to_validated(self, req: TrialRequest) -> None:
        if req.stage is not EvidenceStage.PFC_VERIFIED:
            raise ValueError("只有 PFC_VERIFIED 可申请独立验证提升")
        if req.validation_status == "VALIDATION_FAILED":
            raise ValueError("该请求已判定 VALIDATION_FAILED；不得反复用验证"
                             "集调参直至通过，如需再验证请重新标定或新建请求")
        if req.receipt is None:
            raise ValueError("缺少真实运行回执")
        binding = req.validation_protocol_binding
        if binding is None:
            proto = self._find_current_protocol_for_request(req.request_id)
            if proto is None:
                raise ValueError("未登记预注册独立验证协议，不得升为 "
                                 "SCIENTIFICALLY_VALIDATED")
            if not proto.locked:
                raise ValueError("预注册协议未锁定，不得升为 SCIENTIFICALLY_VALIDATED")
            binding = _protocol_snapshot(proto)
            req.validation_protocol_binding = binding
        else:
            proto = None
        if not binding.get("locked"):
            raise ValueError("预注册协议未锁定，不得升为 SCIENTIFICALLY_VALIDATED")
        if not binding.get("protocol_hash"):
            raise ValueError("预注册协议缺少锁定摘要，不得升为 SCIENTIFICALLY_VALIDATED")
        if _canonical_hash(_content_from_binding(binding)) != binding.get("protocol_hash"):
            raise ValueError("LOCKED_PROTOCOL_TAMPERED: 绑定协议内容与锁定摘要不一致，"
                             "不得升为 SCIENTIFICALLY_VALIDATED")
        if binding.get("acceptance_rule") not in _SUPPORTED_ACCEPTANCE_RULES:
            raise ValueError("UNSUPPORTED_ACCEPTANCE_RULE: 绑定协议验收规则无效，"
                             "不得升为 SCIENTIFICALLY_VALIDATED")

        def fail_validation(detail: Mapping[str, Any], reason: str,
                            status: str = "VALIDATION_FAILED") -> None:
            entry = {
                "protocol_id": binding.get("protocol_id"),
                "version": binding.get("version"),
                "protocol_hash": binding.get("protocol_hash"),
                "status": status,
                "reason": reason,
            }
            entry.update(dict(detail))
            req.validation_attempts.append(entry)
            if status == "VALIDATION_FAILED":
                req.validation_status = "VALIDATION_FAILED"
                req.log("VALIDATION_FAILED", entry)
            else:
                req.log("VALIDATION_NOT_VERIFIED", entry)
            raise ValueError(reason)

        # registration must be provably BEFORE the run in a unified timezone
        executed_at = req.receipt.executed_at
        registered_at = binding.get("registered_at", "")
        if not registered_at:
            fail_validation({}, "预注册协议缺少登记时间，无法证明先于结果的预注册；"
                               "不得升为 SCIENTIFICALLY_VALIDATED",
                            status="NOT_VERIFIED")
        reg_dt = _parse_iso_timestamp(registered_at)
        if reg_dt is None:
            fail_validation({"registered_at": registered_at},
                            "INVALID_REGISTERED_AT: 登记时间无效，无法比较",
                            status="NOT_VERIFIED")
        exec_dt = _parse_iso_timestamp(executed_at)
        if exec_dt is None:
            fail_validation({"executed_at": executed_at},
                            "EXECUTION_TIME_MISSING_OR_INVALID: 运行时间缺失或无效，"
                            "无法证明预注册先于运行", status="NOT_VERIFIED")
        if not (reg_dt < exec_dt):
            fail_validation(
                {"registered_at_utc": reg_dt.isoformat(),
                 "executed_at_utc": exec_dt.isoformat()},
                "预注册协议登记时间晚于或等于运行时间：PREREGISTRATION_VIOLATION",
                status="NOT_VERIFIED")

        result = getattr(req, "_validation_result", None)
        if not isinstance(result, Mapping):
            fail_validation(
                {}, "缺少独立验证结果记录，验证状态保持 NOT_VERIFIED",
                status="NOT_VERIFIED")
        channel_entries = result.get("channel_errors", {})
        if not isinstance(channel_entries, Mapping):
            fail_validation({}, "验证通道结果格式无效，验证状态保持 NOT_VERIFIED",
                            status="NOT_VERIFIED")
        tolerances = binding.get("channel_tolerances", {})
        if not isinstance(tolerances, Mapping) or not tolerances:
            fail_validation(
                {"channel_tolerances": tolerances},
                "EMPTY_CHANNEL_CRITERIA: 锁定协议没有判据通道，不得升级",
                status="NOT_VERIFIED")
        measured = set(channel_entries)
        unmeasured = sorted(set(tolerances) - measured)
        extra = sorted(measured - set(tolerances))
        if extra:
            req.log("EXTRA_VALIDATION_CHANNELS", {
                "channels": extra,
                "note": "超出预注册协议的通道不计入验收，仅作附加诊断"})

        # numerically judge every LOCKED channel; non-criterion extra channels
        # never change the verdict; declared met conflicting with numbers never passes
        failed_channels: List[Dict[str, Any]] = []
        invalid_channels: List[Dict[str, Any]] = []
        for channel in sorted(tolerances):
            entry = channel_entries.get(channel)
            tol = _finite_number(tolerances.get(channel))
            if not isinstance(entry, Mapping):
                invalid_channels.append({"channel": channel,
                                         "reason": "CHANNEL_ENTRY_INVALID"})
                continue
            error = _finite_number(entry.get("error"))
            if tol is None or tol <= 0.0:
                invalid_channels.append({"channel": channel,
                                         "reason": "TOLERANCE_INVALID",
                                         "tolerance": tolerances.get(channel)})
                continue
            if error is None or error < 0.0:
                invalid_channels.append({"channel": channel,
                                         "reason": "ERROR_NOT_FINITE_OR_NEGATIVE",
                                         "error": entry.get("error")})
                continue
            numeric_met = error <= tol
            has_declared = "met" in entry and entry.get("met") is not None
            declared = entry.get("met")
            if has_declared and not isinstance(declared, bool):
                invalid_channels.append({
                    "channel": channel, "error": error, "tolerance": tol,
                    "declared_met": declared, "numeric_met": numeric_met,
                    "reason": "MET_FLAG_INVALID"})
                continue
            if has_declared and declared != numeric_met:
                failed_channels.append({
                    "channel": channel, "error": error, "tolerance": tol,
                    "declared_met": declared, "numeric_met": numeric_met,
                    "reason": "MET_NUMERIC_CONFLICT"})
                continue
            if not numeric_met or declared is False:
                failed_channels.append({
                    "channel": channel, "error": error, "tolerance": tol,
                    "declared_met": declared, "numeric_met": numeric_met,
                    "reason": "TOLERANCE_EXCEEDED"})
        clause_failures: List[Dict[str, Any]] = []
        invalid_clauses: List[Dict[str, Any]] = []
        for clause in ("repeatability_satisfied", "failure_mode_ok"):
            raw_value = result.get(clause)
            if not isinstance(raw_value, bool):
                invalid_clauses.append({"clause": clause,
                                        "value": raw_value,
                                        "reason": "NOT_STRICT_BOOLEAN"})
            elif raw_value is not True:
                clause_failures.append({"clause": clause, "value": raw_value})
        if failed_channels or clause_failures:
            failed_detail = {
                "failed_channels": failed_channels,
                "failed_clauses": clause_failures,
                "unmeasured_channels": unmeasured,
                "repeatability_satisfied": result.get("repeatability_satisfied"),
                "failure_mode_ok": result.get("failure_mode_ok"),
                "note": "验证失败如实输出，不自动放宽阈值"}
            if invalid_channels:
                failed_detail["invalid_channels"] = invalid_channels
            if invalid_clauses:
                failed_detail["invalid_clauses"] = invalid_clauses
            fail_validation(
                failed_detail,
                "独立验证未通过预注册协议全部条款：VALIDATION_FAILED",
                status="VALIDATION_FAILED")
        if unmeasured:
            detail = {"unmeasured_channels": unmeasured}
            if invalid_channels:
                detail["invalid_channels"] = invalid_channels
            if invalid_clauses:
                detail["invalid_clauses"] = invalid_clauses
            fail_validation(
                detail,
                "预注册协议通道未全部测量: %s；验证状态保持 "
                "NOT_VERIFIED，不得部分通过" % unmeasured,
                status="NOT_VERIFIED")
        if invalid_channels or invalid_clauses:
            fail_validation(
                {"invalid_channels": invalid_channels,
                 "invalid_clauses": invalid_clauses,
                 "note": "缺证/无效数值不得视为通过，状态保持 NOT_VERIFIED"},
                "验证通道或条款证据缺失/无效，状态保持 NOT_VERIFIED",
                status="NOT_VERIFIED")

        # rock UCS/BTS draft protocols cannot bypass the split-independence check
        if binding.get("requires_independence_check"):
            matching = [
                c for c in self.independence_checks
                if c.get("protocol_id") == binding.get("protocol_id")
                and c.get("version") == binding.get("version")
                and c.get("protocol_hash") == binding.get("protocol_hash")]
            locked_groups_ok = bool(matching) and all(
                list(c.get("development_ids", [])) == list(
                    binding.get("development_sample_ids", []))
                and list(c.get("validation_ids", [])) == list(
                    binding.get("validation_sample_ids", []))
                and list(c.get("selection_input_ids", [])) == list(
                    binding.get("selection_input_ids", []))
                for c in matching)
            conflicting = [
                c for c in matching
                if not (c.get("allowed") is True
                        and c.get("status") == "INDEPENDENT")]
            if not matching or not locked_groups_ok or conflicting:
                fail_validation(
                    {"independence_check": ("MISSING_OR_NOT_INDEPENDENT"
                                            if not matching else
                                            "CONFLICTING_OR_MISMATCHED_CHECK"),
                     "protocol_id": binding.get("protocol_id"),
                     "version": binding.get("version"),
                     "locked_groups_match": locked_groups_ok,
                     "conflicts": conflicting},
                    "协议要求开发/留出独立性核查且未证明当前锁定分组无冲突独立；"
                    "不得升为 SCIENTIFICALLY_VALIDATED",
                    status="NOT_VERIFIED")
        req.validation_attempts.append({
            "protocol_id": binding.get("protocol_id"),
            "version": binding.get("version"),
            "protocol_hash": binding.get("protocol_hash"),
            "status": "INDEPENDENTLY_VALIDATED",
        })
        req.stage = EvidenceStage.SCIENTIFICALLY_VALIDATED
        req.validation_status = "INDEPENDENTLY_VALIDATED"

    # -- validation protocol registration ------------------------------------
    def register_protocol(self, protocol: ValidationProtocol,
                          request_ids: Optional[List[str]] = None) -> ValidationProtocol:
        if protocol.locked:
            if (not protocol.protocol_hash
                    or _canonical_hash(protocol.content()) != protocol.protocol_hash):
                raise ValueError(
                    "LOCKED_PROTOCOL_TAMPERED: 协议内容与锁定摘要不一致，"
                    "登记/修订被拒绝")
        if protocol.protocol_id in self.protocols:
            existing = self.protocols[protocol.protocol_id]
            if not existing.locked:
                raise ValueError("protocol_id 已存在且未锁定；请先锁定再修订新版本")
            if protocol.version <= existing.version:
                raise ValueError(
                    "协议修订必须使用更高版本号（现有 v%d，收到 v%d）"
                    % (existing.version, protocol.version))
            if request_ids:
                protocol._request_ids = list(request_ids)  # type: ignore[attr-defined]
            elif hasattr(existing, "_request_ids"):
                protocol._request_ids = list(existing._request_ids)  # type: ignore[attr-defined]
            # archive the independent snapshot recorded at first registration;
            # mutating the old external object before revision cannot rewrite
            # history. If no snapshot exists, refuse a mutated old object.
            stored = self._protocol_snapshots.get(
                (existing.protocol_id, existing.version))
            if stored is not None:
                archive = copy.deepcopy(stored)
            else:
                existing._verify_locked_integrity()
                archive = copy.deepcopy(existing)
            self.protocol_history.setdefault(protocol.protocol_id, []).append(
                archive)
        elif request_ids:
            protocol._request_ids = list(request_ids)  # type: ignore[attr-defined]
        self._protocol_snapshots[(protocol.protocol_id, protocol.version)] = (
            copy.deepcopy(protocol))
        self.protocols[protocol.protocol_id] = protocol
        bind_source = self._protocol_snapshots[
            (protocol.protocol_id, protocol.version)]
        for rid in getattr(protocol, "_request_ids", []):
            self._bind_request_protocol(rid, bind_source)
        self.events.append({"event": "REGISTER_PROTOCOL",
                            "protocol_id": protocol.protocol_id,
                            "version": protocol.version,
                            "locked": protocol.locked})
        return protocol

    def check_protocol_independence(
            self, protocol_id: str, registry: IndependenceRegistry,
            development_ids: Optional[List[str]] = None,
            validation_ids: Optional[List[str]] = None,
            selection_input_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        """Run and record the split-independence check for a locked protocol.

        The three split groups are always the LOCKED groups; callers cannot
        replace, omit or shrink them. Conflicting checks remain on record so
        an older success cannot mask a later leakage finding.
        """
        if protocol_id not in self.protocols:
            raise KeyError("未知 protocol_id: %s" % protocol_id)
        proto = self.protocols[protocol_id]
        if not proto.locked:
            raise ValueError("未锁定协议不得登记独立性核查")
        source = self._protocol_snapshots.get(
            (proto.protocol_id, proto.version), proto)
        if (not source.protocol_hash
                or _canonical_hash(source.content()) != source.protocol_hash):
            raise ValueError("LOCKED_PROTOCOL_TAMPERED: 登记快照与锁定摘要不一致")
        snapshot = _protocol_snapshot(source)
        locked_dev = list(snapshot["development_sample_ids"])
        locked_val = list(snapshot["validation_sample_ids"])
        locked_sel = list(snapshot["selection_input_ids"])
        overrides = (
            ("development_ids", development_ids, locked_dev),
            ("validation_ids", validation_ids, locked_val),
            ("selection_input_ids", selection_input_ids, locked_sel))
        for label, provided, locked in overrides:
            if provided is None:
                continue
            candidate = [str(i) for i in provided]
            if sorted(candidate) != sorted(locked):
                raise ValueError(
                    "INDEPENDENCE_GROUPS_LOCKED: %s=%r 与锁定分组 %r 不一致；"
                    "替换、删减或省略锁定分组均被拒绝"
                    % (label, candidate, locked))
        dev, val, sel = locked_dev, locked_val, locked_sel
        result = registry.check_split(dev, val, sel)
        record = {
            "protocol_id": snapshot["protocol_id"],
            "version": snapshot["version"],
            "protocol_hash": snapshot["protocol_hash"],
            "development_ids": dev,
            "validation_ids": val,
            "selection_input_ids": sel,
            "status": result["status"],
            "allowed": result["allowed"],
            "conflicts": result["conflicts"],
            "evidence_gaps": result["evidence_gaps"],
            "same_batch_pairs": result["same_batch_pairs"],
            "data_origin": "SYNTHETIC_OR_OFFLINE_CHECK_ONLY",
        }
        self.independence_checks.append(copy.deepcopy(record))
        self.events.append({"event": "CHECK_PROTOCOL_INDEPENDENCE",
                            "protocol_id": snapshot["protocol_id"],
                            "version": snapshot["version"],
                            "status": result["status"],
                            "allowed": result["allowed"]})
        return copy.deepcopy(record)

    def convert_validation_to_development(
        self, protocol_id: str, target_ids: List[str],
        new_validation_target_ids: List[str], reason: str,
        registered_at: str = "") -> ValidationProtocol:
        """Archive the old protocol version and register the new one; the new
        holdout group is mandatory and old decisions are retained."""
        if protocol_id not in self.protocols:
            raise KeyError("未知 protocol_id: %s" % protocol_id)
        old = self.protocols[protocol_id]
        new = old.move_validation_to_development(
            target_ids, new_validation_target_ids, reason, registered_at)
        new.lock()
        self.register_protocol(new)
        self.events.append({"event": "CONVERT_VALIDATION_TO_DEVELOPMENT",
                            "protocol_id": protocol_id,
                            "from_version": old.version,
                            "to_version": new.version,
                            "moved_to_development": [str(t) for t in target_ids],
                            "new_validation_target_ids":
                                list(new.validation_target_ids)})
        return new

    # -- backflow --------------------------------------------------------------
    def request_backflow(self, request_id: str) -> Dict[str, Any]:
        req = self._get(request_id)
        if req.quality is None:
            return {"allowed": False, "status": "NO_RUN_RECORD",
                    "reason": "尚无真实运行记录，无从回流", "policy_rule": None}
        decision = backflow_decision(
            req.quality, audit_approved=req.audit_approved,
            manual_review=getattr(req, "_manual_review", None))
        decision["snapshot_preserved"] = True
        decision["note"] = ("训练集更新保留旧版本数据/模型快照，不覆盖历史报告"
                            if decision["allowed"] else
                            "未回流；记录保留")
        return decision

    def mark_audit(self, request_id: str, approved: bool,
                   reviewer: str = "") -> TrialRequest:
        req = self._get(request_id)
        req.audit_approved = bool(approved)
        req.log("AUDIT", {"approved": bool(approved), "reviewer": reviewer})
        self.events.append({"event": "AUDIT", "request_id": request_id,
                            "approved": bool(approved)})
        return req

    def record_validation_result(self, request_id: str,
                                 channel_errors: Mapping[str, Mapping[str, Any]],
                                 repeatability_satisfied: bool,
                                 failure_mode_ok: bool) -> TrialRequest:
        """Attach the independent-validation result measured against the
        preregistered protocol (must already be registered and locked)."""
        req = self._get(request_id)
        raw_errors: Dict[str, Any] = {}
        for channel, value in channel_errors.items():
            raw_errors[str(channel)] = (copy.deepcopy(dict(value))
                                        if isinstance(value, Mapping)
                                        else copy.deepcopy(value))
        req._validation_result = {  # type: ignore[attr-defined]
            "channel_errors": raw_errors,
            "repeatability_satisfied": repeatability_satisfied,
            "failure_mode_ok": failure_mode_ok,
        }
        req.log("RECORD_VALIDATION_RESULT", {
            "channels": sorted(req._validation_result["channel_errors"]),  # type: ignore[attr-defined]
        })
        return req

    # -- report ------------------------------------------------------------------
    def report(self, request_id: str) -> Dict[str, Any]:
        req = self._get(request_id)
        receipt = req.receipt
        comparison = None
        if receipt is not None and receipt.metrics:
            comparison = {
                "predicted": dict(req.expected_responses),
                "expected_intervals": dict(req.expected_intervals),
                "real": {k: round(float(v), 8)
                         for k, v in receipt.metrics.items()},
                "interval_coverage": "NOT_CALCULATED" if not req.expected_intervals
                else "CALCULATED",
            }
        binding = req.validation_protocol_binding
        if binding is None:
            proto = self._find_current_protocol_for_request(req.request_id)
            if proto is not None:
                binding = _protocol_snapshot(proto)
        missing = []
        if receipt is None:
            missing.append("real_run: NOT_RUN")
        else:
            if not receipt.provenance_complete:
                missing.append("provenance: UNKNOWN (缺失字段不补造)")
        if binding is None or not binding.get("locked"):
            missing.append("preregistered_validation_protocol: NOT_REGISTERED")
        return {
            "request_id": req.request_id,
            "candidate_id": req.candidate_id,
            "parameter_snapshot": dict(req.parameters),
            "parameter_snapshot_hash": req.parameter_snapshot_hash,
            "condition": req.condition.as_dict(),
            "model_id": req.model_id,
            "evidence_stage": req.stage.value,
            "authorization": {
                "parameters_approved": req.parameters_approved,
                "permit_id": req.permit.permit_id if req.permit else None,
                "note": "批准参数≠批准运行；两级授权" if req.permit is None
                else "已签发 REAL_PFC_EXECUTION 许可",
            },
            "quality_classification": req.quality.value if req.quality else "NOT_CLASSIFIED",
            "quality_reasons": list(req.quality_reasons),
            "audit_approved": bool(req.audit_approved),
            "prediction_vs_real": comparison,
            "validation_status": req.validation_status,
            "preregistered_protocol": {
                "protocol_id": binding["protocol_id"],
                "version": binding["version"],
                "hash": binding["protocol_hash"],
                "locked": binding["locked"],
            } if binding else None,
            "applicability_domain": req.condition.condition_fingerprint,
            "limitations": ["代理预测不构成标定结果",
                            "独立验证仅对预注册协议适用域有效"],
            "incomplete_items": missing or ["NONE"],
            "honesty": {
                "is_calibration_result": req.stage is not EvidenceStage.SURROGATE_PREDICTED,
                "is_real_pfc_verified": req.stage is not EvidenceStage.SURROGATE_PREDICTED,
                "is_independently_validated":
                    req.stage is EvidenceStage.SCIENTIFICALLY_VALIDATED,
                "note": "无授权或回执不完整时停留在请求/挂起状态，不伪造结果",
            },
        }

    def _get(self, request_id: str) -> TrialRequest:
        if request_id not in self.requests:
            raise KeyError("未知 request_id: %s" % request_id)
        return self.requests[request_id]


__all__ = [
    "CONTRACT_VERSION", "EvidenceStage", "RunQuality", "BACKFLOW_POLICY", "ModelConditionSnapshot",
    "OperationPermit", "RunReceipt", "ValidationProtocol", "TrialRequest",
    "SampleIdentity", "IndependenceRegistry", "assert_split_independence",
    "classify_run_quality", "backflow_decision", "ClosureLedger",
]
