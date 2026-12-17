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
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional

from .spec_contracts import (
    TargetUse,
    assert_target_isolation,
    promote_evidence,
    EvidenceLabel,
)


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

    @classmethod
    def create(cls, protocol_id: str, condition_definition: Mapping[str, Any],
               channel_tolerances: Mapping[str, float],
               calibration_target_ids: List[str],
               validation_target_ids: List[str],
               failure_mode_criteria: str = "",
               repeatability: Optional[Mapping[str, Any]] = None,
               applicability_scope: str = "",
               registered_at: str = "",
               acceptance_rule: str = "ALL_CHANNELS") -> "ValidationProtocol":
        """Create a protocol; target isolation between calibration and
        independent-validation conditions is asserted at creation time."""
        summary = assert_target_isolation(
            [TargetUse(t, "calibration") for t in calibration_target_ids]
            + [TargetUse(t, "validation") for t in validation_target_ids])
        proto = cls(
            protocol_id=protocol_id, version=1,
            condition_definition=dict(condition_definition),
            channel_tolerances={str(k): float(v)
                                for k, v in channel_tolerances.items()},
            acceptance_rule=acceptance_rule,
            failure_mode_criteria=failure_mode_criteria,
            repeatability=dict(repeatability or {}),
            applicability_scope=applicability_scope,
            calibration_target_ids=list(summary["calibration"]),
            validation_target_ids=list(summary["validation"]),
            registered_at=registered_at)
        return proto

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
        }

    def lock(self) -> str:
        """Lock the protocol and record its content hash; irreversible."""
        if self.locked:
            return self.protocol_hash
        self.protocol_hash = _canonical_hash(self.content())
        self.locked = True
        return self.protocol_hash

    def revise(self, reason: str, registered_at: str = "") -> "ValidationProtocol":
        """Create a NEW version; the old protocol object stays untouched."""
        if not self.locked:
            raise ValueError("未锁定协议不得修订；请先 lock() 再 revise()")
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

    def _promote_to_validated(self, req: TrialRequest) -> None:
        if req.stage is not EvidenceStage.PFC_VERIFIED:
            raise ValueError("只有 PFC_VERIFIED 可申请独立验证提升")
        if req.validation_status == "VALIDATION_FAILED":
            raise ValueError("该请求已判定 VALIDATION_FAILED；不得反复用验证"
                             "集调参直至通过，如需再验证请重新标定或新建请求")
        if req.receipt is None:
            raise ValueError("缺少真实运行回执")
        # protocol must be provided, locked, and preregistered BEFORE the run
        proto = None
        for p in self.protocols.values():
            if req.request_id in getattr(p, "_request_ids", []):
                proto = p
                break
        if proto is None:
            raise ValueError("未登记预注册独立验证协议，不得升为 "
                             "SCIENTIFICALLY_VALIDATED")
        if not proto.locked:
            raise ValueError("预注册协议未锁定，不得升为 SCIENTIFICALLY_VALIDATED")
        executed_at = req.receipt.executed_at
        if not proto.registered_at:
            raise ValueError("预注册协议缺少登记时间，无法证明先于结果的预注册；"
                             "不得升为 SCIENTIFICALLY_VALIDATED")
        if executed_at and \
                str(proto.registered_at) > str(executed_at):
            raise ValueError("预注册协议登记时间晚于运行时间：PREREGISTRATION_VIOLATION")
        result = getattr(req, "_validation_result", None)
        if not isinstance(result, Mapping):
            raise ValueError("缺少独立验证结果记录，验证状态保持 NOT_VERIFIED")
        # every protocol channel must have been measured; incomplete coverage
        # keeps the status NOT_VERIFIED (never a silent partial pass)
        measured = set(result.get("channel_errors", {}))
        unmeasured = sorted(set(proto.channel_tolerances) - measured)
        if unmeasured:
            raise ValueError("预注册协议通道未全部测量: %s；验证状态保持 "
                             "NOT_VERIFIED，不得部分通过" % unmeasured)
        extra = sorted(measured - set(proto.channel_tolerances))
        if extra:
            req.log("EXTRA_VALIDATION_CHANNELS", {
                "channels": extra,
                "note": "超出预注册协议的通道不计入验收，仅作附加诊断"})
        failed_channels = [
            {"channel": c, "error": float(v.get("error", float("inf"))),
             "tolerance": float(proto.channel_tolerances.get(c, float("inf")))}
            for c, v in result.get("channel_errors", {}).items()
            if not v.get("met", False)]
        repeatability_ok = bool(result.get("repeatability_satisfied", False))
        failure_mode_ok = bool(result.get("failure_mode_ok", False))
        if failed_channels or not repeatability_ok or not failure_mode_ok:
            req.validation_status = "VALIDATION_FAILED"
            req.log("VALIDATION_FAILED", {
                "failed_channels": failed_channels,
                "repeatability_satisfied": repeatability_ok,
                "failure_mode_ok": failure_mode_ok,
                "note": "验证失败如实输出，不自动放宽阈值"})
            raise ValueError("独立验证未通过预注册协议全部条款：VALIDATION_FAILED")
        req.stage = EvidenceStage.SCIENTIFICALLY_VALIDATED
        req.validation_status = "INDEPENDENTLY_VALIDATED"

    # -- validation protocol registration ------------------------------------
    def register_protocol(self, protocol: ValidationProtocol,
                          request_ids: Optional[List[str]] = None) -> ValidationProtocol:
        if protocol.protocol_id in self.protocols:
            raise ValueError("protocol_id 已存在；修订请使用 revise() 新建版本")
        if request_ids:
            protocol._request_ids = list(request_ids)  # type: ignore[attr-defined]
        self.protocols[protocol.protocol_id] = protocol
        self.events.append({"event": "REGISTER_PROTOCOL",
                            "protocol_id": protocol.protocol_id,
                            "locked": protocol.locked})
        return protocol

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
        req._validation_result = {  # type: ignore[attr-defined]
            "channel_errors": {str(c): dict(v)
                               for c, v in channel_errors.items()},
            "repeatability_satisfied": bool(repeatability_satisfied),
            "failure_mode_ok": bool(failure_mode_ok),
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
        proto = None
        for p in self.protocols.values():
            if req.request_id in getattr(p, "_request_ids", []):
                proto = p
                break
        missing = []
        if receipt is None:
            missing.append("real_run: NOT_RUN")
        else:
            if not receipt.provenance_complete:
                missing.append("provenance: UNKNOWN (缺失字段不补造)")
        if proto is None or not proto.locked:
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
                "protocol_id": proto.protocol_id,
                "version": proto.version,
                "hash": proto.protocol_hash,
                "locked": proto.locked,
            } if proto else None,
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
    "EvidenceStage", "RunQuality", "BACKFLOW_POLICY", "ModelConditionSnapshot",
    "OperationPermit", "RunReceipt", "ValidationProtocol", "TrialRequest",
    "classify_run_quality", "backflow_decision", "ClosureLedger",
]
