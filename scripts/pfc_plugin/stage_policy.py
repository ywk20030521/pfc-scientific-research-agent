"""Shared workflow decision policy for gateway transitions and host hooks."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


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


def _readiness_map(root: str | Path | None = None) -> dict[str, Any]:
    return load(root).get("readiness") or {}


def missing_readiness(
    stage: str,
    confirmed_topics: list[str],
    *,
    root: str | Path | None = None,
) -> list[str]:
    missing: list[str] = []
    entries = _readiness_map(root).get(stage) or {}
    for key, spec in entries.items():
        tokens = spec.get("match_any") or []
        if not any(
            str(token) in str(topic)
            for token in tokens
            for topic in confirmed_topics
        ):
            missing.append(str(key))
    return missing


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
        (base / "workflow" / "state_machine.json").read_text(encoding="utf-8")
    )
    if not isinstance(value, dict):
        raise ValueError("STATE_MACHINE_INVALID")
    return value


def _confirmed_topics(decisions: list[dict[str, Any]]) -> list[str]:
    return [
        str(item.get("topic") or "")
        for item in decisions
        if item.get("status") == "CONFIRMED"
        and (item.get("user_response") or {}).get("confirmed") is True
        and (item.get("user_response") or {}).get("source") == "USER_INPUT"
    ]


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
    actual_topics = _confirmed_topics(decisions)
    missing_topics: list[str] = []
    readiness = str(requirements.get("readiness") or "")
    if readiness:
        missing_topics.extend(
            missing_readiness(readiness, actual_topics, root=root)
        )
    for topic in requirements.get("confirmed_topics") or []:
        if not any(str(topic) in actual for actual in actual_topics):
            missing_topics.append(str(topic))
    missing_topics = list(dict.fromkeys(missing_topics))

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
        "missing_objects": missing_objects,
        "missing_topics": missing_topics,
        "missing_receipts": [],
        "authorization_required": False,
        "post_entry_authorization_required": target_state
        == "SIMULATION_READY",
        "next_tool_calls": next_calls,
        "idempotency_key": idempotency_key,
    }
