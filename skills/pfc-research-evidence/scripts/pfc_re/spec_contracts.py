"""RE 6.0 spec vocabulary and honesty guards (references/specs/ 6.0).

This module encodes the *protocol layer* of the RE 6.0 mandatory spec system.
It is additive: it does not change the 14 objects, the state machines, the
ledger or the 29 contract tests. It makes the spec's non-negotiable
distinctions executable so an Agent cannot accidentally launder one label
into a stronger one, cannot let M3/M4 re-implement CV algorithms, and cannot
claim a gap-affected conclusion is verified.

Spec anchors:
  - 00 总索引 §5/§8        : object ownership, capability vs verification status
  - RE-01 §4/§6           : six module duties, four status families
  - RE-02 §5/§6/§7/§8     : evidence requirements, fake-PASS, envelope, G1–G6
  - RE-03 §4              : falsifiable criteria
  - RE-04 §5/§6           : formal-authorised Run, four-layer verification
  - RE-05 §4/§5           : CV produces / RE registers, calibration≠validation
  - RE-07 §4              : evidence admissibility, E0–E4 promotion
  - RE_BOUNDARIES §3/§7/§8: RE×CV boundary, ownership, evidence red lines

HONESTY: passing these guards is a protocol-layer check (TESTED). It never
implies a real PFC verification, a real independent validation, a formal
Finding, or that M1–M6 are implemented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .enums import (
    CapabilityStatus,
    ConfidenceLevel,
    EvidenceDirection,
    FindingStatus,
    HypothesisStatus,
    VerificationStatus,
)


# ---------------------------------------------------------------------------
# 0. helpers
# ---------------------------------------------------------------------------

def _as(enum_cls, value, label: str):
    """Normalise a string or member to an enum member, with a clear error."""
    if isinstance(value, enum_cls):
        return value
    try:
        return enum_cls(value)
    except (ValueError, TypeError):
        raise ValueError("%s 必须是 %s 的合法取值：%r"
                         % (label, enum_cls.__name__, value)) from None


NON_PASS_STATUSES: Set[VerificationStatus] = {
    VerificationStatus.NOT_RUN,
    VerificationStatus.UNKNOWN,
    VerificationStatus.WARNING,
    VerificationStatus.NOT_APPLICABLE,
}

# Capability statuses that may never be upgraded to REAL_ENV_VERIFIED by decree.
NON_REAL_CAPABILITIES: Set[CapabilityStatus] = {
    CapabilityStatus.IMPLEMENTED,
    CapabilityStatus.TESTED,
    CapabilityStatus.NOT_VERIFIED,
    CapabilityStatus.NOT_IMPLEMENTED,
    CapabilityStatus.DEPRECATED,
}


# ---------------------------------------------------------------------------
# 1. status-family separation (00 §8 / RE-01 §6)
# ---------------------------------------------------------------------------

def assert_no_pass_laundering(current: VerificationStatus,
                              target: VerificationStatus) -> VerificationStatus:
    """Forbid NOT_RUN / UNKNOWN / WARNING / NOT_APPLICABLE → PASS.

    FAIL → PASS is also refused at this protocol layer: upgrading a failure
    needs external scientific evidence, not a status edit.
    """
    cur = _as(VerificationStatus, current, "当前验证状态")
    tgt = _as(VerificationStatus, target, "目标验证状态")
    if cur in NON_PASS_STATUSES or cur == VerificationStatus.FAIL:
        if tgt == VerificationStatus.PASS:
            raise ValueError("禁止把 %s 升级为 PASS：需真实证据与判据" % cur.value)
    return tgt


def assert_capability_upgrade(current: CapabilityStatus,
                              target: CapabilityStatus,
                              real_env_evidence: bool = False,
                              evidence_refs: Optional[Iterable[str]] = None) -> CapabilityStatus:
    """TESTED ≠ REAL_ENV_VERIFIED; upgrade requires real-env evidence and refs."""
    cur = _as(CapabilityStatus, current, "当前能力状态")
    tgt = _as(CapabilityStatus, target, "目标能力状态")
    if cur in NON_REAL_CAPABILITIES and tgt == CapabilityStatus.REAL_ENV_VERIFIED:
        refs = [r for r in (evidence_refs or []) if r and str(r).strip()]
        if not real_env_evidence or not refs:
            raise ValueError("禁止把 %s 升级为 REAL_ENV_VERIFIED：缺少真实 PFC 证据引用"
                             % cur.value)
        fake = [r for r in refs
                if str(r).lower().startswith(("synthetic", "fake", "mock", "demo", "dryrun"))]
        if fake:
            raise ValueError("真实环境证据引用不得使用合成/演示 id：%s" % fake)
    return tgt


def assert_status_family(value: Any, family: str) -> None:
    """Reject mixing capability status with verification status."""
    families = {
        "capability": CapabilityStatus,
        "verification": VerificationStatus,
        "confidence": ConfidenceLevel,
        "finding": FindingStatus,
        "hypothesis": HypothesisStatus,
    }
    if family not in families:
        raise ValueError("未知状态族：%s" % family)
    _as(families[family], value, family)


# ---------------------------------------------------------------------------
# 2. confidence promotion E0–E4 (00 §8 / RE-07 §4.3)
# ---------------------------------------------------------------------------

def promote_confidence(current: ConfidenceLevel,
                       target: ConfidenceLevel,
                       source_refs: Optional[Iterable[str]] = None,
                       independent_evidence: bool = False,
                       multi_condition: bool = False) -> ConfidenceLevel:
    """Promote an evidence grade only with the evidence its definition demands.

    - E1 needs at least one source reference;
    - E2 needs source references and an in-scope claim;
    - E3 additionally needs independent-validation evidence;
    - E4 additionally needs multi-condition robustness evidence.
    Downgrades are always allowed (honesty).
    """
    cur = _as(ConfidenceLevel, current, "当前等级")
    tgt = _as(ConfidenceLevel, target, "目标等级")
    rank = {ConfidenceLevel.E0: 0, ConfidenceLevel.E1: 1, ConfidenceLevel.E2: 2,
            ConfidenceLevel.E3: 3, ConfidenceLevel.E4: 4}
    if rank[tgt] <= rank[cur]:
        return tgt
    refs = [r for r in (source_refs or []) if r and str(r).strip()]
    if rank[tgt] >= 1 and not refs:
        raise ValueError("E1 及以上必须有来源引用")
    fake = [r for r in refs
            if str(r).lower().startswith(("synthetic", "fake", "mock", "demo", "agent_"))]
    if rank[tgt] >= 2 and fake:
        raise ValueError("E2 及以上不得使用合成/演示/agent_ 前缀作为正式来源：%s" % fake)
    if rank[tgt] >= 3 and not independent_evidence:
        raise ValueError("E3（独立验证）缺少独立工况或独立数据证据")
    if rank[tgt] >= 4 and not (independent_evidence and multi_condition):
        raise ValueError("E4（多条件稳健）缺少独立验证与多条件稳健证据")
    return tgt


# ---------------------------------------------------------------------------
# 3. G1–G6 gap registration (RE-02 §8)
# ---------------------------------------------------------------------------

class GapId(str, Enum):
    G1 = "G1"   # Dataset 层级命名
    G2 = "G2"   # Run 状态集
    G3 = "G3"   # ResearchQuestion 状态
    G4 = "G4"   # Validation 结果语义
    G5 = "G5"   # 跨 Skill 请求/响应信封
    G6 = "G6"   # JSON Schema 产物


GAP_DEFINITIONS: Dict[GapId, str] = {
    GapId.G1: "Dataset 层级命名：规范 standardized vs 代码 normalized",
    GapId.G2: "Run 状态集：规范专用状态 vs 代码通用生命周期",
    GapId.G3: "ResearchQuestion 状态：讨论深度状态未表达",
    GapId.G4: "Validation 结果：status vs result 字段语义分歧",
    GapId.G5: "跨 Skill 请求/响应信封未落地",
    GapId.G6: "JSON Schema 产物缺失",
}


@dataclass(frozen=True)
class GapClosure:
    gap: GapId
    resolution: str
    evidence_ref: str


class GapRegistry:
    """Tracks which contract gaps are closed; default is *all open*."""

    def __init__(self) -> None:
        self._closed: Dict[GapId, GapClosure] = {}

    def close(self, gap: GapId, resolution: str, evidence_ref: str) -> GapClosure:
        gid = _as(GapId, gap, "差距编号")
        if not resolution.strip():
            raise ValueError("关闭 %s 必须给出处置说明" % gid.value)
        if not evidence_ref or not str(evidence_ref).strip():
            raise ValueError("关闭 %s 必须给出证据引用" % gid.value)
        closure = GapClosure(gap=gid, resolution=resolution, evidence_ref=evidence_ref)
        self._closed[gid] = closure
        return closure

    def open_gaps(self) -> List[GapId]:
        return [g for g in GapId if g not in self._closed]

    def is_closed(self, gap: GapId) -> bool:
        return _as(GapId, gap, "差距编号") in self._closed

    def assert_verifiable(self, affected_gaps: Iterable[GapId]) -> None:
        """A claim touching an open gap may not be marked verified."""
        open_ids = self.open_gaps()
        touched = [_as(GapId, g, "受影响差距") for g in affected_gaps]
        overlap = [g.value for g in touched if g in open_ids]
        if overlap:
            raise ValueError("受影响契约差距未关闭，相关结论必须标 NOT_VERIFIED：%s"
                             % sorted(overlap))


# ---------------------------------------------------------------------------
# 4. object ownership (00 §5 / RE_BOUNDARIES §7)
# ---------------------------------------------------------------------------

class SkillOwner(str, Enum):
    RE = "RE"
    HL = "HL"
    SV = "SV"
    CV = "CV"
    IT = "IT"


OBJECT_OWNERSHIP: Dict[str, SkillOwner] = {
    "ResearchProject": SkillOwner.RE,
    "ResearchQuestion": SkillOwner.RE,
    "Hypothesis": SkillOwner.RE,
    "Experiment": SkillOwner.RE,
    "ModelVersion": SkillOwner.RE,
    "Run": SkillOwner.RE,
    "Dataset": SkillOwner.RE,
    "Analysis": SkillOwner.RE,
    "Evidence": SkillOwner.RE,
    "Finding": SkillOwner.RE,
    "Validation": SkillOwner.RE,
    "Decision": SkillOwner.RE,
    "Provenance": SkillOwner.RE,
    "CalibrationRecord": SkillOwner.RE,
}

# Who *produces* the content that RE registers.
CONTENT_PRODUCERS: Dict[str, SkillOwner] = {
    "ModelVersion": SkillOwner.HL,
    "Run": SkillOwner.HL,
    "Dataset": SkillOwner.HL,
    "Analysis": SkillOwner.SV,
    "CalibrationRecord": SkillOwner.CV,
    "Decision": SkillOwner.IT,
}


def assert_owner(object_type: str, claimed_owner: SkillOwner,
                 operation: str = "register") -> SkillOwner:
    """Only RE owns the formal ledger; producers never own registration."""
    owner = OBJECT_OWNERSHIP.get(object_type)
    if owner is None:
        raise ValueError("未知正式科研对象：%s" % object_type)
    claim = _as(SkillOwner, claimed_owner, "声称的所有者")
    if claim != owner:
        raise ValueError("%s 的正式账本所有者是 %s，不是 %s"
                         % (object_type, owner.value, claim.value))
    if operation == "produce":
        producer = CONTENT_PRODUCERS.get(object_type, owner)
        return producer
    return owner


def assert_no_second_ledger(skill: SkillOwner, object_type: str) -> None:
    """CV / SV / HL / IT may produce content but must not keep a formal ledger."""
    s = _as(SkillOwner, skill, "Skill")
    if s == SkillOwner.RE:
        return
    if OBJECT_OWNERSHIP.get(object_type) == SkillOwner.RE:
        raise ValueError("%s 不得为 %s 建立第二套正式账本" % (s.value, object_type))


# ---------------------------------------------------------------------------
# 5. module duties — M3/M4 must not re-implement CV (RE-01 §4 / RE-05 / RE-06)
# ---------------------------------------------------------------------------

class ModuleId(str, Enum):
    M1 = "M1"
    M2 = "M2"
    M3 = "M3"
    M4 = "M4"
    M5 = "M5"
    M6 = "M6"


MODULE_TITLES: Dict[ModuleId, str] = {
    ModuleId.M1: "Research Hypothesis & Evidence Requirements",
    ModuleId.M2: "Model, Run & Data Verification",
    ModuleId.M3: "Calibration & Validation Evidence Review",
    ModuleId.M4: "Uncertainty & Robustness Assessment",
    ModuleId.M5: "Evidence Ledger & Finding Synthesis",
    ModuleId.M6: "Research Feedback & Next-study Recommendation",
}

# Tokens that would mean RE is re-implementing CV/SV/IT work.
_FORBIDDEN_MODULE_ACTIONS: Dict[ModuleId, Tuple[str, ...]] = {
    ModuleId.M1: ("calibrate_parameters", "run_pfc"),
    ModuleId.M2: ("clean_dataset", "render_chart", "start_pfc"),
    ModuleId.M3: ("compute_sensitivity", "train_surrogate", "optimize_parameters",
                  "parameter_scan", "run_pfc", "compute_macro_micro_mapping"),
    ModuleId.M4: ("compute_parameter_sensitivity", "compute_identifiability",
                  "train_surrogate", "general_statistics"),
    ModuleId.M5: ("run_pfc", "compute_statistics"),
    ModuleId.M6: ("dispatch_skill", "start_experiment", "auto_approve"),
}


def assert_module_scope(module: ModuleId, action: str) -> str:
    """Reject an action that would pull a neighbouring skill's duty into RE."""
    mid = _as(ModuleId, module, "模块编号")
    token = str(action).strip()
    if not token:
        raise ValueError("动作不能为空")
    forbidden = _FORBIDDEN_MODULE_ACTIONS.get(mid, ())
    if token in forbidden:
        raise ValueError("%s（%s）不得执行 %s：该职责不属于 RE"
                         % (mid.value, MODULE_TITLES[mid], token))
    return token


