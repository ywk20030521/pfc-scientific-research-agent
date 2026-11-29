"""CV 6.0 spec vocabulary and honesty guards (references/specs/ 6.0).

This module encodes the *protocol layer* of the CV 6.0 mandatory spec system.
It is additive: it does not change the S4 engines, the six modules or the
surrogate. It makes the spec's non-negotiable distinctions executable so an
Agent cannot accidentally launder one label into a stronger one.

Spec anchors:
  - 00 总索引 §7.2/§7.3 : evidence labels and data-fidelity labels
  - CV-02 §6            : calibration / independent-validation / auxiliary target isolation
  - CV-06 §7            : trust boundary (OUT_OF_DOMAIN), prediction never a calibration result
  - CV-07 §6            : CALIBRATED / INDEPENDENTLY_VALIDATED / ... / OUT_OF_DOMAIN
  - CV-09 §7            : five grouped split strategies and no-leakage guard

HONESTY: passing these guards is a protocol-layer check (TESTED). It never
implies a real PFC calibration, a real independent validation, or that a
surrogate can identify a material.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple


class EvidenceLabel(str, Enum):
    """00 总索引 §7.2 — evidence/source labels, never interchangeable."""

    TESTED = "TESTED"
    TESTED_SYNTHETIC = "TESTED_SYNTHETIC"
    TESTED_NOT_REAL_ENV = "TESTED_NOT_REAL_ENV"
    REAL_DATA_TRAINED = "REAL_DATA_TRAINED"
    REAL_PFC_EXECUTED = "REAL_PFC_EXECUTED"
    NOT_VERIFIED = "NOT_VERIFIED"


class ValidationStatus(str, Enum):
    """CV-07 §6 — calibration/validation states, never interchangeable."""

    CALIBRATED = "CALIBRATED"
    INDEPENDENTLY_VALIDATED = "INDEPENDENTLY_VALIDATED"
    PARTIALLY_VALIDATED = "PARTIALLY_VALIDATED"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    OUT_OF_DOMAIN = "OUT_OF_DOMAIN"


class DataFidelity(str, Enum):
    """00 总索引 §7.3 / CV-02 §8 — external data assets by provenance."""

    SYNTHETIC = "SYNTHETIC"
    NUMERICAL_PFC_SCAN = "NUMERICAL_PFC_SCAN"
    PUBLIC_CALIBRATION_TRAJECTORY = "PUBLIC_CALIBRATION_TRAJECTORY"
    REAL_EXPERIMENT = "REAL_EXPERIMENT"
    MULTI_FIDELITY = "MULTI_FIDELITY"


REAL_EVIDENCE = {EvidenceLabel.REAL_DATA_TRAINED, EvidenceLabel.REAL_PFC_EXECUTED}
NON_REAL_EVIDENCE = {
    EvidenceLabel.TESTED, EvidenceLabel.TESTED_SYNTHETIC,
    EvidenceLabel.TESTED_NOT_REAL_ENV, EvidenceLabel.NOT_VERIFIED,
}


# ---------------------------------------------------------------------------
# Evidence promotion guard (00 §7.2 / CV-06 §6 / CV-08 §6)
# ---------------------------------------------------------------------------

def promote_evidence(current: EvidenceLabel, target: EvidenceLabel,
                     real_run_refs: Optional[Iterable[str]] = None) -> EvidenceLabel:
    """Promote an evidence label only with real-run backing.

    A synthetic / non-real-env result can never be promoted to a real-data or
    real-PFC label by decree. Downgrades are always allowed (honesty).
    """
    if current not in EvidenceLabel or target not in EvidenceLabel:
        raise ValueError("证据标签必须是 EvidenceLabel 成员")
    if target in REAL_EVIDENCE and current in NON_REAL_EVIDENCE:
        refs = [r for r in (real_run_refs or []) if r]
        if not refs:
            raise ValueError(
                "禁止把 %s 提升为 %s：缺少真实运行/真实数据引用" % (current.value, target.value))
        fake = [r for r in refs if r.lower().startswith(("synthetic", "fake", "mock", "demo", "dryrun"))]
        if fake:
            raise ValueError("真实证据引用不得使用合成/演示 id：%s" % fake)
    return target


# ---------------------------------------------------------------------------
# Validation-status transition guard (CV-01 §7 / CV-07 §6)
# ---------------------------------------------------------------------------

_ALLOWED_TRANSITIONS: Dict[ValidationStatus, Set[ValidationStatus]] = {
    ValidationStatus.CALIBRATED: {
        ValidationStatus.INDEPENDENTLY_VALIDATED,
        ValidationStatus.PARTIALLY_VALIDATED,
        ValidationStatus.VALIDATION_FAILED,
        ValidationStatus.OUT_OF_DOMAIN,
    },
    ValidationStatus.PARTIALLY_VALIDATED: {
        ValidationStatus.INDEPENDENTLY_VALIDATED,
        ValidationStatus.VALIDATION_FAILED,
    },
    ValidationStatus.VALIDATION_FAILED: {ValidationStatus.CALIBRATED},
    ValidationStatus.OUT_OF_DOMAIN: {ValidationStatus.CALIBRATED},
    ValidationStatus.INDEPENDENTLY_VALIDATED: set(),
}


def assert_status_transition(current: ValidationStatus, target: ValidationStatus,
                             independent_evidence: bool = False) -> None:
    """Enforce the calibration/validation separation state machine.

    - CALIBRATED cannot become INDEPENDENTLY_VALIDATED without independent evidence.
    - A failed / out-of-domain status must be re-calibrated before re-validation.
    - INDEPENDENTLY_VALIDATED is terminal within this vocabulary: freeze is a
      separate user decision, not a validation state.
    """
    if current not in ValidationStatus or target not in ValidationStatus:
        raise ValueError("验证状态必须是 ValidationStatus 成员")
    if current == ValidationStatus.INDEPENDENTLY_VALIDATED:
        raise ValueError("INDEPENDENTLY_VALIDATED 是终态；冻结是用户决定，不是验证状态")
    if target == ValidationStatus.INDEPENDENTLY_VALIDATED and not independent_evidence:
        raise ValueError("缺少独立工况证据，禁止转为 INDEPENDENTLY_VALIDATED")
    if target not in _ALLOWED_TRANSITIONS.get(current, set()):
        raise ValueError("非法状态转换：%s → %s" % (current.value, target.value))


# ---------------------------------------------------------------------------
# Target-purpose isolation (CV-02 §6)
# ---------------------------------------------------------------------------

@dataclass
class TargetUse:
    """One macro target and its permitted use."""

    target_id: str
    role: str                       # calibration / validation / auxiliary
    description: str = ""

    def __post_init__(self) -> None:
        if self.role not in ("calibration", "validation", "auxiliary"):
            raise ValueError("宏观目标用途只能是 calibration / validation / auxiliary")


def assert_target_isolation(targets: Sequence[TargetUse]) -> Dict[str, List[str]]:
    """Reject a target appearing in both calibration and validation roles.

    Returns a summary of roles -> target ids when valid.
    """
    seen: Dict[str, str] = {}
    for t in targets:
        if not t.target_id:
            raise ValueError("宏观目标必须有 target_id")
        if t.target_id in seen:
            prev = seen[t.target_id]
            if {prev, t.role} == {"calibration", "validation"}:
                raise ValueError(
                    "数据泄漏：目标 %s 同时用于标定与独立验证" % t.target_id)
        seen[t.target_id] = t.role
    summary: Dict[str, List[str]] = {"calibration": [], "validation": [], "auxiliary": []}
    for t in targets:
        summary[t.role].append(t.target_id)
    if not summary["validation"]:
        raise ValueError("独立验证目标为空：缺少独立工况，不得宣称可独立验证")
    return summary


# ---------------------------------------------------------------------------
# Grouped splits and leakage guard (CV-09 §7)
# ---------------------------------------------------------------------------

class SplitStrategy(str, Enum):
    """CV-09 §7 — five different generalization tasks, not one accuracy."""

    RANDOM_WITHIN_CONDITION = "RANDOM_WITHIN_CONDITION"   # 1 interpolation
    BY_PARAMETER_SET = "BY_PARAMETER_SET"                 # 2 unseen parameter sets
    BY_CONDITION = "BY_CONDITION"                         # 3 cross working condition
    BY_MATERIAL = "BY_MATERIAL"                           # 4 cross material
    BY_CONTACT_MODEL = "BY_CONTACT_MODEL"                 # 5 cross model structure


@dataclass
class SplitRecord:
    """A minimal training record carrying every group key needed by CV-09 §7."""

    record_id: str
    parameter_set: str = ""
    condition: str = ""
    material: str = ""
    contact_model: str = ""
    features: Dict[str, float] = field(default_factory=dict)
    responses: Dict[str, float] = field(default_factory=dict)

    def group_key(self, strategy: SplitStrategy) -> str:
        mapping = {
            SplitStrategy.RANDOM_WITHIN_CONDITION: self.record_id,
            SplitStrategy.BY_PARAMETER_SET: self.parameter_set,
            SplitStrategy.BY_CONDITION: self.condition,
            SplitStrategy.BY_MATERIAL: self.material,
            SplitStrategy.BY_CONTACT_MODEL: self.contact_model,
        }
        key = mapping[strategy]
        if not key:
            raise ValueError("记录 %s 缺少分组键 %s" % (self.record_id, strategy.value))
        return key


def assert_no_group_leakage(train: Sequence[SplitRecord], test: Sequence[SplitRecord],
                            strategy: SplitStrategy) -> None:
    """Refuse a split that shares a group across train and test.

    Random splitting of repeated trials of the same material / parameter set
    and then claiming cross-material generalization is the exact leakage the
    CV-09 spec forbids.
    """
    if not train or not test:
        raise ValueError("训练集与测试集都必须非空")
    train_keys: Set[str] = {r.group_key(strategy) for r in train}
    test_keys: Set[str] = {r.group_key(strategy) for r in test}
    overlap = train_keys & test_keys
    if overlap:
        raise ValueError("分组泄漏（%s）：训练/测试共享分组 %s"
                         % (strategy.value, sorted(overlap)[:8]))


def grouped_split(records: Sequence[SplitRecord], strategy: SplitStrategy,
                  test_groups: Optional[Sequence[str]] = None,
                  test_fraction: float = 0.25) -> Tuple[List[SplitRecord], List[SplitRecord]]:
    """Deterministically hold out whole groups for one of the five strategies.

    Groups are sorted so the split is reproducible without a random seed. If
    ``test_groups`` is omitted, the last ceil(test_fraction * n_groups) groups
    are held out. The result is checked with ``assert_no_group_leakage``.
    """
    if not records:
        raise ValueError("记录为空，无法分组")
    if not 0.0 < test_fraction < 1.0:
        raise ValueError("test_fraction 必须在 (0,1) 内")
    buckets: Dict[str, List[SplitRecord]] = {}
    for r in records:
        buckets.setdefault(r.group_key(strategy), []).append(r)
    groups = sorted(buckets)
    if len(groups) < 2:
        raise ValueError("分组数不足 2，无法进行 %s 留出" % strategy.value)
    if test_groups is None:
        n_test = max(1, int(len(groups) * test_fraction + 0.9999))
        held = set(groups[-n_test:])
    else:
        held = set(str(g) for g in test_groups)
        unknown = held - set(groups)
        if unknown:
            raise ValueError("指定的留出分组不存在：%s" % sorted(unknown)[:8])
        if not held or held == set(groups):
            raise ValueError("留出分组必须非空且不能包含全部分组")
    train = [r for g in groups if g not in held for r in buckets[g]]
    test = [r for g in groups if g in held for r in buckets[g]]
    assert_no_group_leakage(train, test, strategy)
    return train, test


# ---------------------------------------------------------------------------
# Trust boundary (CV-06 §7 / 00 §6.7)
# ---------------------------------------------------------------------------

@dataclass
class TrustBoundary:
    """Result of a model applicability check; never a calibration verdict."""

    status: str                     # IN_DOMAIN / NEAR_BOUNDARY / OUT_OF_DOMAIN
    reasons: List[str] = field(default_factory=list)
    is_calibration_result: bool = False
    is_independent_validation: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status, "reasons": list(self.reasons),
            "is_calibration_result": False, "is_independent_validation": False,
        }


def check_trust_boundary(domain_status: str,
                         condition_match: bool = True,
                         material_match: bool = True,
                         contact_model_match: bool = True,
                         dimension_match: bool = True) -> TrustBoundary:
    """Escalate a surrogate domain status to OUT_OF_DOMAIN on any mismatch.

    Crossing material / contact model / 2D-3D / particle-structure boundaries
    invalidates a surrogate even when the numeric feature vector lies inside
    the training ranges. An OUT_OF_DOMAIN result must trigger a real PFC trial,
    not a high-confidence parameter recommendation.
    """
    if domain_status not in ("IN_DOMAIN", "NEAR_BOUNDARY", "HIGH_EXTRAPOLATION"):
        raise ValueError("未知域状态：%s" % domain_status)
    reasons: List[str] = []
    if domain_status == "HIGH_EXTRAPOLATION":
        reasons.append("数值特征超出训练域")
    checks = (
        ("条件不匹配", condition_match),
        ("材料不匹配", material_match),
        ("接触模型不匹配", contact_model_match),
        ("2D/3D 维度不匹配", dimension_match),
    )
    for label, ok in checks:
        if not ok:
            reasons.append(label)
    status = "OUT_OF_DOMAIN" if reasons else domain_status
    return TrustBoundary(status=status, reasons=reasons)


__all__ = [
    "EvidenceLabel", "ValidationStatus", "DataFidelity", "SplitStrategy",
    "REAL_EVIDENCE", "NON_REAL_EVIDENCE", "TargetUse", "SplitRecord", "TrustBoundary",
    "promote_evidence", "assert_status_transition", "assert_target_isolation",
    "assert_no_group_leakage", "grouped_split", "check_trust_boundary",
]
