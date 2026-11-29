#!/usr/bin/env python3
"""Stop-hook gate for the PFC human-in-the-loop workflow.

General methodology: do not rely on the model voluntarily asking. Put a
protocol-level gate at the Stop event: if the workflow requires a user decision
and the assistant is about to end its turn without asking, block the stop and
feed the exact next question back as the reason. This works in ANY agent host
that implements the standard hook block/reason protocol (Codex, CodeBuddy,
WorkBuddy), so it does not depend on host-specific startup fields.

The gate is conservative: it only blocks when a persisted workflow explicitly
says it is waiting for a user decision, and it never fabricates an answer.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _host  # noqa: E402  host-agnostic path discovery
import bridge_probe  # noqa: E402  pure-stdlib bridge connection probe
import readiness  # noqa: E402  modelling-readiness checklist ("ask slow, model fast")

STATE = _host.state_file()
LOG = _host.marker("stop_guard.log")
EOF_MARKER = _host.marker("bridge_eof_marker.json")

# Question topics required at each stage before the workflow can advance.
# P1/P2 now use the modelling-readiness checklist ("ask slow, model fast"):
# a wider set of topics promoted from real rebuilds. P3/P4 keep the authority
# topics. See hooks/readiness.py for the shared checklist and rationale.
STAGE_GATE_TOPICS = {
    "P3": ["执行授权", "停止授权", "恢复授权"],
    "P4": ["绘图授权"],
}


def _missing_stage_topics(stage: str, confirmed_topics: set[str]) -> list[str]:
    """Compute missing required topics for a stage.

    P1/P2 delegate to the readiness checklist (multi-token match); P3/P4 use
    the simple substring match on STAGE_GATE_TOPICS. This keeps one source of
    truth for the 'ask slow' checklist while preserving existing behavior.
    """
    if stage in readiness.STAGE_READINESS:
        return readiness.missing_topics(stage, list(confirmed_topics))
    required = STAGE_GATE_TOPICS.get(stage, [])
    return [t for t in required if not any(t in ct for ct in confirmed_topics)]


def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(msg + "\n")
    except OSError:
        pass


def read_hook_input() -> dict:
    try:
        return json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return {}


def _read_eof_marker() -> dict:
    try:
        return json.loads(EOF_MARKER.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _bridge_gate() -> str | None:
    """End-of-session bridge connection gate.

    Fires when a modelling session left a LIVE or RESIDUAL bridge connection,
    unless a session-scoped marker (bound to the current connection fingerprint)
    shows the user already answered this exact question. The marker is NOT a
    scientific decision record: it is a transient 'already asked' receipt.
    """
    pending = bridge_probe.pending_connections()
    if not pending:
        # Nothing to ask; drop a stale marker so a future connection re-asks.
        if EOF_MARKER.is_file():
            try:
                EOF_MARKER.unlink()
            except OSError:
                pass
        return None
    fp = bridge_probe.connection_fingerprint(pending)
    marker = _read_eof_marker()
    if marker.get("fingerprint") == fp and marker.get("answered"):
        return None
    ids = "、".join(c["instance_id"] for c in pending)
    return (
        "[PFC bridge 收尾闸门] 本次建模流程留下 bridge 连接（%s）尚未处置。\n"
        "必须用提问工具向用户提出最后一个问题：是否结束本次 bridge 连接？\n"
        "- 用户答「结束」：按顺序执行三步——\n"
        "  (1) 封装最终成果：`python <skill>/scripts/headless.py delivery finalize "
        "--project <proj> --cleanup`（生成 final_delivery/delivery_manifest.json，"
        "引用 HL 标准交付根与 P4 七项产物，缺口标 NOT_CAPTURED；--cleanup 同时按白名单"
        "清理临时文件，保留模型/审计/科研证据）；\n"
        "  (2) 确认实例已 STOP 后清理连接状态："
        "`python <skill>/scripts/headless.py instance cleanup --project <proj> --instance-id <id>`；\n"
        "  (3) 写 marker 文件 %s，内容 {\"fingerprint\":\"%s\","
        "\"answered\":true,\"choice\":\"end\"}。\n"
        "- 用户答「保留」：直接写同一 marker 文件，"
        "内容 {\"fingerprint\":\"%s\",\"answered\":true,\"choice\":\"keep\"}。\n"
        "marker 仅为会话级「已询问」回执，不进科研账本；连接变化会自动使其失效。"
        % (ids, EOF_MARKER, fp, fp)
    )


def compute_block() -> str | None:
    """Pure gate evaluation. Returns the blocking question, or None to allow.

    Host-specific wrappers import this function and only translate the output
    token (e.g. Gemini's 'deny'), so the gating logic has a single source of
    truth across every hardcoded host variant.
    """
    if not STATE.is_file():
        # No workflow state: still enforce the bridge end-of-session gate.
        return _bridge_gate()
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None

    task = data.get("task", {})
    stage = str(task.get("current_stage", "P1"))
    status_map = task.get("stage_status", {})
    if status_map.get(stage) == "COMPLETED":
        return _bridge_gate()

    confirmed_topics = {
        str(d.get("topic", "")) for d in task.get("decisions", [])
        if d.get("status") == "CONFIRMED"
    }
    missing = _missing_stage_topics(stage, confirmed_topics)

    if not missing:
        # Scientific decisions satisfied; fall through to the end-of-session
        # bridge-connection gate (the last question of a modelling flow).
        return _bridge_gate()

    slow_note = (
        "\n【慢提问·快建模】这些是建模就绪清单项：现在多问一轮、把矛盾在讨论阶段解决，"
        "胜过建模后推倒重来。每项都要拿到用户真实回答或明确缺口声明（如 NOT_CAPTURED）。"
        if stage in readiness.STAGE_READINESS else ""
    )
    return (
        "[PFC 工作流闸门 %s] 本阶段仍缺用户决策：%s。\n"
        "在结束本轮之前，必须用提问工具向用户提出这些问题并等待其真实回答；"
        "不得预置、推断或代替用户作答。问题确认后用 driver.py propose/answer 入账。%s\n"
        "注意：这是工作流枢纽，不是可选项。"
        % (stage, "、".join(missing), slow_note)
    )


def main() -> int:
    read_hook_input()  # drain stdin; kept for protocol parity across hosts
    question = compute_block()
    if question is None:
        print(json.dumps({"decision": "allow"}))
        return 0
    _log("BLOCK stage missing=%s" % question[:60])
    print(json.dumps({
        "decision": "block",
        "reason": question,
        "systemMessage": question,
        "followup_message": question,  # Cursor-native alias, harmless elsewhere
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