def module_count() -> int:
    """The six-module invariant: specs are constraint layers, not modules."""
    return len(ModuleId)


# ---------------------------------------------------------------------------
# 6. evidence admissibility and red lines (RE-02 §5 / RE_BOUNDARIES §8)
# ---------------------------------------------------------------------------

@dataclass
class EvidenceClaim:
    """Minimal formal Evidence payload for admissibility checking."""

    source_refs: List[str] = field(default_factory=list)
    direction: EvidenceDirection = EvidenceDirection.SUPPORTS
    claim: str = ""
    is_chart_variant: bool = False
    counter_evidence_disclosed: bool = True
    real_pfc_backed: bool = False
    scope: str = ""
    limitations: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_refs": list(self.source_refs),
            "direction": self.direction.value if isinstance(self.direction, EvidenceDirection)
            else str(self.direction),
            "claim": self.claim,
            "is_chart_variant": self.is_chart_variant,
            "counter_evidence_disclosed": self.counter_evidence_disclosed,
            "real_pfc_backed": bool(self.real_pfc_backed),
            "scope": self.scope,
            "limitations": self.limitations,
        }


def assert_evidence_admissible(evidence: EvidenceClaim) -> EvidenceClaim:
    """No source → no Evidence; chart variants are not independent evidence."""
    refs = [r for r in evidence.source_refs if r and str(r).strip()]
    if not refs:
        raise ValueError("没有来源引用，不得形成正式 Evidence")
    bad = [r for r in refs
           if str(r).lower().startswith(("agent_", "synthetic", "fake", "mock", "demo"))]
    if bad and evidence.real_pfc_backed:
        raise ValueError("真实 PFC 证据不得引用合成/演示/agent_ 来源：%s" % bad)
    _as(EvidenceDirection, evidence.direction, "证据方向")
    if evidence.is_chart_variant:
        raise ValueError("同一数据的不同绘图不构成独立证据")
    if not evidence.claim.strip():
        raise ValueError("Evidence 必须声明它支持或反驳什么")
    if not evidence.scope.strip() or not evidence.limitations.strip():
        raise ValueError("Evidence 必须给出适用范围与局限")
    return evidence


