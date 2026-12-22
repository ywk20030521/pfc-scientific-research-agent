"""Shared workflow decision policy for gateway transitions and host hooks."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .layout import resource

_HOOKS = Path(__file__).resolve().parents[2] / "hooks"
if str(_HOOKS) not in sys.path:
    sys.path.insert(0, str(_HOOKS))
import readiness  # noqa: E402  shared mandatory/conditional decision policy


STATE_ORDER = {
    "PROJECT_READY": 0,
    "RESEARCH_PLANNING": 1,
    "CALIBRATION_READY": 2,
    "SIMULATION_READY": 3,
    "DATA_READY": 4,
    "ANALYSIS_READY": 5,
    "EVIDENCE_REVIEW": 6,
    "REPORT_READY": 7,
}

NEXT_STATE = {
    "PROJECT_READY": "RESEARCH_PLANNING",
    "RESEARCH_PLANNING": "CALIBRATION_READY",
    "CALIBRATION_READY": "SIMULATION_READY",
    "SIMULATION_READY": "DATA_READY",
    "DATA_READY": "ANALYSIS_READY",
    "ANALYSIS_READY": "EVIDENCE_REVIEW",
    "EVIDENCE_REVIEW": "REPORT_READY",
}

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
    "DATA_READY": ["sv_analyze"],
    "ANALYSIS_READY": ["re_register"],
    "EVIDENCE_REVIEW": ["workflow_verify"],
    "REPORT_READY": ["workflow_status"],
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


def _path(root: str | Path | None = None) -> Path:
    base = Path(root) if root else Path(__file__).resolve().parents[2]
    return base / "hooks" / "decision_gates.json"


def load(root: str | Path | None = None) -> dict[str, Any]:
    value = json.loads(_path(root).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("DECISION_GATES_INVALID")
    return value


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
    missing_topics = list(dict.fromkeys(missing_topics))
    next_question_group = list(evaluation.get("next_question_group") or [])
    if missing_objects:
        # An approval cannot be asked before the object it approves exists.
        # Keep the topic in the readiness report, but do not put it in the
        # actionable question group until workflow_bind has created it.
        dependent = {
            topic
            for topic in missing_topics
            if TOPIC_REQUIRES_OBJECT.get(topic) in missing_objects
        }
        next_question_group = [
            topic for topic in next_question_group if topic not in dependent
        ]
    if not next_question_group and missing_topics and not missing_objects:
        next_question_group = missing_topics[
            : int(evaluation["policy"].get("max_related_questions_per_panel") or 3)
        ]

    if missing_objects:
        status = "BLOCKED"
    elif missing_topics:
        status = "NEEDS_USER"
    else:
        status = "READY"

    if missing_objects:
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
        "missing_topics": missing_topics,
        "missing_receipts": [],
        "authorization_required": False,
        "post_entry_authorization_required": target_state
        == "SIMULATION_READY",
        "next_tool_calls": next_calls,
        "idempotency_key": idempotency_key,
    }


def build_resume_packet(
    current_state: str,
    workflow: dict[str, Any],
    decisions: list[dict[str, Any]],
    *,
    target_state: str | None = None,
    pending_operations: list[dict[str, Any]] | None = None,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Build the deterministic cross-session recovery view.

    This is a read-only projection of signed workflow and ledger state. It
    never creates a user decision and never grants an operation permit.
    """
    target = target_state or next_state(current_state)
    pending_operations = list(pending_operations or [])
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

    if pending_operations:
        plan = None
        resume_status = "PENDING_OPERATION"
        next_action = "reconcile_operation"
        next_topics = []
        must_not.append("resubmit_an_unreconciled_operation")
        must_not.append("submit_a_duplicate_operation")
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
    elif current_state == "RECOVERY_REQUIRED":
        plan = None
        target = "SIMULATION_READY"
        resume_status = "RECOVERY_DECISION_REQUIRED"
        next_action = "workflow_decide"
        next_topics = ["恢复条件与旧 Run 处置"]
        must_not.append("resume_without_recovery_permit")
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
        if current_state in {"REPORT_READY", "CANCELLED"}:
            resume_status = "COMPLETE"
            next_action = "start_new_or_follow_up_workflow"
        else:
            resume_status = "HOLD"
            next_action = "workflow_status"

    if plan is not None:
        next_tool_calls = [
            str(item) for item in plan.get("next_tool_calls") or [] if item
        ]
    else:
        next_tool_calls = next_tool_calls_for(next_action)
    if current_state == "RECOVERY_REQUIRED" and not pending_operations:
        next_tool_calls = ["workflow_decide", "workflow_advance"]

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
        "next_tool_calls": next_tool_calls,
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
            }
            for item in pending_operations
        ],
        "stage_entry_plan": plan,
        "must_not": must_not,
    }
