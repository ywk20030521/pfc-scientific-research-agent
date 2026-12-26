"""Shared workflow decision policy for gateway transitions and host hooks."""

from __future__ import annotations

import hashlib
import json
from itertools import pairwise
from pathlib import Path
from typing import Any

from . import readiness
from .layout import resource
from .runtime import TECHNICAL_STATES


_STAGES = ("PROJECT_READY", "RESEARCH_PLANNING", "CALIBRATION_READY", *TECHNICAL_STATES)
STATE_ORDER = {state: index for index, state in enumerate(_STAGES)}
NEXT_STATE = dict(pairwise(_STAGES))

STAGE_ACTIONS = {
    "RESEARCH_PLANNING": [
        "记录 P1 研究问题、假设和证据需求",
        "完成 P1 设计一致性检查",
    ],
    "CALIBRATION_READY": [
        "加载已批准的 P1 方案",
        "进入 P2 参数设计与标定",
    ],
    "SIMULATION_READY": [
        "绑定模型、参数集和 Run 配置",
        "生成精确执行范围并等待单独操作许可",
    ],
    "DATA_READY": [
        "重读正式 Run 交付并执行数据完整性验证",
        "进入 P4 分析准备",
    ],
    "ANALYSIS_READY": [
        "执行 SV 分析并核验来源链",
        "进入证据审查准备",
    ],
    "EVIDENCE_REVIEW": [
        "登记 RE 技术证据并核验对象引用",
        "准备结论范围决策",
    ],
    "REPORT_READY": [
        "提交结论范围验证",
        "生成技术同源链报告",
    ],
}

NEXT_TOOL_CALLS = {
    "RESEARCH_PLANNING": ["workflow_advance"],
    "CALIBRATION_READY": ["cv_calibrate"],
    "SIMULATION_READY": ["execution_credential_issue"],
    "DATA_READY": ["hl_finalize_run"],
    "ANALYSIS_READY": ["sv_analyze"],
    "EVIDENCE_REVIEW": ["re_register"],
    "REPORT_READY": ["workflow_verify"],
}

# Required objects that are produced atomically by the formal operation that
# commits the target transition (VerificationService binds the object together
# with the verified assertion). They must never be reported as missing
# prerequisites that require a separate workflow_bind.
OPERATION_PRODUCED_OBJECTS = {
    "DATA_READY": {"simulation_run", "dataset", "artifact_manifest"},
    "ANALYSIS_READY": {"analysis_result"},
    "EVIDENCE_REVIEW": {"calibration_record", "evidence"},
    "REPORT_READY": {"report_scope"},
}

# A decision cannot be requested before the object it approves exists. The
# topic stays in readiness accounting, but it is removed from the actionable
# next_question_group while the object is missing (BUG-09).
TOPIC_REQUIRES_OBJECT = {
    "参数方案批准": "calibration_plan",
    "参数批准": "calibration_plan",
}

# Semantic resume actions must map to tools the gateway actually exposes.
NEXT_TOOLS_BY_ACTION = {
    "workflow_bind": ["workflow_bind"],
    "workflow_decide": ["workflow_decide"],
    "workflow_status": ["workflow_status"],
    "workflow_advance": ["workflow_advance"],
    "workflow_create": ["workflow_create"],
    "query_operation_status": ["hl_run_status"],
    "reconcile_operation": ["workflow_reconcile"],
    "prepare_operation_permit": ["workflow_decide", "execution_credential_issue"],
    "start_new_or_follow_up_workflow": ["workflow_create"],
}


def next_tool_calls_for(action: str) -> list[str]:
    """Return only real gateway tool names for a semantic resume action."""
    return list(NEXT_TOOLS_BY_ACTION.get(str(action), []))