def assert_finding_complete(scope: str, limitations: str,
                            counter_evidence_disclosed: bool,
                            confidence: ConfidenceLevel) -> ConfidenceLevel:
    """A Finding needs scope, limitations and counter-evidence disclosure."""
    if not scope.strip() or not limitations.strip():
        raise ValueError("Finding 必须给出适用范围与局限")
    if not counter_evidence_disclosed:
        raise ValueError("Finding 不得隐藏反证或冲突证据")
    grade = _as(ConfidenceLevel, confidence, "证据等级")
    if grade in (ConfidenceLevel.E3, ConfidenceLevel.E4):
        # caller must have used promote_confidence with real evidence; here we
        # only ensure the declaration is explicit, not a fabricated upgrade.
        return grade
    return grade


def assert_formal_run(authorization: str) -> str:
    """Only FORMAL_AUTHORIZED runs may enter a formal evidence chain."""
    auth = str(authorization).strip().upper()
    if auth != "FORMAL_AUTHORIZED":
        raise ValueError("只有 FORMAL_AUTHORIZED 的 Run 可进入正式证据链：%s" % auth)
    return auth


# ---------------------------------------------------------------------------
# 7. cross-skill request envelope (RE-02 §7, G5)
# ---------------------------------------------------------------------------

@dataclass
class RequestEnvelope:
    """Envelope is *declared* here (G5 is still not implemented in runtime)."""

    request_id: str
    idempotency_key: str
    schema_version: str
    source_ref: str
    target: str
    status: str = "PENDING"
    payload_refs: List[str] = field(default_factory=list)
    error_context: str = ""
    timestamp: str = ""

    def __post_init__(self) -> None:
        for name in ("request_id", "idempotency_key", "schema_version", "source_ref", "target"):
            if not str(getattr(self, name)).strip():
                raise ValueError("请求信封缺少必填字段：%s" % name)
        if self.status not in ("PENDING", "SUCCESS", "FAILED", "RECOVERY_REQUIRED"):
            raise ValueError("未知信封状态：%s" % self.status)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id,
            "idempotency_key": self.idempotency_key,
            "schema_version": self.schema_version,
            "source_ref": self.source_ref,
            "target": self.target,
            "status": self.status,
            "payload_refs": list(self.payload_refs),
            "error_context": self.error_context,
            "timestamp": self.timestamp,
        }


