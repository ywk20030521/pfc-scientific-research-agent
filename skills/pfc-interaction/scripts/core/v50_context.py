"""PFC Interaction 6.0: unified research context, states and evidence.

Implements PFCI-ARCH-6.0 sections 4/7/8/9. Pure standard library.

6.0 changes: S1-S6 -> P1-P4 four stages; M1-M6 -> four functional skills
(RE/CV/HL/SV); formal research-object ledger lives in RE, IT keeps only
interaction-layer decisions/authorizations plus references; SKILL_RESULT and
explicit uncertainty evidence kinds added.

Key rule: stage state, skill task state, discussion state, decision state,
authorization state and run state are separate fields. No single ambiguous
``status`` is used.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uid(prefix: str) -> str:
    return "%s-%s" % (prefix, uuid.uuid4().hex[:8])


class StageID(str, Enum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"

    @property
    def label(self) -> str:
        return STAGE_LABELS[self]


STAGE_LABELS: Dict[StageID, str] = {
    StageID.P1: "实验规划与方案定稿",
    StageID.P2: "参数设计与标定批准",
    StageID.P3: "仿真执行与异常干预",
    StageID.P4: "数据分析、可视化与研究报告",
}
STAGE_ORDER: List[StageID] = list(StageID)

# Functional-skill ownership hints (PFCI-ARCH-6.0 section 4).
# RE = research evidence/ledger, CV = calibration, HL = headless execution, SV = visualization.
STAGE_SKILL_HINTS: Dict[StageID, List[str]] = {
    StageID.P1: ["RE"],
    StageID.P2: ["CV", "RE"],
    StageID.P3: ["HL", "RE"],
    StageID.P4: ["SV", "RE"],
}
# Backward-compatible alias used by legacy callers. Values are now skill ids.
STAGE_MODULE_HINTS = STAGE_SKILL_HINTS

# User-visible stage artifacts (PFCI-ARCH-6.0 section 4).
STAGE_ARTIFACTS: Dict[StageID, List[str]] = {
    StageID.P1: ["research_brief", "experiment_design", "experiment_matrix",
                 "variable_schema", "measurement_plan"],
    StageID.P2: ["parameter_register", "calibration_plan", "calibration_matrix",
                 "calibration_results", "calibrated_parameters"],
    StageID.P3: ["simulation_config", "simulation_status", "simulation_log",
                 "checkpoint_manifest", "anomaly_records", "execution_report",
                 "raw_data_manifest"],
    StageID.P4: ["processed_data", "analysis_config", "analysis_results",
                 "comparison_report", "figure_manifest", "analysis_report",
                 "research_conclusion"],
}

# Qualitative completion conditions. None of these is a question count.
STAGE_COMPLETION: Dict[StageID, List[str]] = {
    StageID.P1: ["research_object_defined", "experiment_design_reviewed_by_re",
                 "design_choices_finalized_by_user", "formal_objects_registered_by_re"],
    StageID.P2: ["parameter_sources_and_units_recorded", "acceptance_criteria_approved",
                 "calibration_state_truthful", "calibration_record_registered_by_re",
                 "user_approved_not_run"],
    StageID.P3: ["execution_authorization_present", "tool_evidence_present",
                 "run_events_traceable", "raw_data_delivered_by_hl",
                 "anomaly_actions_closed"],
    StageID.P4: ["analysis_and_plot_scope_approved", "metric_definitions_clear",
                 "data_limitations_stated", "conclusion_within_evidence",
                 "figure_approved_or_draft"],
}


class StageStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    DISCUSSING = "DISCUSSING"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    WAITING_FOR_SKILL = "WAITING_FOR_SKILL"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    PAUSED = "PAUSED"
    REOPENED = "REOPENED"
    CANCELLED = "CANCELLED"


class SkillTaskStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    DELEGATED = "DELEGATED"
    RUNNING = "RUNNING"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    PAUSED = "PAUSED"
    RESUMED = "RESUMED"
    CANCELLED = "CANCELLED"


# Backward-compatible alias; 6.0 renamed module tasks to skill tasks.
ModuleTaskStatus = SkillTaskStatus


class RunEventType(str, Enum):
    RUN_STARTED = "RUN_STARTED"
    CHECKPOINT = "CHECKPOINT"
    ANOMALY_L1 = "ANOMALY_L1"
    ANOMALY_L2 = "ANOMALY_L2"
    ANOMALY_L3 = "ANOMALY_L3"
    PAUSED = "PAUSED"
    RESUMED = "RESUMED"
    RUN_COMPLETED = "RUN_COMPLETED"
    RUN_FAILED = "RUN_FAILED"

    @property
    def is_severe(self) -> bool:
        return self == RunEventType.ANOMALY_L3

    @property
    def needs_user_judgment(self) -> bool:
        return self in (RunEventType.ANOMALY_L1, RunEventType.ANOMALY_L2)


class EvidenceKind(str, Enum):
    USER_INPUT = "USER_INPUT"
    AGENT_PROPOSAL = "AGENT_PROPOSAL"
    SKILL_RESULT = "SKILL_RESULT"
    TOOL_EVIDENCE = "TOOL_EVIDENCE"
    COMPUTED_RESULT = "COMPUTED_RESULT"
    INFERENCE = "INFERENCE"
    UNVERIFIED_ASSUMPTION = "UNVERIFIED_ASSUMPTION"
    NOT_VERIFIED = "NOT_VERIFIED"
    NOT_CAPTURED = "NOT_CAPTURED"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def non_conclusive(cls) -> set:
        return {cls.AGENT_PROPOSAL, cls.INFERENCE, cls.UNVERIFIED_ASSUMPTION,
                cls.NOT_VERIFIED, cls.NOT_CAPTURED, cls.UNKNOWN}


class ParameterStatus(str, Enum):
    USER_PROVIDED = "USER_PROVIDED"
    AGENT_SUGGESTED = "AGENT_SUGGESTED"
    TO_BE_CALIBRATED = "TO_BE_CALIBRATED"
    CALIBRATING = "CALIBRATING"
    CALIBRATED = "CALIBRATED"
    CONFIRMED = "CONFIRMED"
    USED_IN_SIMULATION = "USED_IN_SIMULATION"
    DEPRECATED = "DEPRECATED"


class ConfirmationStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    DEFERRED = "DEFERRED"
    INVALIDATED = "INVALIDATED"


class DecisionStatus(str, Enum):
    PROPOSED = "PROPOSED"
    DISCUSSING = "DISCUSSING"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    DEFERRED = "DEFERRED"
    SUPERSEDED = "SUPERSEDED"
    INVALIDATED = "INVALIDATED"


class InteractionStatus(str, Enum):
    PENDING = "PENDING"
    ANSWERED = "ANSWERED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    SUPERSEDED = "SUPERSEDED"


@dataclass
class EvidenceItem:
    kind: EvidenceKind
    ref: str
    description: str = ""
    tool_task_id: str = ""
    input_refs: List[str] = field(default_factory=list)
    source_skill: str = ""          # RE / CV / HL / SV when kind=SKILL_RESULT
    version: str = ""
    created_at: str = field(default_factory=_now)

    def validate(self) -> List[str]:
        errors: List[str] = []
        if not self.ref:
            errors.append("证据必须有关联对象 ref")
        if self.kind == EvidenceKind.TOOL_EVIDENCE and not self.tool_task_id:
            errors.append("TOOL_EVIDENCE 必须提供真实 tool_task_id")
        if self.kind == EvidenceKind.COMPUTED_RESULT and not self.input_refs:
            errors.append("COMPUTED_RESULT 必须声明输入数据引用")
        if self.kind == EvidenceKind.SKILL_RESULT and not self.source_skill:
            errors.append("SKILL_RESULT 必须声明来源职能 Skill")
        return errors

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind.value, "ref": self.ref,
            "description": self.description, "tool_task_id": self.tool_task_id,
            "input_refs": list(self.input_refs), "source_skill": self.source_skill,
            "version": self.version, "created_at": self.created_at,
        }


@dataclass
class ParameterRecord:
    parameter_id: str
    name: str
    physical_meaning: str = ""
    value: Any = None
    unit: str = ""
    value_range: List[Any] = field(default_factory=list)
    source_type: str = "user_provided"
    source_reference: str = ""
    rationale: str = ""
    calibration_status: ParameterStatus = ParameterStatus.TO_BE_CALIBRATED
    confirmation_status: ConfirmationStatus = ConfirmationStatus.PENDING
    target_metrics: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    error_metrics: Dict[str, float] = field(default_factory=dict)
    acceptance_criteria: Dict[str, Any] = field(default_factory=dict)
    version: int = 1
    change_history: List[Dict[str, Any]] = field(default_factory=list)

    def propose_value(self, value: Any, reason: str, source_type: str,
                      source_reference: str = "") -> None:
        if not reason:
            raise ValueError("参数取值变更必须给出原因")
        if source_type not in ("user_provided", "agent_proposal", "literature",
                               "experiment_measurement", "empirical_estimate", "inverse_calibration"):
            raise ValueError("未知参数来源: %s" % source_type)
        self.value = value
        self.source_type = source_type
        self.source_reference = source_reference
        self.rationale = reason
        self.version += 1
        self.calibration_status = (
            ParameterStatus.USER_PROVIDED if source_type == "user_provided"
            else ParameterStatus.AGENT_SUGGESTED
        )
        self.confirmation_status = ConfirmationStatus.PENDING
        self.change_history.append({
            "version": self.version, "value": value, "reason": reason,
            "source_type": source_type, "source_reference": source_reference,
            "at": _now(),
        })

    def start_calibration(self) -> None:
        self.calibration_status = ParameterStatus.CALIBRATING

    def mark_calibrated(self, evidence: Iterable[EvidenceItem], acceptance_met: bool,
                        reason: str) -> None:
        ev = list(evidence)
        if not self.target_metrics:
            raise ValueError("没有目标指标不得标记已标定")
        if not self.error_metrics:
            raise ValueError("没有误差计算不得标记已标定")
        if not self.acceptance_criteria:
            raise ValueError("没有预设接受标准不得标记已标定")
        if not acceptance_met:
            raise ValueError("未达到接受标准不得标记已标定")
        if not any(e.kind in (EvidenceKind.TOOL_EVIDENCE, EvidenceKind.COMPUTED_RESULT)
                   for e in ev):
            raise ValueError("标定结论缺少工具或计算证据")
        self.calibration_status = ParameterStatus.CALIBRATED
        self.change_history.append({
            "version": self.version, "event": "CALIBRATED", "reason": reason,
            "errors": dict(self.error_metrics), "at": _now(),
        })

    def confirm(self, user_response: str) -> None:
        if not user_response:
            raise ValueError("参数确认必须记录用户回答")
        if self.calibration_status == ParameterStatus.CALIBRATING:
            raise ValueError("标定中的参数不能标记为已确认")
        self.confirmation_status = ConfirmationStatus.CONFIRMED
        self.calibration_status = ParameterStatus.CONFIRMED

    def invalidate(self, reason: str) -> None:
        self.confirmation_status = ConfirmationStatus.INVALIDATED
        self.change_history.append({
            "version": self.version, "event": "INVALIDATED", "reason": reason,
            "at": _now(),
        })

    def mark_used(self) -> None:
        if self.calibration_status not in (ParameterStatus.CALIBRATED, ParameterStatus.CONFIRMED):
            raise ValueError("未标定/未确认参数不得标记为已用于正式仿真")
        self.calibration_status = ParameterStatus.USED_IN_SIMULATION

    def to_dict(self) -> Dict[str, Any]:
        return {
            "parameter_id": self.parameter_id, "name": self.name,
            "physical_meaning": self.physical_meaning, "value": self.value,
            "unit": self.unit, "range": list(self.value_range),
            "source_type": self.source_type, "source_reference": self.source_reference,
            "rationale": self.rationale,
            "calibration_status": self.calibration_status.value,
            "confirmation_status": self.confirmation_status.value,
            "target_metrics": self.target_metrics, "error_metrics": self.error_metrics,
            "acceptance_criteria": self.acceptance_criteria,
            "version": self.version, "change_history": list(self.change_history),
        }


@dataclass
class DecisionRecord:
    decision_id: str
    research_task_id: str
    stage_id: str
    topic: str
    proposal: Dict[str, Any]
    status: DecisionStatus = DecisionStatus.PROPOSED
    user_response: Dict[str, Any] = field(default_factory=lambda: {"content": "", "confirmed": False})
    evidence: List[str] = field(default_factory=list)
    affected_assets: List[str] = field(default_factory=list)
    supersedes: Optional[str] = None
    history: List[Dict[str, Any]] = field(default_factory=list)

    def discuss(self, note: str) -> None:
        if self.status in (DecisionStatus.CONFIRMED, DecisionStatus.REJECTED,
                           DecisionStatus.SUPERSEDED, DecisionStatus.INVALIDATED):
            raise ValueError("终态决策不能重新讨论: %s" % self.status.value)
        self.status = DecisionStatus.DISCUSSING
        self.history.append({"event": "DISCUSSING", "note": note, "at": _now()})

    def confirm(self, user_response: str) -> None:
        if not user_response:
            raise ValueError("确认决策必须记录真实用户回答")
        if self.status in (DecisionStatus.REJECTED, DecisionStatus.SUPERSEDED,
                           DecisionStatus.INVALIDATED):
            raise ValueError("不能确认 %s 决策" % self.status.value)
        self.status = DecisionStatus.CONFIRMED
        self.user_response = {"content": user_response, "confirmed": True}
        self.history.append({"event": "CONFIRMED", "response": user_response, "at": _now()})

    def reject(self, user_response: str) -> None:
        self.status = DecisionStatus.REJECTED
        self.user_response = {"content": user_response, "confirmed": False}
        self.history.append({"event": "REJECTED", "response": user_response, "at": _now()})

    def defer(self, reason: str) -> None:
        self.status = DecisionStatus.DEFERRED
        self.history.append({"event": "DEFERRED", "reason": reason, "at": _now()})

    def invalidate(self, reason: str) -> None:
        self.status = DecisionStatus.INVALIDATED
        self.history.append({"event": "INVALIDATED", "reason": reason, "at": _now()})

    def supersede(self, new_id: str) -> None:
        self.status = DecisionStatus.SUPERSEDED
        self.history.append({"event": "SUPERSEDED", "by": new_id, "at": _now()})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "decision_id": self.decision_id, "research_task_id": self.research_task_id,
            "stage_id": self.stage_id, "topic": self.topic,
            "proposal": dict(self.proposal), "status": self.status.value,
            "user_response": dict(self.user_response), "evidence": list(self.evidence),
            "affected_assets": list(self.affected_assets), "supersedes": self.supersedes,
            "history": list(self.history),
        }


@dataclass
class InteractionEvent:
    interaction_id: str
    research_task_id: str
    stage_id: str
    decision_topic: str
    channel: str = "native_chat"
    status: InteractionStatus = InteractionStatus.PENDING
    prompt_purpose: str = ""
    context_refs: List[str] = field(default_factory=list)
    options: List[Dict[str, Any]] = field(default_factory=list)
    user_response: Any = None
    decision_id: Optional[str] = None
    authorization_scope: Optional[str] = None
    created_at: str = field(default_factory=_now)
    expires_at: Optional[str] = None
    note: str = ""

    @property
    def dedup_key(self) -> str:
        return "%s::%s::%s" % (
            self.research_task_id, self.stage_id, self.decision_topic)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "interaction_id": self.interaction_id,
            "research_task_id": self.research_task_id, "stage_id": self.stage_id,
            "decision_topic": self.decision_topic, "channel": self.channel,
            "status": self.status.value, "prompt_purpose": self.prompt_purpose,
            "context_refs": list(self.context_refs), "options": list(self.options),
            "user_response": self.user_response, "decision_id": self.decision_id,
            "authorization_scope": self.authorization_scope,
            "created_at": self.created_at, "expires_at": self.expires_at,
            "note": self.note, "dedup_key": self.dedup_key,
        }


@dataclass
class ResearchTask:
    research_task_id: str
    title: str
    current_stage: StageID = StageID.P1
    stage_status: Dict[str, str] = field(default_factory=dict)
    objectives: List[str] = field(default_factory=list)
    research_questions: List[str] = field(default_factory=list)
    hypotheses: List[Dict[str, Any]] = field(default_factory=list)
    constraints: List[str] = field(default_factory=list)
    discussion: Dict[str, Any] = field(default_factory=lambda: {
        "current_topic": "", "confirmed": [], "pending": [], "rejected": [],
        "unresolved": [], "alternatives": [],
    })
    decisions: Dict[str, DecisionRecord] = field(default_factory=dict)
    authorizations: List[str] = field(default_factory=list)   # refs to IT authorization ledger
    parameters: Dict[str, ParameterRecord] = field(default_factory=dict)
    experiments: List[Dict[str, Any]] = field(default_factory=list)
    models: List[Dict[str, Any]] = field(default_factory=list)
    simulations: List[Dict[str, Any]] = field(default_factory=list)
    run_events: List[Dict[str, Any]] = field(default_factory=list)  # HL authoritative events
    skill_refs: Dict[str, str] = field(default_factory=lambda: {
        "research_evidence": "", "calibration": "", "headless": "", "visualization": "",
    })
    formal_ledger_refs: List[str] = field(default_factory=list)    # RE formal objects, by reference
    diagnoses: List[Dict[str, Any]] = field(default_factory=list)
    analyses: List[Dict[str, Any]] = field(default_factory=list)
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    evidence: List[EvidenceItem] = field(default_factory=list)
    interactions: Dict[str, InteractionEvent] = field(default_factory=dict)
    provenance: List[Dict[str, Any]] = field(default_factory=list)
    version_counter: int = 1

    def __post_init__(self) -> None:
        if not self.stage_status:
            self.stage_status = {s.value: StageStatus.NOT_STARTED.value for s in STAGE_ORDER}
            self.stage_status[StageID.P1.value] = StageStatus.DISCUSSING.value

    @property
    def context_version(self) -> str:
        return "cv%d" % self.version_counter

    def bump_version(self, reason: str) -> str:
        self.version_counter += 1
        self.provenance.append({
            "version": self.context_version, "reason": reason, "at": _now(),
            "stage": self.current_stage.value,
        })
        return self.context_version

    def add_evidence(self, item: EvidenceItem) -> EvidenceItem:
        errors = item.validate()
        if errors:
            raise ValueError("证据无效: %s" % "; ".join(errors))
        self.evidence.append(item)
        self.bump_version("evidence:%s" % item.kind.value)
        return item

    def add_decision(self, decision: DecisionRecord) -> DecisionRecord:
        self.decisions[decision.decision_id] = decision
        self.bump_version("decision:%s" % decision.topic)
        return decision

    def add_parameter(self, parameter: ParameterRecord) -> ParameterRecord:
        self.parameters[parameter.parameter_id] = parameter
        self.bump_version("parameter:%s" % parameter.name)
        return parameter

    def add_artifact(self, artifact: Dict[str, Any]) -> Dict[str, Any]:
        self.artifacts.append(dict(artifact))
        self.bump_version("artifact:%s" % artifact.get("name", "unnamed"))
        return artifact

    def set_stage_status(self, stage: StageID, status: StageStatus, reason: str) -> None:
        self.stage_status[stage.value] = status.value
        self.bump_version("stage:%s:%s:%s" % (stage.value, status.value, reason))

    def snapshot(self) -> Dict[str, Any]:
        return {
            "research_task": {
                "research_task_id": self.research_task_id, "title": self.title,
                "current_stage": self.current_stage.value,
                "stage_status": dict(self.stage_status),
                "context_version": self.context_version,
                "objectives": list(self.objectives),
                "research_questions": list(self.research_questions),
                "hypotheses": list(self.hypotheses),
                "constraints": list(self.constraints),
                "discussion": dict(self.discussion),
                "decisions": [d.to_dict() for d in self.decisions.values()],
                "authorizations": list(self.authorizations),
                "parameters": [p.to_dict() for p in self.parameters.values()],
                "experiments": list(self.experiments),
                "models": list(self.models),
                "simulations": list(self.simulations),
                "run_events": list(self.run_events),
                "skill_refs": dict(self.skill_refs),
                "formal_ledger_refs": list(self.formal_ledger_refs),
                "diagnoses": list(self.diagnoses),
                "analyses": list(self.analyses),
                "artifacts": list(self.artifacts),
                "evidence": [e.to_dict() for e in self.evidence],
                "interactions": [i.to_dict() for i in self.interactions.values()],
                "provenance": list(self.provenance),
            }
        }


# --- ARCH-001: capability-aware completion conditions -----------------------
# RE M1-M6 scientific modules are NOT_IMPLEMENTED (see pfc-research-evidence
# IMPLEMENTATION_STATE). Stage completion conditions that say "reviewed_by_re"
# or "registered_by_re" cannot be truthfully met in that state, which forced
# every P1/P2 close to rely on a provisional assumption (a laundering risk).
# These aliases express the DEGRADED but honest condition that IS achievable:
# a design-layer review receipt with explicit NOT_VERIFIED labelling.
# Default behaviour is unchanged (re_modules_implemented=True), so existing
# callers and tests are unaffected.
DEGRADED_RE_CONDITION_ALIASES: Dict[str, str] = {
    "experiment_design_reviewed_by_re": "experiment_design_review_receipt_labeled",
    "formal_objects_registered_by_re": "formal_objects_registration_receipt_labeled",
    "calibration_record_registered_by_re": "calibration_record_registration_deferred_labeled",
}


def effective_completion_conditions(stage: "StageID",
                                    re_modules_implemented: bool = True) -> List[str]:
    """Return the truthful completion-condition list for `stage`.

    When ``re_modules_implemented`` is False, RE-dependent conditions are
    replaced by their explicitly-labelled degraded aliases. The caller must
    supply the matching condition key in ``conditions_met`` and keep the
    NOT_VERIFIED status in the receipt — this module never upgrades it to PASS.
    """
    base = list(STAGE_COMPLETION.get(stage, []))
    if re_modules_implemented:
        return base
    return [DEGRADED_RE_CONDITION_ALIASES.get(c, c) for c in base]


__all__ = [
    "StageID", "StageStatus", "SkillTaskStatus", "ModuleTaskStatus", "RunEventType",
    "EvidenceKind", "ParameterStatus", "ConfirmationStatus", "DecisionStatus",
    "InteractionStatus", "STAGE_ORDER", "STAGE_LABELS", "STAGE_ARTIFACTS",
    "STAGE_COMPLETION", "STAGE_SKILL_HINTS", "STAGE_MODULE_HINTS",
    "DEGRADED_RE_CONDITION_ALIASES", "effective_completion_conditions",
    "EvidenceItem", "ParameterRecord", "DecisionRecord", "InteractionEvent",
    "ResearchTask", "_uid", "_now",
]
