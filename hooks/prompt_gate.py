#!/usr/bin/env python3
"""UserPromptSubmit gate: route every PFC-related user request back to IT questioning.

Problem this solves: SessionStart ignites once, but the user's first real request
("帮我建个模型 / 跑个实验") makes the agent dive into work and never return to
the questioning phase. This hook fires on EVERY user prompt and injects a hard
instruction: for research/experiment/model requests, ask the P1 decision
questions first; execution authorization is separate and never implied.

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
from pfc_plugin.workflow_integrity import WorkflowIntegrityError  # noqa: E402

# Intent markers that mean "this is a research task, not chit-chat".
RESEARCH_MARKERS = (
    "pfc", "模拟", "仿真", "实验", "试验", "建模", "模型", "标定", "调参",
    "参数", "细观", "宏观", "单轴", "三轴", "压缩", "强度", "破坏", "颗粒",
    "rock", "simulation", "model", "calibrat", "experiment",
)


def _log(line: str, *, workflow_directory: Path | None = None) -> None:
    try:
        log = _host.marker("prompt_gate.log", directory=workflow_directory)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _is_research(prompt: str) -> bool:
    low = prompt.lower()
    return any(m in low for m in RESEARCH_MARKERS)


# Accepted input keys across hosts: Claude/CodeBuddy/Codex use `user_prompt`,
# Gemini's BeforeAgent uses `prompt`, Cursor uses `prompt` as well.
PROMPT_KEYS = ("user_prompt", "prompt")


def extract_prompt(hook_input: dict) -> str:
    for key in PROMPT_KEYS:
        value = hook_input.get(key)
        if value:
            return str(value)
    return ""


def build_gate_message(
    prompt: str,
    *,
    workflow_directory: Path | None = None,
) -> str | None:
    """Pure builder. Returns the gate instruction, or None for non-research prompts."""
    if not _is_research(prompt):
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
    return (
        "<PFC_PROMPT_GATE>\n"
        "检测到科研/建模/仿真类请求。按 PFC 工作流，禁止直接埋头干活：\n"
        "1. 先由 IT 就 P1 决策向用户提问——研究对象、科学问题与可证伪假设、"
        "验证基准、实验类型、观测通道（观测通道决定宏细观参数能否唯一识别）；\n"
        "2. 用 `workflow_decide` 或 `decision_cli.py propose/answer` 记录问题与真实用户回答；\n"
        "3. 使用 workflow_status 返回的 stage_entry_plan；只询问其中真正未决的"
        "科研事项，不要额外问“是否进入下一阶段”；\n"
        "4. 用户批准参数不等于批准运行；只有单独确认的 OPERATION_PERMIT"
        "才能签发执行凭据；\n"
        "5. 技术状态不得手工推进；产物落盘后用 workflow_verify 核验，"
        "或由 formal 工具成功后自动核验。\n"
        "6. %s"
        "不得把本条请求直接当作执行授权，也不得跳过提问开始建模或运行。\n"
        "</PFC_PROMPT_GATE>" % state
    )


def main() -> int:
    try:
        hook_input = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        hook_input = {}
    prompt = extract_prompt(hook_input)
    if not _is_research(prompt):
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
