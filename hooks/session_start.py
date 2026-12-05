#!/usr/bin/env python3
"""SessionStart hook: ignite the PFC human-in-the-loop workflow.

Outputs WorkBuddy hook-specific context that instructs the agent to open the
conversation with IT's first P1 question, instead of waiting passively. It also
detects an existing workflow state and asks the agent to resume it.

No decision is fabricated here: the hook only tells the agent to ASK the user.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import _host  # noqa: E402  host-agnostic path discovery
import readiness  # noqa: E402
from pfc_plugin import stage_policy  # noqa: E402
from pfc_plugin.runtime import OperationReceiptStore  # noqa: E402
from pfc_plugin.workflow_integrity import WorkflowIntegrityError  # noqa: E402

def build_context(workflow_directory: Path | None = None) -> str:
    directory = workflow_directory or _host.workflow_dir()
    try:
        data = _host.load_workflow_payload(directory)
    except WorkflowIntegrityError as exc:
        return (
            "<PFC_WORKFLOW_IGNITION>\n"
            "检测到不可信的工作流状态：%s\n"
            "禁止沿用该状态。请先重新建立或恢复由 WorkflowStore 写入的可信工作流。\n"
            "</PFC_WORKFLOW_IGNITION>" % exc
        )
    if data is not None:
        driver = _host.driver_file(directory)
        task = data.get("task", {})
        stage = task.get("current_stage", "P1")
        canonical_state = str(task.get("canonical_state") or "")
        status = task.get("stage_status", {})
        confirmed_topics = [
            str(d.get("topic") or "")
            for d in task.get("decisions", [])
            if d.get("status") == "CONFIRMED"
        ]
        missing = readiness.missing_topics(stage, confirmed_topics)
        if canonical_state in readiness.STATE_TOPICS:
            missing = [
                topic for topic in readiness.STATE_TOPICS[canonical_state]
                if not any(topic in actual for actual in confirmed_topics)
            ]
        confirmed = sum(
            1 for d in task.get("decisions", []) if d.get("status") == "CONFIRMED"
        )
        resume_json = "{}"
        canonical = data.get("canonical")
        if isinstance(canonical, dict):
            try:
                project_id = str(
                    canonical.get("project_id")
                    or task.get("research_task_id")
                    or ""
                )
                pending = (
                    OperationReceiptStore(directory, project_id).pending()
                    if project_id
                    else []
                )
                resume = stage_policy.build_resume_packet(
                    str(canonical.get("state") or ""),
                    canonical,
                    list(task.get("decisions") or []),
                    pending_operations=pending,
                )
                resume_json = json.dumps(
                    resume,
                    ensure_ascii=True,
                    sort_keys=True,
                )
            except (OSError, ValueError):
                resume_json = json.dumps({
                    "status": "BLOCKED",
                    "next_action": "workflow_status",
                    "reason": "RESUME_PACKET_UNAVAILABLE",
                })
        all_done = all(v == "COMPLETED" for v in status.values()) if status else False
        if all_done:
            return (
                "<PFC_WORKFLOW_IGNITION>\n"
                "上一轮 PFC 科研工作流（任务 %s）已完成全部 P1-P4 阶段。\n"
                "在第一条回复里向用户简要确认上次成果，然后用共享 ask_user "
                "原生提问面板确认本次是否："
                "(a) 开启一个全新的工作流（重新从 P1 提问开始），"
                "(b) 基于上次结果做后续研究，或 (c) 处理其他任务。\n"
                "严禁在用户明确选择 (a) 之前调用 `%s init`——init 会替换当前状态文件。"
                "只有得到用户明确选择 (a) 后，才用 init 新建上下文并立即提出 P1 第一组问题；"
                "驱动已会自动归档旧状态，但仍不得未经用户同意擅自新建。"
                "绝不把旧决策当作新任务的决策。\n"
                "</PFC_WORKFLOW_IGNITION>" % (task.get("research_task_id", "?"), driver)
            )
        return (
            "<PFC_WORKFLOW_IGNITION>\n"
            "检测到进行中的 PFC 科研工作流（任务 %s，当前阶段 %s，"
            "canonical_state=%s，已确认决策 %d 项）。\n"
            "这是用户在回路的工作流：先读取 %s 恢复上下文，"
            "然后在第一条回复里向用户报告当前阶段状态，并就下一决策点向用户提问，"
            "结构化选择必须调用共享 ask_user；若返回 host_handoff，必须用"
            "宿主 Agent 自己的原生结构化提问工具继续，并将真实回答通过"
            "workflow_decide 入账。绝不预置用户决策。\n"
            "阶段状态：%s\n待决事项：%s\n"
            "优先使用 workflow_status 返回的 stage_entry_plan；没有实质待决事项时"
            "直接执行下一动作，不增加“是否进入下一阶段”的空泛提问。\n"
            "跨会话恢复包：%s\n"
            "技术状态只能由 workflow_verify 或成功工具返回后的自动验证推进，"
            "并产生签名 transition receipt；不得手工推进 DATA_READY 及其后的状态。\n"
            "</PFC_WORKFLOW_IGNITION>"
            % (task.get("research_task_id", "?"), stage, canonical_state,
               sum(
                   1 for d in task.get("decisions", [])
                   if d.get("status") == "CONFIRMED"
               ),
               "workflow_status" if data.get("canonical") is not None else driver,
               json.dumps(status, ensure_ascii=True),
               "、".join(missing) if missing else "无；准备执行当前阶段已批准操作",
               resume_json)
        )

    return (
        "<PFC_WORKFLOW_IGNITION>\n"
        "PFC 科研智能体已加载。用户设计的人机回路工作流总枢纽是「IT 向用户提问」，"
        "不是等用户先发指令。\n"
        "在第一条回复里：\n"
        "1. 简要说明 P1 实验规划要锁定：研究对象、科学问题与可证伪假设、"
        "对照/验证基准、实验类型；\n"
        "2. 立即调用共享 ask_user 工具提出 P1 的第一组决策问题（材料对象、"
        "科学问题、验证基准、实验类型），推荐项在前；若返回 host_handoff，"
        "必须用宿主 Agent 自己的原生结构化提问工具展示同一批问题；\n"
        "3. 明确告知：提问本身不构成执行授权；批准参数≠批准运行。\n"
        "请先通过 `workflow_create` 建立当前工作流上下文，随后每个用户回答都必须"
        "真实入账。绝不预置或臆造用户决策。\n"
        "</PFC_WORKFLOW_IGNITION>"
    )


def main() -> int:
    # Execution marker: proves the host actually ran this SessionStart hook.
    directory = _host.workflow_dir()
    marker = _host.marker("hook_fired.txt", directory=directory)
    try:
        marker.write_text("fired\n", encoding="utf-8")
    except OSError:
        pass
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": build_context(directory),
        }
    }
    print(json.dumps(payload, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
