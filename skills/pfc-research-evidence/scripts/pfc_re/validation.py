"""Schema 校验、引用完整性、状态机与禁止“伪 PASS”。

校验目标是：在写入数据契约层之前拦截无来源、无判据、状态越界和哈希不一致。
不在这里做任何物理或统计验证——那些属于 PR-RE-2 之后的模块。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from typing import Any, Dict, Iterable, List, Mapping, Set

from .contracts import (
    ID_PREFIXES,
    SUPPORTED_SCHEMA_VERSIONS,
    Analysis,
    BaseObject,
    CalibrationRecord,
    Dataset,
    Decision,
    Evidence,
    Experiment,
    Finding,
    Hypothesis,
    ModelVersion,
    ResearchProject,
    Run,
    Validation,
)
from .enums import (
    NON_PASS_VERIFICATION_STATUSES,
    ConfidenceLevel,
    DatasetKind,
    DecisionAction,
    Dimension,
    EvidenceDirection,
    EvidenceSourceType,
    FINDING_TRANSITIONS,
    FindingStatus,
    HypothesisStatus,
    LifecycleStatus,
    VerificationStatus,
)
from .errors import ErrorCode, ContractError


@dataclass(frozen=True)
class Issue:
    code: ErrorCode
    field: str
    message: str

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code.value, "field": self.field, "message": self.message}


HEX64 = re.compile(r"^[0-9a-f]{64}$")

LIFECYCLE_TRANSITIONS = {
    LifecycleStatus.DRAFT: {
        LifecycleStatus.ACTIVE,
        LifecycleStatus.FROZEN,
        LifecycleStatus.ARCHIVED,
        LifecycleStatus.SUPERSEDED,
    },
    LifecycleStatus.ACTIVE: {
        LifecycleStatus.FROZEN,
        LifecycleStatus.ARCHIVED,
        LifecycleStatus.SUPERSEDED,
    },
    LifecycleStatus.FROZEN: {LifecycleStatus.ARCHIVED, LifecycleStatus.SUPERSEDED},
    LifecycleStatus.SUPERSEDED: {LifecycleStatus.ARCHIVED},
    LifecycleStatus.ARCHIVED: frozenset(),
}

HYPOTHESIS_TRANSITIONS = {
    HypothesisStatus.DRAFT: {
        HypothesisStatus.ACTIVE,
        HypothesisStatus.SUPERSEDED,
    },
    HypothesisStatus.ACTIVE: {
        HypothesisStatus.SUPPORTED,
        HypothesisStatus.REFUTED,
        HypothesisStatus.INCONCLUSIVE,
        HypothesisStatus.SUPERSEDED,
    },
    HypothesisStatus.SUPPORTED: {HypothesisStatus.SUPERSEDED, HypothesisStatus.REFUTED},
    HypothesisStatus.REFUTED: {HypothesisStatus.SUPERSEDED},
    HypothesisStatus.INCONCLUSIVE: {
        HypothesisStatus.ACTIVE,
        HypothesisStatus.SUPERSEDED,
    },
    HypothesisStatus.SUPERSEDED: frozenset(),
}


def _require(issues: List[Issue], obj: BaseObject, field_name: str, condition: bool, message: str) -> None:
    if not condition:
        issues.append(Issue(ErrorCode.SCHEMA_VALIDATION_ERROR, field_name, f"{obj.object_type}.{field_name}: {message}"))


def is_pending(value: Any) -> bool:
    """True for an explicit stage-deferred placeholder, e.g. 'PENDING:P2'.

    ARCH-003 fix: a P1-registered ModelVersion has no real script/hash/parameter
    snapshot yet. Rather than forcing agents to smuggle fake values past a
    required-field check, the contract now recognises a standard PENDING marker
    as a legitimate deferred value. It must be paired with a metadata
    ``placeholder_note`` so the deferral is explicit and auditable (never a
    laundered PASS).
    """
    return isinstance(value, str) and value.startswith("PENDING:") and len(value) > len("PENDING:")


def _require_or_pending(issues: List[Issue], obj: BaseObject, field_name: str,
                        value: Any, message: str) -> None:
    # A bare 'PENDING:' with no stage label is truthy but NOT a valid deferral;
    # reject it (direction-2 test caught this). A real value or a labelled
    # 'PENDING:<stage>' is acceptable.
    if is_pending(value):
        return
    if bool(value) and not (isinstance(value, str) and value.startswith("PENDING:")):
        return
    _require(issues, obj, field_name, False, message)


def validate_object(obj: BaseObject) -> List[Issue]:
    issues: List[Issue] = []

    if obj.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        issues.append(
            Issue(
                ErrorCode.UNSUPPORTED_SCHEMA_VERSION,
                "schema_version",
                f"unsupported schema_version={obj.schema_version}",
            )
        )
    prefix = ID_PREFIXES.get(obj.object_type)
    _require(
        issues, obj, "id",
        bool(prefix) and obj.id.startswith(prefix + "_"),
        f"id must start with '{prefix}_'",
    )
    _require(issues, obj, "project_id", bool(obj.project_id), "project_id is required")

    status_enum = getattr(type(obj), "status_enum", LifecycleStatus)
    _require(
        issues, obj, "status",
        obj.status in {s.value for s in status_enum},
        f"status={obj.status} not in {[s.value for s in status_enum]}",
    )
    _require(issues, obj, "version", obj.version >= 1, "version must be >= 1")

    if obj.content_hash is not None:
        if not HEX64.match(obj.content_hash):
            issues.append(Issue(ErrorCode.SCHEMA_VALIDATION_ERROR, "content_hash", "must be 64 lowercase hex chars"))
        elif obj.compute_hash() != obj.content_hash:
            issues.append(Issue(ErrorCode.HASH_MISMATCH, "content_hash", "content changed after hash was computed"))

    if isinstance(obj, ResearchProject):
        _require(issues, obj, "name", bool(obj.name), "name is required")

    elif isinstance(obj, Hypothesis):
        _require(issues, obj, "statement", bool(obj.statement), "statement is required")
        _require(issues, obj, "scope", bool(obj.scope), "scope is required")
        _require(issues, obj, "observables", bool(obj.observables), "at least one observable is required")
        _require(issues, obj, "acceptance_criteria", bool(obj.acceptance_criteria), "acceptance criteria are required")
        _require(issues, obj, "falsification_criteria", bool(obj.falsification_criteria), "falsifiability criteria are required")

    elif isinstance(obj, Experiment):
        _require(issues, obj, "model_version_ref", bool(obj.model_version_ref), "model_version_ref is required")
        _require(issues, obj, "design", bool(obj.design), "experiment design is required")
        _require(issues, obj, "question_ref", bool(obj.question_ref), "question_ref is required")

    elif isinstance(obj, ModelVersion):
        # ARCH-003: P1/P2 stage registration may legitimately defer script,
        # hash and parameter snapshot via an explicit 'PENDING:<stage>' marker.
        _require_or_pending(issues, obj, "model_script_ref", obj.model_script_ref,
                            "model_script_ref is required (or PENDING:<stage>)")
        _require_or_pending(issues, obj, "script_hash", obj.script_hash,
                            "script_hash is required (or PENDING:<stage>)")
        _require(issues, obj, "pfc_version", bool(obj.pfc_version), "pfc_version is required")
        _require(issues, obj, "dimension", obj.dimension in {d.value for d in Dimension}, "dimension must be 2D or 3D")
        if isinstance(obj.parameters, dict) and not obj.parameters:
            _require(issues, obj, "parameters", False,
                     "parameter snapshot is required (or PENDING:<stage> in parameters.status)")
        # A deferred/degenerate record must state why in metadata; never
        # silently treat a placeholder as a final model version.
        if any(is_pending(v) for v in (obj.model_script_ref, obj.script_hash)) or (
                isinstance(obj.parameters, dict) and is_pending(obj.parameters.get("status"))):
            _require(issues, obj, "metadata.placeholder_note",
                     bool(obj.metadata.get("placeholder_note")),
                     "PENDING fields require metadata.placeholder_note explaining the deferral")

    elif isinstance(obj, Run):
        _require(issues, obj, "experiment_ref", bool(obj.experiment_ref), "experiment_ref is required")
        _require(issues, obj, "model_version_ref", bool(obj.model_version_ref), "model_version_ref is required")
        _require(issues, obj, "pfc_version", bool(obj.pfc_version), "pfc_version is required")
        _require(issues, obj, "dimension", obj.dimension in {d.value for d in Dimension}, "dimension must be 2D or 3D")
        _require(issues, obj, "started_at", bool(obj.started_at), "started_at is required")
        _require(issues, obj, "ended_at", bool(obj.ended_at), "ended_at is required")
        _require(issues, obj, "termination_reason", bool(obj.termination_reason), "termination_reason is required")
        _require(issues, obj, "output_files", bool(obj.output_files), "output file manifest is required")
        for i, f in enumerate(obj.output_files):
            _require(issues, obj, f"output_files[{i}].sha256", bool(f.sha256), "output file hash is required")

    elif isinstance(obj, Dataset):
        _require(issues, obj, "run_ref", bool(obj.run_ref), "run_ref is required")
        _require(issues, obj, "kind", obj.kind in {k.value for k in DatasetKind}, "kind must be raw/normalized/derived")
        _require(issues, obj, "fields", bool(obj.fields), "field specs are required")
        for i, spec in enumerate(obj.fields):
            _require(issues, obj, f"fields[{i}].unit", bool(spec.unit), "unit is required")
            _require(issues, obj, f"fields[{i}].dimension", bool(spec.dimension), "dimension is required")
        _require(issues, obj, "file_ref", obj.file_ref is not None, "file_ref is required")
        if obj.file_ref is not None:
            _require(issues, obj, "file_ref.sha256", bool(obj.file_ref.sha256), "file hash is required")
        _require(issues, obj, "time_base", bool(obj.time_base), "time base is required")
        _require(issues, obj, "row_count", obj.row_count >= 0, "row_count must be >= 0")

    elif isinstance(obj, Analysis):
        _require(issues, obj, "dataset_refs", bool(obj.dataset_refs), "at least one input dataset is required")
        _require(issues, obj, "method", bool(obj.method), "method is required")
        _require(issues, obj, "algorithm_version", bool(obj.algorithm_version), "algorithm_version is required")
        _require(
            issues, obj, "verification_status",
            obj.verification_status in {s.value for s in VerificationStatus},
            "invalid verification_status",
        )

    elif isinstance(obj, Evidence):
        _require(issues, obj, "source_ref", bool(obj.source_ref), "source_ref is required")
        _require(issues, obj, "source_type", obj.source_type in {s.value for s in EvidenceSourceType}, "invalid source_type")
        _require(issues, obj, "direction", obj.direction in {d.value for d in EvidenceDirection}, "invalid direction")
        _require(issues, obj, "claim", bool(obj.claim), "claim is required")
        _require(issues, obj, "location", bool(obj.location), "source location is required")

    elif isinstance(obj, Finding):
        _require(issues, obj, "hypothesis_ref", bool(obj.hypothesis_ref), "hypothesis_ref is required")
        _require(issues, obj, "statement", bool(obj.statement), "statement is required")
        _require(issues, obj, "evidence_refs", bool(obj.evidence_refs), "at least one evidence ref is required")
        _require(issues, obj, "scope", bool(obj.scope), "scope is required")
        _require(issues, obj, "limitations", bool(obj.limitations), "limitations are required")
        _require(issues, obj, "confidence_level", obj.confidence_level in {c.value for c in ConfidenceLevel}, "invalid confidence_level")

    elif isinstance(obj, Validation):
        _require(issues, obj, "target_ref", bool(obj.target_ref), "target_ref is required")
        _require(issues, obj, "criterion", bool(obj.criterion), "criterion is required")
        _require(issues, obj, "method", bool(obj.method), "method is required")
        _require(issues, obj, "observed", bool(obj.observed), "observed value is required")
        _require(issues, obj, "result", obj.result in {s.value for s in VerificationStatus}, "invalid result")

    elif isinstance(obj, CalibrationRecord):
        _require(issues, obj, "parameter_version", bool(obj.parameter_version), "parameter_version is required")
        _require(
            issues, obj, "calibration_state",
            obj.calibration_state in {"NOT_CALIBRATED", "CALIBRATED", "STRUCTURALLY_UNDERDETERMINED"},
            "invalid calibration_state",
        )
        # Identifiability must be explicit; never default-launder to unique.
        _require(issues, obj, "identifiability", bool(obj.identifiability), "identifiability is required")

    elif isinstance(obj, Decision):
        _require(issues, obj, "trigger_refs", bool(obj.trigger_refs), "trigger refs are required")
        _require(issues, obj, "action", obj.action in {a.value for a in DecisionAction}, "invalid action")
        _require(issues, obj, "question_to_verify", bool(obj.question_to_verify), "question_to_verify is required")
        _require(issues, obj, "pass_criteria", bool(obj.pass_criteria), "pass criteria are required")
        _require(issues, obj, "fail_criteria", bool(obj.fail_criteria), "fail criteria are required")

    return issues


# 文件/外部路径不是对象 ID，不参与引用完整性检查。
# - model_script_ref: 外部脚本路径
# - cv_skill_ref: CV skill 回执号（如 rcpt-xxxx），是跨 skill 外部引用，
#   不在 RE 账本内；CalibrationRecord 用它指向 CV 产出，误当内部引用会导致
#   validate_refs 拒绝合法标定记录（ARCH-002 方向三验证发现）。
NON_OBJECT_REF_FIELDS = frozenset({"model_script_ref", "cv_skill_ref"})


def collect_refs(obj: BaseObject) -> Set[str]:
    """收集对象上的所有稳定 ID 引用。"""
    refs: Set[str] = set(obj.source_refs or [])
    for f in fields(obj):
        name = f.name
        value = getattr(obj, name)
        if name in NON_OBJECT_REF_FIELDS:
            continue
        if name.endswith("_ref") and isinstance(value, str) and value:
            refs.add(value)
        elif name.endswith("_refs") and isinstance(value, (list, tuple)):
            refs.update(v for v in value if isinstance(v, str) and v)
    return refs


def validate_reference_integrity(obj: BaseObject, known_ids: Mapping[str, Any]) -> List[Issue]:
    return [
        Issue(ErrorCode.INVALID_REFERENCE, "refs", f"{obj.object_type} references unknown object: {ref}")
        for ref in sorted(collect_refs(obj))
        if ref not in known_ids
    ]


def check_status_transition(kind: str, old: str, new: str) -> None:
    """状态转换合法性检查；拒绝跳步与回退。"""
    if old == new:
        return
    if kind == Finding.object_type:
        allowed = FINDING_TRANSITIONS.get(FindingStatus(old), frozenset())
        if FindingStatus(new) not in allowed:
            raise ContractError(
                ErrorCode.INVALID_TRANSITION,
                f"illegal Finding transition {old} -> {new}",
                {"kind": kind, "from": old, "to": new},
            )
        return
    if kind == Hypothesis.object_type:
        allowed = HYPOTHESIS_TRANSITIONS.get(HypothesisStatus(old), frozenset())
        if HypothesisStatus(new) not in allowed:
            raise ContractError(
                ErrorCode.INVALID_TRANSITION,
                f"illegal Hypothesis transition {old} -> {new}",
                {"kind": kind, "from": old, "to": new},
            )
        return
    allowed = LIFECYCLE_TRANSITIONS.get(LifecycleStatus(old), frozenset())
    if LifecycleStatus(new) not in allowed:
        raise ContractError(
            ErrorCode.INVALID_TRANSITION,
            f"illegal lifecycle transition {old} -> {new}",
            {"kind": kind, "from": old, "to": new},
        )


def assert_no_fake_pass(old: str, new: str) -> None:
    """NOT_RUN / UNKNOWN / WARNING / NOT_APPLICABLE 不得转换为 PASS。"""
    if old in {s.value for s in NON_PASS_VERIFICATION_STATUSES} and new == VerificationStatus.PASS.value:
        raise ContractError(
            ErrorCode.FAKE_PASS,
            f"cannot promote {old} to PASS without evidence",
            {"from": old, "to": new},
        )
