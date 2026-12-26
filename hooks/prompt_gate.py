#!/usr/bin/env python3
"""UserPromptSubmit gate: route every PFC-related user request back to IT questioning.

Problem this solves: the user's first real PFC request makes the agent dive
into work and never return to the questioning phase. This hook fires on EVERY
user prompt, activates PFC scope only for prompts that name a PFC domain anchor,
and injects the hard instruction for those requests: ask the P1 decision
questions first; execution authorization is separate and never implied.
Unrelated prompts are left untouched and clear any previous scope activation.

Uses `systemMessage` (non-blocking) so the user's message is preserved. The Stop
hook (stop_guard.py) is the enforcement backstop.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import _host  # noqa: E402  host-agnostic path discovery
import scope_gate  # noqa: E402  shared PFC task-scope gate
from pfc_plugin import stage_policy  # noqa: E402
from pfc_plugin.runtime import OperationReceiptStore  # noqa: E402
from pfc_plugin.workflow_integrity import WorkflowIntegrityError  # noqa: E402


def _log(line: str, *, workflow_directory: Path | None = None) -> None:
    try:
        log = _host.marker("prompt_gate.log", directory=workflow_directory)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


# Accepted input keys across hosts: Claude/CodeBuddy/Codex use `user_prompt`,
# Gemini's BeforeAgent uses `prompt`, Cursor uses `prompt` as well.
PROMPT_KEYS = ("user_prompt", "prompt")


def extract_prompt(hook_input: dict) -> str:
    for key in PROMPT_KEYS:
        value = hook_input.get(key)
        if value:
            return str(value)
    return ""


def classify_prompt(hook_input: dict) -> str | None:
    """Update session scope and return the prompt only when PFC-scoped."""
    prompt = extract_prompt(hook_input)
    if not scope_gate.update_scope_for_prompt(prompt, hook_input):
        return None
    return prompt


def build_gate_message(
    prompt: str,
    *,
    workflow_directory: Path | None = None,
) -> str | None:
    """Pure builder. Returns the gate instruction, or None for non-PFC prompts."""
    if not scope_gate.is_pfc_scope(prompt):
        return None
    state = ""
    directory = workflow_directory or _host.workflow_dir()
    try:
        payload = _host.load_workflow_payload(directory)
    except WorkflowIntegrityError:
        return (
            "<PFC_PROMPT_GATE>\n"
            "工作流状态完整性校验失败。不得继续执行科研操作；"
            "请先重新建立或恢复可信工作流状态。\n"
            "</PFC_PROMPT_GATE>"
        )
    if payload is not None:
        t = payload.get("task", {})
        state = "当前工作流 %s 阶段 %s，canonical_state=%s。" % (
            t.get("research_task_id", "?"),
            t.get("current_stage", "?"),
            t.get("canonical_state", "?"),
        )
        current_stage = str(t.get("current_stage") or "P1")
        canonical = payload.get("canonical")
        resume_status = ""
        if isinstance(canonical, dict):
            try:
                project_id = str(
                    canonical.get("project_id")
                    or t.get("research_task_id")
                    or ""
                )
                receipt_store = (
                    OperationReceiptStore(directory, project_id)
                    if project_id
                    else None
                )
                pending = receipt_store.pending() if receipt_store else []
                recent = receipt_store.history() if receipt_store else []
                resume = stage_policy.build_resume_packet(
                    str(canonical.get("state") or ""),
                    canonical,
                    list(t.get("decisions") or []),
                    pending_operations=pending,
                    recent_operations=recent,
                )
                resume_status = json.dumps(
                    {
                        key: resume.get(key)
                        for key in (
                            "status",
                            "next_action",
                            "next_action_detail",
                            "next_question_topics",
                            "pending_operation_receipts",
                            "last_attempt",
                            "last_valid_result",
                            "failure_reason",
                            "scientific_status",
                        )
                    },
                    ensure_ascii=True,
                    sort_keys=True,
                )
            except ValueError:
                resume_status = (
                    '{"status":"BLOCKED","next_action":"workflow_status"}'
                )
    else:
        current_stage = "P1"
        resume_status = ""

    if current_stage == "P1":
        stage_instruction = (
            "1. P1 强制项：材料对象、科学问题、实验类型、仿真维度、验证基准；"
            "2D/3D 必须作为 P1 强制问题提出，但 P1 只核对问题已被真实回答，"
            "PFC2D/PFC3D 唯一性的内容硬校验在 P3 启动路径闸门；"
            "条件项：观测通道、对照与反证、几何量级，"
            "只在已确认研究内容使其适用时提问；\n"
            "2. 按 stage_entry_plan.next_question_group 取下一组（最多 3 个相关项），"
            "本组入账后再取下一组，不要一次罗列全部主题；\n"
        )
    elif current_stage == "P2":
        stage_instruction = (
            "1. P2 强制项：强度目标、几何尺寸、粘结模型、参数方案批准、成模工艺；"
            "条件项：标定参数、接触与粘结时序、颗粒尺度匹配、稳定性判据，"
            "只在已确认研究内容使其适用时提问；不得重新询问已确认的 P1 主题；\n"
            "2. 按 stage_entry_plan.next_question_group 分批提问（最多 3 个相关项）；\n"
        )
    elif current_stage == "P3":
        stage_instruction = (
            "1. P3 强制项：P3.HL启动路径（引擎维度 PFC2D/PFC3D 唯一，"
            "Console 或 GUI 启动路径）、执行授权、停止授权、恢复授权；"
            "不得回头重问 P1/P2；\n"
            "2. 如已有 task_id 或未完成操作回执，先查询任务/回执状态，"
            "不得自动重新提交；\n"
        )
    elif current_stage == "P4":
        stage_instruction = (
            "1. P4 强制项：绘图授权，以及当前 canonical_state 要求的分析问题、"
            "证据审查或结论范围；不得重复要求 P1-P3 已确认决策；\n"
        )
    else:
        stage_instruction = (
            "1. 当前处于中断/恢复/安全停止状态：先查询已执行任务和未完成回执，"
            "再请用户确认恢复条件；恢复运行必须另行取得 RECOVERY_PERMIT；\n"
        )
    return (
        "<PFC_PROMPT_GATE>\n"
        "检测到科研/建模/仿真类请求。按 PFC 工作流，禁止直接埋头干活：\n"
        "%s"
        "- 用 `workflow_decide` 或 `decision_cli.py propose/answer` 记录问题与真实用户回答；\n"
        "- 需要用户做结构化选择时调用共享 `ask_user`。若返回 "
        "`outcome=host_handoff`，立即用宿主 Agent 自己的原生结构化提问工具"
        "展示返回的问题；宿主没有该工具时才使用聊天回退并明确标注；"
        "不要把同一决策只写成普通聊天问题；\n"
        "- 使用 workflow_status 返回的 stage_entry_plan；只询问其中真正未决的"
        "科研事项，不要额外问“是否进入下一阶段”；\n"
        "- 每屏最多 3 个彼此相关的问题；强制项先问且不可延后，"
        "条件项只在已确认内容使其适用时问；\n"
        "- 用户批准参数不等于批准运行；只有单独确认的 OPERATION_PERMIT"
        "才能签发执行凭据；\n"
        "- 技术状态不得手工推进；产物落盘后用 workflow_verify 核验，"
        "或由 formal 工具成功后自动核验。\n"
        "- %s"
        "中断恢复摘要：%s"
        "不得把本条请求直接当作执行授权，也不得跳过提问开始建模或运行。\n"
        "</PFC_PROMPT_GATE>" % (stage_instruction, state, resume_status)
    )


def main() -> int:
    try:
        hook_input = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        hook_input = {}
    prompt = classify_prompt(hook_input)
    if prompt is None:
        print(json.dumps({"decision": "allow"}))
        return 0
    workflow_directory = _host.workflow_dir()
    msg = build_gate_message(prompt, workflow_directory=workflow_directory)
    _log("GATED prompt=%r" % prompt[:80], workflow_directory=workflow_directory)
    print(json.dumps({
        "systemMessage": msg,
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": msg,
        },
    }, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