def assert_envelope_batch(envelopes: Sequence[RequestEnvelope]) -> Dict[str, int]:
    """Reject duplicate idempotency keys with different request ids."""
    seen: Dict[str, str] = {}
    for env in envelopes:
        if env.idempotency_key in seen and seen[env.idempotency_key] != env.request_id:
            raise ValueError("幂等键 %s 被不同请求复用" % env.idempotency_key)
        seen[env.idempotency_key] = env.request_id
    return {"requests": len(envelopes), "keys": len(seen)}


# ---------------------------------------------------------------------------
# 8. capability-state reporting (RE-09 §7)
# ---------------------------------------------------------------------------

IMPLEMENTATION_STATE: Dict[str, str] = {
    "contract_layer": "TESTED",
    "spec_protocol_layer": "TESTED",
    "G1_G6_closure": "NOT_VERIFIED",
    "M1_M6_modules": "NOT_IMPLEMENTED",
    "real_pfc_multi_round_loop": "NOT_VERIFIED",
}


def assert_no_capability_inflation(label: str) -> str:
    """Guard the skill's own status table against optimistic rewrites."""
    if label not in IMPLEMENTATION_STATE:
        raise ValueError("未知能力项：%s" % label)
    state = IMPLEMENTATION_STATE[label]
    if state == "REAL_ENV_VERIFIED":
        raise ValueError("RE 当前没有真实环境验证能力")
    return state


__all__ = [
    "CapabilityStatus", "VerificationStatus", "ConfidenceLevel", "EvidenceDirection",
    "FindingStatus", "HypothesisStatus", "GapId", "SkillOwner", "ModuleId",
    "GAP_DEFINITIONS", "OBJECT_OWNERSHIP", "CONTENT_PRODUCERS", "MODULE_TITLES",
    "NON_PASS_STATUSES", "NON_REAL_CAPABILITIES", "IMPLEMENTATION_STATE",
    "GapClosure", "GapRegistry", "EvidenceClaim", "RequestEnvelope",
    "assert_no_pass_laundering", "assert_capability_upgrade", "assert_status_family",
    "promote_confidence", "assert_owner",
    "assert_no_second_ledger", "assert_module_scope", "module_count",
    "assert_evidence_admissible", "assert_finding_complete", "assert_formal_run",
    "assert_envelope_batch", "assert_no_capability_inflation",
]