def display_stage(state: str) -> str:
    return {
        "PROJECT_READY": "P1",
        "RESEARCH_PLANNING": "P1",
        "CALIBRATION_READY": "P2",
        "SIMULATION_READY": "P3",
        "DATA_READY": "P4",
        "ANALYSIS_READY": "P4",
        "EVIDENCE_REVIEW": "P4",
        "REPORT_READY": "P4",
        "BLOCKED": "HOLD",
        "FAILED": "HOLD",
        "INTERRUPTED": "HOLD",
        "RECOVERY_REQUIRED": "P3",
        "SAFETY_STOPPED": "HOLD",
        "CANCELLED": "HOLD",
    }.get(state, "P1")


def state_index(state: str) -> int | None:
    return STATE_ORDER.get(state)


def next_state(state: str) -> str | None:
    return NEXT_STATE.get(state)


def load(root: str | Path | None = None) -> dict[str, Any]:
    return readiness.load_gates(root)


def question_policy(root: str | Path | None = None) -> dict[str, Any]:
    return dict(load(root).get("question_policy") or {})


def _confirmed_records(decisions: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Only real USER_INPUT confirmations participate in readiness."""
    records: list[dict[str, str]] = []
    for item in decisions:
        if item.get("status") != "CONFIRMED":
            continue
        response = item.get("user_response")
        if not isinstance(response, dict):
            continue
        if response.get("confirmed") is not True:
            continue
        if response.get("source") != "USER_INPUT":
            continue
        records.append({
            "topic": str(item.get("topic") or ""),
            "content": str(response.get("content") or ""),
        })
    return records


def missing_readiness(
    stage: str,
    confirmed_topics: list[str],
    *,
    root: str | Path | None = None,
    decisions: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Required topics after applying mandatory/conditional policy."""
    if decisions is not None:
        result = readiness.evaluate(stage, decisions=decisions)
    else:
        result = readiness.evaluate(stage, confirmed_topics)
    return list(result["required"])



def state_topics(
    state: str,
    *,
    root: str | Path | None = None,
) -> list[str]:
    gates = load(root).get("canonical_state_topics") or {}
    return [str(item) for item in gates.get(state, [])]


def transition_requirements(
    target_state: str,
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    gates = load(root).get("transition_decisions") or {}
    value = gates.get(target_state)
    return dict(value) if isinstance(value, dict) else {}


def _state_machine(root: str | Path | None = None) -> dict[str, Any]:
    base = Path(root) if root else Path(__file__).resolve().parents[2]
    value = json.loads(
        (resource(base, "workflow") / "state_machine.json").read_text(encoding="utf-8")
    )
    if not isinstance(value, dict):
        raise ValueError("STATE_MACHINE_INVALID")
    return value


def build_stage_entry_plan(
    current_state: str,
    target_state: str,
    workflow: dict[str, Any],
    decisions: list[dict[str, Any]],
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Build the one deterministic plan shared by Gateway, hooks, and chat."""
    transitions = (_state_machine(root).get("transitions") or {}).get(
        current_state
    ) or {}
    rule = transitions.get(target_state)
    if not isinstance(rule, dict):
        raise ValueError(
            "WORKFLOW_STAGE_INVALID:%s->%s" % (current_state, target_state)
        )

    objects = workflow.get("objects") or {}
    required_objects = [str(item) for item in rule.get("required_objects") or []]
    missing_objects = [
        object_type
        for object_type in required_objects
        if (objects.get(object_type) or {}).get("verified") is not True
        or (objects.get(object_type) or {}).get("stale") is True
    ]
    produced_objects = OPERATION_PRODUCED_OBJECTS.get(target_state, set())
    blocking_missing = [
        object_type for object_type in missing_objects
        if object_type not in produced_objects
    ]
    requirements = transition_requirements(target_state, root=root)
    actual_records = _confirmed_records(decisions)
    actual_topics = [record["topic"] for record in actual_records]
    evaluation: dict[str, Any] = {
        "required": [],
        "mandatory_missing": [],
        "conditional_missing": [],
        "advisory": [],
        "skipped_conditional": [],
        "not_applicable": [],
        "invalid_not_applicable": [],
        "next_question_group": [],
        "policy": question_policy(root),
    }
    missing_topics: list[str] = []
    readiness_stage = str(requirements.get("readiness") or "")
    if readiness_stage:
        evaluation = readiness.evaluate(
            readiness_stage,
            decisions=actual_records,
        )
        missing_topics.extend(evaluation["required"])
    for topic in requirements.get("confirmed_topics") or []:
        if not any(str(topic) in actual for actual in actual_topics):
            missing_topics.append(str(topic))
    if current_state in TECHNICAL_STATES:
        # The formal operation performed at a technical state has its own
        # authoritative user decision topics (analysis question, plot
        # authorization, evidence review, conclusion scope).
        for topic in state_topics(current_state, root=root):
            if not any(topic in actual for actual in actual_topics):
                missing_topics.append(topic)
    missing_topics = list(dict.fromkeys(missing_topics))
    next_question_group = list(evaluation.get("next_question_group") or [])
    if blocking_missing:
        # An approval cannot be asked before the object it approves exists.
        # Keep the topic in the readiness report, but do not put it in the
        # actionable question group until workflow_bind has created it.
        dependent = {
            topic
            for topic in missing_topics
            if TOPIC_REQUIRES_OBJECT.get(topic) in blocking_missing
        }
        next_question_group = [
            topic for topic in next_question_group if topic not in dependent
        ]
    if not next_question_group and missing_topics and not blocking_missing:
        next_question_group = missing_topics[
            : int(evaluation["policy"].get("max_related_questions_per_panel") or 3)
        ]

    if blocking_missing:
        status = "BLOCKED"
    elif missing_topics:
        status = "NEEDS_USER"
    else:
        status = "READY"

    if blocking_missing:
        next_calls = ["workflow_bind"]
    elif missing_topics:
        next_calls = ["workflow_decide"]
    else:
        next_calls = list(NEXT_TOOL_CALLS.get(target_state, []))
    object_hash = hashlib.sha256(
        json.dumps(
            {
                object_type: objects.get(object_type, {}).get("content_hash")
                for object_type in required_objects
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    idempotency_key = "%s->%s:version-%s:objects-%s" % (
        current_state,
        target_state,
        int(workflow.get("record_version") or 0),
        object_hash[:12],
    )
    return {
        "status": status,
        "from_state": current_state,
        "target_state": target_state,
        "display_stage": display_stage(target_state),
        "automatic_actions": list(STAGE_ACTIONS.get(target_state, [])),
        "required_user_decisions": missing_topics,
        "next_question_group": next_question_group,
        "mandatory_missing": list(evaluation.get("mandatory_missing") or []),
        "conditional_missing": list(evaluation.get("conditional_missing") or []),
        "advisory_topics": list(evaluation.get("advisory") or []),
        "skipped_conditional": list(evaluation.get("skipped_conditional") or []),
        "not_applicable_topics": list(evaluation.get("not_applicable") or []),
        "invalid_not_applicable_topics": list(
            evaluation.get("invalid_not_applicable") or []
        ),
        "question_policy": dict(evaluation.get("policy") or {}),
        "missing_objects": missing_objects,
        "blocking_missing_objects": blocking_missing,
        "produced_objects": sorted(produced_objects),
        "missing_topics": missing_topics,
        "missing_receipts": [],
        "authorization_required": False,
        "post_entry_authorization_required": target_state
        == "SIMULATION_READY",
        "next_tool_calls": next_calls,
        "idempotency_key": idempotency_key,
    }


_SUCCESS_RECEIPT_STATUSES = frozenset({"SUCCEEDED", "PASS"})


def _receipt_summary(item: dict[str, Any]) -> dict[str, Any]:
    arguments = item.get("arguments")
    if not isinstance(arguments, dict):
        arguments = {}
    return {
        "receipt_id": str(item.get("receipt_id") or item.get("record_path") or ""),
        "operation": str(item.get("operation") or ""),
        "status": str(item.get("status") or ""),
        "verification_status": str(item.get("verification_status") or ""),
        "error": item.get("error"),
        "output_refs": [str(ref) for ref in item.get("output_refs") or []],
        "arguments": arguments,
        "updated_utc": item.get("updated_utc"),
    }


def trusted_postprocessing_stage(workflow: dict[str, Any]) -> str | None:
    """Return the highest verified post-processing stage, or None.

    Only signed workflow objects/assertions count as trusted data. When a
    plotting, analysis or report step was interrupted after data verification,
    recovery must resume from this stage instead of returning to solving.
    """
    objects = workflow.get("objects") or {}
    assertions = workflow.get("assertions") or {}
    bindings = workflow.get("assertion_bindings") or {}

    def verified(name: str) -> bool:
        entry = objects.get(name) or {}
        return entry.get("verified") is True and entry.get("stale") is not True

    def assertion_ok(name: str, value: str) -> bool:
        binding = bindings.get(name) or {}
        return (
            assertions.get(name) == value
            and binding.get("trusted") is True
            and binding.get("status") != "STALE"
        )

    if verified("report_scope") and assertion_ok(
        "claim_scope", "TECHNICAL_SAME_SOURCE_CHAIN_ONLY"
    ):
        return "REPORT_READY"
    if verified("evidence") and assertion_ok("evidence_integrity", "PASS"):
        return "EVIDENCE_REVIEW"
    if verified("analysis_result") and assertion_ok("source_integrity", "PASS"):
        return "ANALYSIS_READY"
    if verified("dataset") and assertion_ok("data_verification", "PASS"):
        return "DATA_READY"
    return None


_trusted_postprocessing_stage = trusted_postprocessing_stage


def _workflow_run_state(workflow: dict[str, Any]) -> dict[str, Any] | None:
    """Read the bound Run's terminal task state when available (read-only)."""
    objects = workflow.get("objects") or {}
    binding = objects.get("run_config") or {}
    if binding.get("verified") is not True:
        return None
    path = Path(str(binding.get("resolved_path") or binding.get("object_ref") or ""))
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    project = str(config.get("project_path") or "")
    run_id = str(config.get("new_run_id") or config.get("run_id") or "")
    if not project or not run_id:
        return None
    run_path = Path(project) / "runs" / run_id / "metadata" / "run.json"
    try:
        data = json.loads(run_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {
        "run_id": str(data.get("run_id") or run_id),
        "task_status": str(data.get("task_status") or ""),
        "task_id": str(data.get("mcp_task_id") or ""),
        "error": data.get("error"),
        "start_time": data.get("start_time"),
        "end_time": data.get("end_time"),
    }


def build_resume_packet(
    current_state: str,
    workflow: dict[str, Any],
    decisions: list[dict[str, Any]],
    *,
    target_state: str | None = None,
    pending_operations: list[dict[str, Any]] | None = None,
    recent_operations: list[dict[str, Any]] | None = None,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Build the deterministic cross-session recovery view.

    This is a read-only projection of signed workflow and ledger state. It
    never creates a user decision and never grants an operation permit.
    """
    target = target_state or next_state(current_state)
    pending_operations = list(pending_operations or [])
    closed_operations = sorted(
        [
            item for item in (recent_operations or [])
            if str(item.get("status") or "") not in {
                "STARTED", "PARTIAL", "EXECUTED_UNRECORDED", "UNTRUSTED",
            }
        ],
        key=lambda item: (
            str(item.get("updated_utc") or item.get("created_utc") or ""),
            str(item.get("created_utc") or ""),
            int(item.get("chronology_ns") or 0),
            str(item.get("receipt_id") or ""),
        ),
    )
    last_attempt_raw = closed_operations[-1] if closed_operations else None
    last_valid_raw = next(
        (
            item for item in reversed(closed_operations)
            if str(item.get("status") or "") in _SUCCESS_RECEIPT_STATUSES
        ),
        None,
    )
    last_attempt = (
        _receipt_summary(last_attempt_raw) if last_attempt_raw else None
    )
    last_valid_result = (
        _receipt_summary(last_valid_raw) if last_valid_raw else None
    )
    last_failed = bool(
        last_attempt_raw
        and str(last_attempt_raw.get("status") or "")
        not in _SUCCESS_RECEIPT_STATUSES
    )
    failure_reason = (
        str(
            (last_attempt_raw.get("error") or "")
            or (last_attempt_raw.get("verification_status") or "")
            or (last_attempt_raw.get("status") or "")
        )
        if last_failed
        else None
    )
    last_outcome_unknown = bool(
        last_attempt_raw
        and (
            str(last_attempt_raw.get("verification_status") or "")
            == "UNKNOWN_OUTCOME"
            or str(last_attempt_raw.get("status") or "")
            in {"PARTIAL", "UNKNOWN", "UNKNOWN_OUTCOME"}
        )
    )
    run_state = _workflow_run_state(workflow)
    run_task_status = str((run_state or {}).get("task_status") or "")
    run_failed = run_task_status in {
        "FAILED", "INTERRUPTED", "TIMEOUT_UNKNOWN", "CANCELLED",
    }
    if run_failed:
        run_error = (run_state or {}).get("error")
        if isinstance(run_error, dict):
            run_error_text = str(run_error.get("message") or run_error.get("type") or "")
        else:
            run_error_text = str(run_error or "")
        if not failure_reason:
            failure_reason = "RUN_%s: %s" % (
                run_task_status,
                run_error_text or "no error detail",
            )
        if last_attempt is None:
            last_attempt = {
                "receipt_id": None,
                "operation": "run.execute",
                "status": run_task_status,
                "task_status": run_task_status,
                "run_id": run_state.get("run_id"),
                "task_id": run_state.get("task_id"),
                "run_error": run_error_text or None,
                "error": run_error_text or None,
            }
        else:
            last_attempt = {
                **last_attempt,
                "run_id": run_state.get("run_id"),
                "task_id": run_state.get("task_id"),
                "task_status": run_task_status,
                "run_error": run_error_text or None,
            }
    post_base = trusted_postprocessing_stage(workflow)
    stale_objects = sorted(
        name
        for name, obj in (workflow.get("objects") or {}).items()
        if isinstance(obj, dict) and obj.get("stale") is True
    )
    stale_assertions = sorted(
        name
        for name, binding in (workflow.get("assertion_bindings") or {}).items()
        if isinstance(binding, dict) and binding.get("status") == "STALE"
    )
    open_interactions = [
        {
            "interaction_id": str(
                item.get("interaction_id") or item.get("decision_id") or ""
            ),
            "topic": str(item.get("topic") or ""),
            "decision_kind": str(item.get("decision_kind") or ""),
        }
        for item in decisions
        if item.get("status") == "OPEN"
    ]
    must_not = [
        "invent_or_reuse_a_user_decision",
        "skip_an_operation_permit",
        "resubmit_an_unknown_task",
        "treat_runtime_health_as_pfc_identity",
    ]
    if stale_objects or stale_assertions:
        must_not.append("treat_stale_results_as_current")

    if pending_operations or last_outcome_unknown:
        plan = None
        resume_status = (
            "PENDING_OPERATION" if pending_operations else "OUTCOME_UNKNOWN"
        )
        next_action = "reconcile_operation"
        next_topics = []
        must_not.append("resubmit_an_unreconciled_operation")
        must_not.append("submit_a_duplicate_operation")
        for item in pending_operations:
            for rule in item.get("must_not") or []:
                if str(rule) not in must_not:
                    must_not.append(str(rule))
        if last_failed:
            must_not.append("reuse_consumed_operation_permit")
        if current_state == "SIMULATION_READY":
            target = current_state
    elif current_state == "SIMULATION_READY":
        required_objects = ("model", "parameter_set", "run_config")
        missing_objects = [
            object_type
            for object_type in required_objects
            if (
                (workflow.get("objects") or {}).get(object_type) or {}
            ).get("verified") is not True
        ]
        plan = None
        target = current_state
        if missing_objects:
            resume_status = "BLOCKED"
            next_action = "workflow_bind"
            next_topics = []
        elif run_failed:
            resume_status = "RUN_FAILED"
            next_action = "prepare_operation_permit"
            next_topics = []
            must_not.append("resubmit_the_failed_run_without_new_authorization")
            must_not.append("reuse_consumed_operation_permit")
        else:
            resume_status = "READY_FOR_P3_OPERATION"
            next_action = "prepare_operation_permit"
            next_topics = []
    elif target and current_state not in {
        "SAFETY_STOPPED",
        "RECOVERY_REQUIRED",
        "BLOCKED",
        "FAILED",
        "INTERRUPTED",
    }:
        plan = build_stage_entry_plan(
            current_state,
            target,
            workflow,
            decisions,
            root=root,
        )
        if plan["status"] == "READY":
            next_action = (
                str(plan["next_tool_calls"][0])
                if plan["next_tool_calls"]
                else "workflow_status"
            )
            resume_status = "READY_FOR_NEXT_ACTION"
            next_topics: list[str] = []
        elif plan["status"] == "NEEDS_USER":
            next_action = "workflow_decide"
            resume_status = "NEEDS_USER"
            next_topics = list(
                plan.get("next_question_group")
                or plan["required_user_decisions"]
            )
            must_not.append("repeat_confirmed_p1_or_p2_topics")
            must_not.append("ask_more_than_three_unrelated_questions_per_panel")
        else:
            next_action = "workflow_bind"
            resume_status = "BLOCKED"
            next_topics = list(plan["required_user_decisions"])
    elif current_state == "SAFETY_STOPPED":
        plan = None
        target = "CANCELLED"
        resume_status = "TERMINAL_CANCELLATION_REQUIRED"
        next_action = "workflow_advance"
        next_topics = []
        must_not.append("resume_after_safety_stop")
    elif current_state == "RECOVERY_REQUIRED" and post_base in {
        "DATA_READY", "ANALYSIS_READY", "EVIDENCE_REVIEW", "REPORT_READY",
    }:
        # Verified data already exists: continue post-processing from the
        # highest trusted stage and never fall back to solving.
        if post_base == "REPORT_READY":
            plan = None
            target = "REPORT_READY"
            resume_status = "COMPLETE"
            next_action = "start_new_or_follow_up_workflow"
            next_topics = []
        else:
            target = next_state(post_base)
            plan = build_stage_entry_plan(
                post_base, target, workflow, decisions, root=root,
            )
            if plan["status"] == "READY":
                next_action = (
                    str(plan["next_tool_calls"][0])
                    if plan["next_tool_calls"]
                    else "workflow_status"
                )
                resume_status = "POST_PROCESSING_READY"
                next_topics = []
            elif plan["status"] == "NEEDS_USER":
                next_action = "workflow_decide"
                resume_status = "POST_PROCESSING_NEEDS_USER"
                next_topics = list(
                    plan.get("next_question_group")
                    or plan["required_user_decisions"]
                )
            else:
                next_action = "workflow_bind"
                resume_status = "POST_PROCESSING_BLOCKED"
                next_topics = list(plan["required_user_decisions"])
        must_not.append("resubmit_solve_when_trusted_data_exists")
        must_not.append("skip_verified_stages")
    elif current_state == "RECOVERY_REQUIRED":
        plan = None
        target = "SIMULATION_READY"
        resume_status = "RECOVERY_DECISION_REQUIRED"
        next_action = "workflow_decide"
        next_topics = ["恢复条件与旧 Run 处置"]
        must_not.append("resume_without_recovery_permit")
    elif current_state in {"BLOCKED", "FAILED", "INTERRUPTED"} and post_base in {
        "DATA_READY", "ANALYSIS_READY", "EVIDENCE_REVIEW", "REPORT_READY",
    }:
        if post_base == "REPORT_READY":
            plan = None
            target = "REPORT_READY"
            resume_status = "COMPLETE"
            next_action = "start_new_or_follow_up_workflow"
            next_topics = []
        else:
            target = next_state(post_base)
            plan = build_stage_entry_plan(
                post_base, target, workflow, decisions, root=root,
            )
            if plan["status"] == "READY":
                next_action = (
                    str(plan["next_tool_calls"][0])
                    if plan["next_tool_calls"]
                    else "workflow_status"
                )
                resume_status = "POST_PROCESSING_READY"
                next_topics = []
            elif plan["status"] == "NEEDS_USER":
                next_action = "workflow_decide"
                resume_status = "POST_PROCESSING_NEEDS_USER"
                next_topics = list(
                    plan.get("next_question_group")
                    or plan["required_user_decisions"]
                )
            else:
                next_action = "workflow_bind"
                resume_status = "POST_PROCESSING_BLOCKED"
                next_topics = list(plan["required_user_decisions"])
        must_not.append("resubmit_solve_when_trusted_data_exists")
        must_not.append("skip_verified_stages")
    elif current_state in {"BLOCKED", "FAILED", "INTERRUPTED"}:
        plan = None
        target = "RECOVERY_REQUIRED"
        resume_status = "RECOVERY_REQUIRED"
        next_action = "workflow_advance"
        next_topics = []
        must_not.append("resume_without_recovery_permit")
    else:
        plan = None
        next_topics = []
        if current_state == "REPORT_READY":
            resume_status = "COMPLETE"
            next_action = "start_new_or_follow_up_workflow"
        elif current_state == "CANCELLED":
            resume_status = "CANCELLED"
            next_action = "start_new_or_follow_up_workflow"
        else:
            resume_status = "HOLD"
            next_action = "workflow_status"

    if last_failed and next_action != "reconcile_operation":
        must_not.append("resubmit_the_failed_operation_without_new_authorization")
        must_not.append("reuse_consumed_operation_permit")
    if current_state in {"DATA_READY", "ANALYSIS_READY", "EVIDENCE_REVIEW"} or (
        post_base in {"DATA_READY", "ANALYSIS_READY", "EVIDENCE_REVIEW"}
    ):
        for rule in (
            "resubmit_solve_when_trusted_data_exists",
            "skip_verified_stages",
        ):
            if rule not in must_not:
                must_not.append(rule)

    if plan is not None:
        next_tool_calls = [
            str(item) for item in plan.get("next_tool_calls") or [] if item
        ]
    else:
        next_tool_calls = next_tool_calls_for(next_action)
    if next_action == "reconcile_operation" and pending_operations:
        recommended: list[str] = []
        for item in pending_operations:
            for name in item.get("recommended_tool_calls") or []:
                text = str(name)
                if text and text not in recommended:
                    recommended.append(text)
        if recommended:
            next_tool_calls = recommended
    if (
        current_state == "RECOVERY_REQUIRED"
        and not pending_operations
        and post_base not in {
            "DATA_READY", "ANALYSIS_READY", "EVIDENCE_REVIEW", "REPORT_READY",
        }
    ):
        next_tool_calls = ["workflow_decide", "workflow_advance"]

    next_action_detail = ""
    if run_failed:
        next_action_detail = (
            "本实验最近一次 Run %s 任务状态为 %s（%s）；旧操作许可已消费，"
            "原 Run 不可覆写。须先诊断并修复原因，取得新的运行许可后新建 Run，"
            "禁止重复提交旧 Run 或复用旧许可。"
            % (
                (run_state or {}).get("run_id") or "",
                run_task_status,
                failure_reason,
            )
        )
    elif failure_reason:
        next_action_detail = (
            "本实验最近一次操作 %s 未成功（%s）；旧许可已消费，"
            "恢复时不得重复提交旧尝试。请按下面唯一的下一步继续。"
            % (
                (last_attempt or {}).get("operation") or "operation",
                failure_reason,
            )
        )
    elif next_action == "reconcile_operation":
        next_action_detail = (
            "存在未决或结果不明的操作，必须先对账，禁止重复提交。"
        )
    elif post_base in {
        "DATA_READY", "ANALYSIS_READY", "EVIDENCE_REVIEW",
    }:
        next_action_detail = (
            "已有可信数据（%s），仅补做缺失的后处理步骤，不重新求解；"
            "按 next_tool_calls 继续执行，直到交付核验完成。"
            % post_base
        )

    if (
        (stale_objects or stale_assertions)
        and resume_status in {
            "COMPLETE", "READY_FOR_NEXT_ACTION", "POST_PROCESSING_READY",
        }
    ):
        resume_status = "STALE_RESULTS_REVERIFY_REQUIRED"
        next_action = "workflow_verify"
        next_tool_calls = ["workflow_verify"]

    record_version = int(workflow.get("record_version") or 0)
    resume_key = hashlib.sha256(
        json.dumps(
            {
                "project_id": workflow.get("project_id"),
                "state": current_state,
                "record_version": record_version,
                "target_state": target,
                "next_topics": next_topics,
                "pending_operations": [
                    str(item.get("receipt_id") or item.get("record_path") or "")
                    for item in pending_operations
                ],
                "last_attempt": (
                    (last_attempt or {}).get("receipt_id")
                    if last_attempt else None
                ),
                "run_task_status": run_task_status or None,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()[:16]
    return {
        "schema_version": "1.0.0",
        "resume_key": resume_key,
        "project_id": str(workflow.get("project_id") or ""),
        "state": current_state,
        "record_version": record_version,
        "completed_stage": display_stage(current_state),
        "target_state": target,
        "target_stage": display_stage(target) if target else "HOLD",
        "status": resume_status,
        "next_action": next_action,
        "next_action_detail": next_action_detail,
        "next_tool_calls": next_tool_calls,
        "last_attempt": last_attempt,
        "last_valid_result": last_valid_result,
        "failure_reason": failure_reason,
        "run_state": run_state if run_failed else None,
        "scientific_status": "NOT_VERIFIED",
        "report_scope_approved": bool(
            current_state == "REPORT_READY"
            or post_base == "REPORT_READY"
        ),
        "stale_objects": stale_objects,
        "stale_assertions": stale_assertions,
        "operation_permit_required": (
            current_state == "SIMULATION_READY"
            and not pending_operations
        ),
        "next_question_topics": next_topics,
        "remaining_question_topics": (
            list(plan.get("required_user_decisions") or [])
            if plan is not None
            else []
        ),
        "next_question_group": (
            list(plan.get("next_question_group") or [])
            if plan is not None
            else []
        ),
        "question_policy": (
            dict(plan.get("question_policy") or {})
            if plan is not None
            else question_policy(root)
        ),
        "open_interactions": open_interactions,
        "pending_operation_receipts": [
            {
                "receipt_id": str(
                    item.get("receipt_id") or item.get("record_path") or ""
                ),
                "operation": str(item.get("operation") or ""),
                "status": str(item.get("status") or ""),
                "classification": (
                    str(item.get("classification"))
                    if item.get("classification")
                    else None
                ),
                "recommended_tool_calls": list(
                    item.get("recommended_tool_calls") or []
                ),
            }
            for item in pending_operations
        ],
        "stage_entry_plan": plan,
        "must_not": must_not,
    }
