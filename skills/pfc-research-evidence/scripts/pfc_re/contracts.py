"""统一科研数据契约：14 类核心对象及其通用元数据。

设计依据：PFC_RE_技术报告.md §6（核心对象、通用元数据、Run 最低追溯信息、
数据契约设计要求）与 §7.1（接口约束）。

约定：
- 对象标识由前缀 + UUID 生成，不从文件名或目录名推断；
- 时间统一为 UTC ISO-8601 字符串；
- 所有对象携带 schema_version、source_refs、content_hash、status、version；
- 数据传递使用对象引用或文件引用，不把大型数组塞入聊天上下文。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, ClassVar, Dict, List, Optional, Type

from .enums import (
    ConfidenceLevel,
    DatasetKind,
    DecisionAction,
    Dimension,
    EvidenceDirection,
    EvidenceSourceType,
    FindingStatus,
    HypothesisStatus,
    LifecycleStatus,
    VerificationStatus,
)

SCHEMA_VERSION = "1.0.0"
SUPPORTED_SCHEMA_VERSIONS = frozenset({SCHEMA_VERSION})


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def plain(value: Any) -> Any:
    """递归把 dataclass / Enum / list / dict 转为纯 JSON 值。"""
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {k: plain(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def compute_content_hash(payload: Dict[str, Any]) -> str:
    """对对象内容计算稳定 SHA-256；content_hash 自身不参与哈希。"""
    body = {k: v for k, v in payload.items() if k != "content_hash"}
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass
class FileRef:
    """输出文件引用：路径 + 大小 + 哈希，不依赖文件名推断对象 ID。"""

    path: str
    size_bytes: int = 0
    sha256: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return plain(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FileRef":
        return cls(
            path=str(data.get("path", "")),
            size_bytes=int(data.get("size_bytes", 0)),
            sha256=str(data.get("sha256", "")),
        )


@dataclass
class FieldSpec:
    """数据字段口径：名称、单位、维度/量纲、数据类型。"""

    name: str
    unit: str
    dimension: str
    data_type: str = "float"

    def to_dict(self) -> Dict[str, Any]:
        return plain(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FieldSpec":
        return cls(
            name=str(data.get("name", "")),
            unit=str(data.get("unit", "")),
            dimension=str(data.get("dimension", "")),
            data_type=str(data.get("data_type", "float")),
        )


@dataclass
class BaseObject:
    id: str
    project_id: str
    schema_version: str = SCHEMA_VERSION
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    created_by: str = "agent"
    source_refs: List[str] = field(default_factory=list)
    content_hash: Optional[str] = None
    status: str = LifecycleStatus.DRAFT.value
    metadata: Dict[str, Any] = field(default_factory=dict)
    version: int = 1

    object_type: ClassVar[str] = "BaseObject"
    id_prefix: ClassVar[str] = "obj"
    status_enum: ClassVar[Any] = LifecycleStatus

    def to_dict(self) -> Dict[str, Any]:
        data = plain(self)
        data["object_type"] = self.object_type
        return data

    def compute_hash(self) -> str:
        return compute_content_hash(self.to_dict())

    def seal(self) -> "BaseObject":
        self.content_hash = self.compute_hash()
        return self

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BaseObject":
        allowed = {f.name for f in fields(cls) if f.init}
        kwargs: Dict[str, Any] = {}
        for name in allowed:
            if name not in data:
                continue
            value = data[name]
            if name == "source_refs":
                value = list(value or [])
            if name == "metadata":
                value = dict(value or {})
            kwargs[name] = value
        kwargs.setdefault("id", new_id(cls.id_prefix))
        kwargs.setdefault("project_id", "")
        return cls(**kwargs)

    def clone(self, **changes: Any) -> "BaseObject":
        data = self.to_dict()
        data.update(changes)
        return type(self).from_dict(data)


@dataclass
class ResearchProject(BaseObject):
    name: str = ""
    description: str = ""

    object_type: ClassVar[str] = "ResearchProject"
    id_prefix: ClassVar[str] = "proj"


@dataclass
class ResearchQuestion(BaseObject):
    statement: str = ""
    hypothesis_refs: List[str] = field(default_factory=list)

    object_type: ClassVar[str] = "ResearchQuestion"
    id_prefix: ClassVar[str] = "rq"


@dataclass
class Hypothesis(BaseObject):
    statement: str = ""
    rationale: str = ""
    scope: str = ""
    observables: List[str] = field(default_factory=list)
    acceptance_criteria: List[str] = field(default_factory=list)
    falsification_criteria: List[str] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    version_label: str = "v1"

    object_type: ClassVar[str] = "Hypothesis"
    id_prefix: ClassVar[str] = "hyp"
    status_enum: ClassVar[Any] = HypothesisStatus

    def __post_init__(self) -> None:
        if self.status == LifecycleStatus.DRAFT.value:
            self.status = HypothesisStatus.DRAFT.value


@dataclass
class Experiment(BaseObject):
    question_ref: str = ""
    hypothesis_ref: str = ""
    conditions: Dict[str, Any] = field(default_factory=dict)
    parameter_snapshot: Dict[str, Any] = field(default_factory=dict)
    model_version_ref: str = ""
    design: str = ""

    object_type: ClassVar[str] = "Experiment"
    id_prefix: ClassVar[str] = "exp"


@dataclass
class ModelVersion(BaseObject):
    experiment_ref: str = ""
    model_script_ref: str = ""
    script_hash: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    pfc_version: str = ""
    dimension: str = Dimension.D2.value
    frozen: bool = False

    object_type: ClassVar[str] = "ModelVersion"
    id_prefix: ClassVar[str] = "mv"


@dataclass
class Run(BaseObject):
    experiment_ref: str = ""
    model_version_ref: str = ""
    pfc_version: str = ""
    dimension: str = Dimension.D2.value
    seed: Optional[int] = None
    environment: Dict[str, Any] = field(default_factory=dict)
    started_at: str = ""
    ended_at: str = ""
    termination_reason: str = ""
    data_collection_config: Dict[str, Any] = field(default_factory=dict)
    output_files: List[FileRef] = field(default_factory=list)

    object_type: ClassVar[str] = "Run"
    id_prefix: ClassVar[str] = "run"

    def to_dict(self) -> Dict[str, Any]:
        data = super().to_dict()
        data["output_files"] = [f.to_dict() for f in self.output_files]
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Run":
        obj = super().from_dict(data)
        obj.output_files = [
            FileRef.from_dict(f) for f in (data.get("output_files") or [])
        ]
        return obj

    def clone(self, **changes: Any) -> "Run":
        data = self.to_dict()
        data.update(changes)
        return Run.from_dict(data)


@dataclass
class Dataset(BaseObject):
    run_ref: str = ""
    kind: str = DatasetKind.RAW.value
    fields: List[FieldSpec] = field(default_factory=list)
    time_base: str = ""
    sampling_interval: str = ""
    file_ref: Optional[FileRef] = None
    row_count: int = 0
    quality_flags: List[str] = field(default_factory=list)

    object_type: ClassVar[str] = "Dataset"
    id_prefix: ClassVar[str] = "ds"

    def to_dict(self) -> Dict[str, Any]:
        data = super().to_dict()
        data["fields"] = [f.to_dict() for f in self.fields]
        data["file_ref"] = self.file_ref.to_dict() if self.file_ref else None
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Dataset":
        obj = super().from_dict(data)
        obj.fields = [FieldSpec.from_dict(f) for f in (data.get("fields") or [])]
        ref = data.get("file_ref")
        obj.file_ref = FileRef.from_dict(ref) if ref else None
        return obj

    def clone(self, **changes: Any) -> "Dataset":
        data = self.to_dict()
        data.update(changes)
        return Dataset.from_dict(data)


@dataclass
class Analysis(BaseObject):
    dataset_refs: List[str] = field(default_factory=list)
    method: str = ""
    algorithm_version: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    metrics: Dict[str, Any] = field(default_factory=dict)
    outputs: List[FileRef] = field(default_factory=list)
    verification_status: str = VerificationStatus.NOT_RUN.value

    object_type: ClassVar[str] = "Analysis"
    id_prefix: ClassVar[str] = "an"

    def to_dict(self) -> Dict[str, Any]:
        data = super().to_dict()
        data["outputs"] = [f.to_dict() for f in self.outputs]
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Analysis":
        obj = super().from_dict(data)
        obj.outputs = [FileRef.from_dict(f) for f in (data.get("outputs") or [])]
        return obj

    def clone(self, **changes: Any) -> "Analysis":
        data = self.to_dict()
        data.update(changes)
        return Analysis.from_dict(data)


@dataclass
class Evidence(BaseObject):
    source_type: str = EvidenceSourceType.DATA.value
    source_ref: str = ""
    source_version: str = ""
    direction: str = EvidenceDirection.SUPPORTS.value
    location: str = ""
    claim: str = ""

    object_type: ClassVar[str] = "Evidence"
    id_prefix: ClassVar[str] = "ev"


@dataclass
class Finding(BaseObject):
    hypothesis_ref: str = ""
    statement: str = ""
    evidence_refs: List[str] = field(default_factory=list)
    experiment_refs: List[str] = field(default_factory=list)
    run_refs: List[str] = field(default_factory=list)
    dataset_refs: List[str] = field(default_factory=list)
    analysis_refs: List[str] = field(default_factory=list)
    scope: str = ""
    uncertainty: str = ""
    limitations: str = ""
    counter_evidence: List[str] = field(default_factory=list)
    confidence_level: str = ConfidenceLevel.E0.value
    reviewed_by: str = ""

    object_type: ClassVar[str] = "Finding"
    id_prefix: ClassVar[str] = "find"
    status_enum: ClassVar[Any] = FindingStatus

    def __post_init__(self) -> None:
        if self.status == LifecycleStatus.DRAFT.value:
            self.status = FindingStatus.OPEN.value


@dataclass
class Validation(BaseObject):
    target_ref: str = ""
    criterion: str = ""
    method: str = ""
    observed: str = ""
    result: str = VerificationStatus.NOT_RUN.value
    scope: str = ""
    limitations: str = ""

    object_type: ClassVar[str] = "Validation"
    id_prefix: ClassVar[str] = "val"


@dataclass
class CalibrationRecord(BaseObject):
    """Formal record of a calibration attempt (ARCH-002 fix).

    pfc-interaction SKILL.md and spec 06 state that CV produces CalibrationRecord
    content and RE registers it, but RE OBJECT_TYPES had no such object, so the
    hand-off was impossible. This object is the shared contract for that
    hand-off. It records CV's content and truthful identifiability status by
    reference; it does NOT itself assert calibration succeeded.

    `calibration_state` must be one of: NOT_CALIBRATED / CALIBRATED /
    STRUCTURALLY_UNDERDETERMINED. `verification` on BaseObject stays
    NOT_VERIFIED unless a real evidence-backed validation is registered.
    """

    cv_skill_ref: str = ""              # receipt ref from pfc-calibration-validation
    target_experiment_ref: str = ""
    parameter_version: str = ""
    calibration_state: str = "NOT_CALIBRATED"
    method: str = ""
    observable_channels: List[str] = field(default_factory=list)
    identifiability: str = "INVERSE_UNIQUE_UNKNOWN"  # e.g. INVERSE_UNIQUE_FALSE
    null_space_dimension_lower_bound: int = 0
    equivalent_solutions: str = ""
    evidence_refs: List[str] = field(default_factory=list)
    limitations: str = ""

    object_type: ClassVar[str] = "CalibrationRecord"
    id_prefix: ClassVar[str] = "cal"


@dataclass
class Decision(BaseObject):
    trigger_refs: List[str] = field(default_factory=list)
    action: str = DecisionAction.HUMAN_REVIEW.value
    reason: str = ""
    question_to_verify: str = ""
    required_inputs: List[str] = field(default_factory=list)
    expected_metrics: List[str] = field(default_factory=list)
    pass_criteria: List[str] = field(default_factory=list)
    fail_criteria: List[str] = field(default_factory=list)
    estimated_cost: str = ""
    risks: str = ""
    human_approval_required: bool = True
    decision_status: str = VerificationStatus.NOT_RUN.value

    object_type: ClassVar[str] = "Decision"
    id_prefix: ClassVar[str] = "dec"


@dataclass
class Provenance(BaseObject):
    source_ref: str = ""
    target_ref: str = ""
    relation: str = ""
    note: str = ""

    object_type: ClassVar[str] = "Provenance"
    id_prefix: ClassVar[str] = "prov"


OBJECT_TYPES: Dict[str, Type[BaseObject]] = {
    cls.object_type: cls
    for cls in (
        ResearchProject,
        ResearchQuestion,
        Hypothesis,
        Experiment,
        ModelVersion,
        Run,
        Dataset,
        Analysis,
        Evidence,
        Finding,
        Validation,
        CalibrationRecord,
        Decision,
        Provenance,
    )
}

ID_PREFIXES: Dict[str, str] = {
    cls.object_type: cls.id_prefix for cls in OBJECT_TYPES.values()
}


def object_from_dict(data: Dict[str, Any]) -> BaseObject:
    kind = data.get("object_type")
    if kind not in OBJECT_TYPES:
        raise ValueError(f"unknown object_type: {kind}")
    return OBJECT_TYPES[kind].from_dict(data)
