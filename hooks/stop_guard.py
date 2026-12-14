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
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import _host  # noqa: E402  host-agnostic path discovery
import scope_gate  # noqa: E402  shared PFC task-scope gate
import bridge_probe  # noqa: E402  pure-stdlib bridge connection probe
import readiness  # noqa: E402  modelling-readiness checklist ("ask slow, model fast")
from pfc_plugin import stage_policy  # noqa: E402
from pfc_plugin.runtime import OperationReceiptStore  # noqa: E402
from pfc_plugin.workflow_integrity import (  # noqa: E402
    WorkflowIntegrityError,
    verify_record,
)

# P3 decision topics introduced by the two-path HL launch gate.
LAUNCH_PATH_TOPIC = "P3.HL启动路径"
GUI_CONFIRM_TOPIC = "P3.GUI连接确认"
GUI_BRIDGE_LINES = (
    "import itasca_mcp_bridge\n"
    "itasca_mcp_bridge.start()"
)

# Question topics required at each stage before the workflow can advance.
# P1/P2 now use the modelling-readiness checklist ("ask slow, model fast"):
# a wider set of topics promoted from real rebuilds. P3/P4 keep the authority
# topics. See hooks/readiness.py for the shared checklist and rationale.
STAGE_GATE_TOPICS = {
    "P3": ["执行授权", "停止授权", "恢复授权"],
    "P4": ["绘图授权"],
}

# Canonical workflow states carry more meaning than the display stage. Keep
# SV analysis, RE review and conclusion scope as separate decision gates.
STATE_GATE_TOPICS = readiness.STATE_TOPICS


def _missing_stage_topics(
    stage: str,
    confirmed_topics: set[str],
    canonical_state: str | None = None,
) -> list[str]:
    """Compute missing mandatory + applicable conditional topics.

    P1/P2 delegate to the shared readiness policy (multi-token match, mandatory
    vs conditional); P3/P4 use the simple substring match on
    STAGE_GATE_TOPICS. This keeps one source of truth for the 'ask slow'
    checklist while preserving existing behavior.
    """
    if canonical_state in STATE_GATE_TOPICS:
        required = STATE_GATE_TOPICS[canonical_state]
        return [t for t in required if not any(t in ct for ct in confirmed_topics)]
    if stage in readiness.STAGE_READINESS:
        return readiness.evaluate(
            stage,
            list(confirmed_topics),
        )["required"]
    required = STAGE_GATE_TOPICS.get(stage, [])
    return [t for t in required if not any(t in ct for ct in confirmed_topics)]


def _decision_records(task: dict) -> list[dict]:
    """Confirmed decisions with their real answer text, for applicability."""
    records: list[dict] = []
    for decision in task.get("decisions", []):
        if str(decision.get("status") or "") != "CONFIRMED":
            continue
        response = decision.get("user_response")
        if isinstance(response, dict):
            content = str(response.get("content") or "")
        else:
            content = str(response or "")
        records.append({
            "topic": str(decision.get("topic") or ""),
            "content": content,
        })
    return records


def _stage_evaluation(
    task: dict,
    stage: str,
    canonical_state: str | None = None,
) -> dict:
    """Return the full mandatory/conditional evaluation for the current gate."""
    if canonical_state in STATE_GATE_TOPICS:
        required = STATE_GATE_TOPICS[canonical_state]
        missing = [
            topic for topic in required
            if not any(
                topic in str(decision.get("topic") or "")
                for decision in task.get("decisions", [])
                if decision.get("status") == "CONFIRMED"
            )
        ]
        return {
            "required": missing,
            "mandatory_missing": missing,
            "conditional_missing": [],
            "next_question_group": missing[:readiness.MAX_RELATED_QUESTIONS],
            "invalid_not_applicable": [],
            "policy": dict(readiness.POLICY),
        }
    if stage in readiness.STAGE_READINESS:
        return readiness.evaluate(
            stage,
            decisions=_decision_records(task),
        )
    required = STAGE_GATE_TOPICS.get(stage, [])
    confirmed = {
        str(decision.get("topic") or "")
        for decision in task.get("decisions", [])
        if decision.get("status") == "CONFIRMED"
    }
    missing = [
        topic for topic in required
        if not any(topic in actual for actual in confirmed)
    ]
    return {
        "required": missing,
        "mandatory_missing": missing,
        "conditional_missing": [],
        "next_question_group": missing[:readiness.MAX_RELATED_QUESTIONS],
        "invalid_not_applicable": [],
        "policy": dict(readiness.POLICY),
    }


def _log(msg: str, *, workflow_directory: Path | None = None) -> None:
    try:
        log = _host.marker("stop_guard.log", directory=workflow_directory)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(msg + "\n")
    except OSError:
        pass


def read_hook_input() -> dict:
    try:
        return json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return {}


def _read_eof_marker(workflow_directory: Path | None = None) -> dict:
    try:
        marker = _host.marker(
            "bridge_eof_marker.json",
            directory=workflow_directory,
        )
        return json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _bridge_gate(workflow_directory: Path | None = None) -> str | None:
    """End-of-session bridge connection gate.

    Fires when a modelling session left a LIVE or RESIDUAL bridge connection,
    unless a session-scoped marker (bound to the current connection fingerprint)
    shows the user already answered this exact question. The marker is NOT a
    scientific decision record: it is a transient 'already asked' receipt.
    """
    eof_marker = _host.marker(
        "bridge_eof_marker.json",
        directory=workflow_directory,
    )
    pending = bridge_probe.pending_connections()
    if not pending:
        # Nothing to ask; drop a stale marker so a future connection re-asks.
        if eof_marker.is_file():
            try:
                eof_marker.unlink()
            except OSError:
                pass
        return None
    fp = bridge_probe.connection_fingerprint(pending)
    marker = _read_eof_marker(workflow_directory)
    if marker.get("fingerprint") == fp and marker.get("answered"):
        return None
    ids = "、".join(c["instance_id"] for c in pending)
    close_event = readiness.MANDATORY_EVENTS.get("SESSION_CLOSE_BRIDGE") or {}
    close_question = str(
        close_event.get("question")
        or "是否结束本次 bridge 连接并清理残留？"
    )
    close_why = str(close_event.get("why") or "")
    close_why = ("原因：" + close_why) if close_why else "该问题不能跳过。"
    return (
        "[PFC bridge 收尾闸门] 本次建模流程留下 bridge 连接（%s）尚未处置。\n"
        "这是强制收尾项，不能默认保留，也不能不询问就直接结束本轮。\n"
        "必须用提问工具向用户提出最后一个问题：%s\n"
        "%s\n"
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
        % (ids, close_question, close_why, eof_marker, fp, fp)
    )


def _matching_projects(
    task: dict,
    workflow_directory: Path,
) -> list[Path]:
    roots = list(_host.project_roots())
    roots.append(workflow_directory.parent)
    candidates: list[Path] = []
    seen: set[str] = set()
    for base in roots:
        try:
            is_directory = base.is_dir()
        except OSError:
            continue
        if not is_directory:
            continue
        search = [base]
        try:
            children = list(base.iterdir())
        except OSError:
            children = []
        for child in children:
            try:
                if child.is_dir():
                    search.append(child)
            except OSError:
                continue
        for candidate in search:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            key = str(resolved)
            if key in seen:
                continue
            try:
                has_project = (resolved / "project.json").is_file()
            except OSError:
                continue
            if not has_project:
                continue
            seen.add(key)
            try:
                project = json.loads(
                    (resolved / "project.json").read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                continue
            project_id = str(project.get("project_id") or "")
            workflow_project = str(task.get("research_task_id") or "")
            if project_id and workflow_project and project_id != workflow_project:
                continue
            candidates.append(resolved)
    return candidates


def _consistency_gate(
    data: dict,
    workflow_directory: Path,
) -> str | None:
    task = data.get("task") or {}
    canonical = data.get("canonical") or {}
    state = str(task.get("canonical_state") or canonical.get("state") or "")
    if not state:
        return None
    expected_stage = stage_policy.display_stage(state)
    current_stage = str(task.get("current_stage") or expected_stage)
    if current_stage != expected_stage:
        return (
            "[PFC 工作流一致性闸门] 展示阶段与签名 canonical state 不一致："
            "current_stage=%s，canonical_state=%s 应为 %s。\n"
            "禁止继续科研操作；先修复状态视图，不能把旧阶段清单当作当前闸门。"
            % (current_stage, state, expected_stage)
        )

    index = stage_policy.state_index(state)
    if index is None:
        return None
    pending: list[str] = []
    operation_project_id = str(task.get("research_task_id") or "")
    operation_receipts = (
        OperationReceiptStore(
            workflow_directory,
            operation_project_id,
        ).pending()
        if operation_project_id
        else []
    )
    if operation_receipts:
        pending.append(
            "存在未完成或未核验的正式操作回执：%s。"
            % "、".join(
                sorted(
                    str(item.get("receipt_id") or item.get("record_path") or "")
                    for item in operation_receipts
                )
            )
        )
    report_scopes = sorted(
        (workflow_directory / "state" / "report_scopes").glob("*.json")
    )
    if (
        report_scopes
        and index < stage_policy.STATE_ORDER["EVIDENCE_REVIEW"]
    ):
        for path in report_scopes:
            try:
                scope = json.loads(path.read_text(encoding="utf-8"))
                verify_record(scope)
            except (OSError, json.JSONDecodeError, ValueError):
                pending.append("存在不可信的结论范围产物：%s。" % path)
            else:
                pending.append("EVIDENCE_REVIEW 之前已生成结论范围：%s。" % path.name)
    for project in _matching_projects(task, workflow_directory):
        if index < stage_policy.STATE_ORDER["DATA_READY"]:
            completed_runs = []
            for run_path in (project / "runs").glob("*/metadata/run.json"):
                try:
                    run = json.loads(run_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if (
                    run.get("task_status") == "COMPLETED"
                    or (run.get("finalization") or {}).get("status") == "VALIDATED"
                ):
                    completed_runs.append(str(run.get("run_id") or run_path.parents[1].name))
            if completed_runs:
                pending.append(
                    "已完成但尚未核验入账的 Run：%s；应调用 workflow_verify "
                    "kind=run_data。" % "、".join(sorted(completed_runs))
                )
            deliveries = [
                path.parent.name
                for path in (project / "deliveries").glob(
                    "*/delivery_manifest.json"
                )
            ]
            if deliveries:
                pending.append(
                    "DATA_READY 之前已存在标准交付：%s。"
                    % "、".join(sorted(deliveries))
                )
        if index < stage_policy.STATE_ORDER["ANALYSIS_READY"]:
            analyses = [
                path.parents[1].name
                for path in (project / "analysis_sv").glob(
                    "*/07_metadata/pipeline_manifest.json"
                )
            ]
            analyses.extend(
                path.parents[1].name
                for path in (project / "analysis").glob(
                    "*/07_metadata/pipeline_manifest.json"
                )
            )
            if analyses:
                pending.append(
                    "ANALYSIS_READY 之前已存在 SV 分析产物：%s；应调用 "
                    "workflow_verify kind=analysis。" % "、".join(sorted(set(analyses)))
                )
    if not pending:
        return None
    return (
        "[PFC 工作流一致性闸门] canonical_state=%s，但发现下游产物或未消费的"
        "技术验证回执：\n- %s\n"
        "不得手工推进阶段或直接报告结果。先由可信验证服务重读产物并原子迁移状态；"
        "验证失败则保留当前状态并明确报告缺口。"
        % (state, "\n- ".join(pending))
    )


def _decision_content(task: dict, topic: str) -> str | None:
    """Return the content of a CONFIRMED decision, or None."""
    for decision in task.get("decisions", []):
        if str(decision.get("topic", "")) != topic:
            continue
        if str(decision.get("status", "")) != "CONFIRMED":
            continue
        response = decision.get("user_response")
        if isinstance(response, dict):
            return str(response.get("content") or "")
        return str(response or "")
    return None


def _engine_dimension(content: str) -> str | None:
    """Extract an unambiguous PFC2D/PFC3D choice from a confirmed answer.

    This is the P3 hard content check. P1 asks the engine-dimension question,
    but P1 readiness only verifies that the topic was confirmed; an answer such
    as "单轴压缩" is therefore rejected here, not at P1.
    """
    low = str(content).lower()
    has_2d = "pfc2d" in low or "2d" in low
    has_3d = "pfc3d" in low or "3d" in low
    if has_2d and not has_3d:
        return "pfc2d"
    if has_3d and not has_2d:
        return "pfc3d"
    return None


def _launch_path_gate(
    task: dict,
    stage: str,
    workflow_directory: Path | None = None,
) -> str | None:
    """Force the HL launch-path decision before any P3 execution.

    Three-stage conditional gate:
      1. P3.HL启动路径 must be CONFIRMED and contain one unambiguous path and
         one unambiguous engine dimension (2D/3D).
      2. console path: allow immediately.
      3. gui path: require a session marker with choice='connected' AND a real
         TCP listener on the bridge port. A hand-typed answer alone is not
         enough; this was proven unsafe in live testing.
    The marker is an 'already asked' receipt only, never a scientific decision.
    """
    if stage != "P3":
        return None
    ask_card1 = (
        "[PFC 工作流闸门 P3] 缺少或无法解析 HL 启动路径决策。\n"
        "以下两项是强制问题，不可跳过、不可由 Agent 代选：\n"
        "- 引擎维度：PFC2D 或 PFC3D（必须唯一，不得两者都写）；\n"
        "- 启动路径：Console 无头启动，或 GUI 手动启动。\n"
        "必须先提出卡1「选择HL启动路径」：\n"
        "- Console 无头启动：插件自动拉起 console 并启动 bridge，选后立即启动；\n"
        "- GUI 手动启动：你在 2D/3D GUI 输入两行语句并确认连接后再启动。\n"
        "用户真实回答后将 topic=%s、status=CONFIRMED 和 user_response "
        "写入当前项目的 IT 决策账本；不得预置或代替用户作答。"
        % LAUNCH_PATH_TOPIC
    )
    launch = _decision_content(task, LAUNCH_PATH_TOPIC)
    if launch is None:
        return ask_card1
    low = launch.lower()
    has_gui = "gui" in low
    has_console = "console" in low
    if has_gui == has_console:
        return ask_card1  # both present or neither -> never guess
    dimension = _engine_dimension(launch)
    if dimension is None:
        return ask_card1

    if has_console:
        return None

    # GUI path: two-line bootstrap + explicit connection confirmation + real
    # bridge listener. Marker alone must never open the gate.
    launch_marker = _host.marker(
        "gui_connection_marker.json",
        directory=workflow_directory,
    )
    marker = {}
    if launch_marker.is_file():
        try:
            marker = json.loads(launch_marker.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            marker = {}
    marker_dim = marker.get("engine_dimension")
    if marker_dim and str(marker_dim).lower() != dimension:
        return (
            "[PFC 工作流闸门 P3] 连接回执维度 %r 与路径决策 %r 不一致，"
            "不得启动；请用提问工具重新提出卡2确认。" % (marker_dim, dimension)
        )
    try:
        port = int(marker.get("port") or 9001)
    except (TypeError, ValueError):
        port = 9001

    ask_card2 = (
        "[PFC 工作流闸门 P3] 已选 GUI 路径，但 bridge 连接未获有效确认。\n"
        "先告诉用户：打开 %s GUI 窗口，在 IPython 控制台依次输入以下两行：\n"
        "    %s\n"
        "看到 Bridge 监听 %d 后，用提问工具提出卡2「确认GUI桥接连接」：\n"
        "- 已连接，开始启动；\n"
        "- 尚未连接，暂缓。\n"
        "用户选择「尚未连接，暂缓」时写 marker %s："
        "{\"answered\":true,\"choice\":\"not_ready\"}，闸门本轮不再追问，也不启动；"
        "选择「已连接，开始启动」且 %d 端口实测监听时才写 "
        "{\"answered\":true,\"choice\":\"connected\",\"engine_dimension\":\"%s\","
        "\"port\":%d}。marker 仅为会话级已询问回执，不进科研账本。"
        % (dimension.upper(), GUI_BRIDGE_LINES.replace("\n", "；"),
           port, launch_marker, port, dimension, port)
    )
    choice = marker.get("choice")
    if marker.get("answered") is not True or choice not in {"connected", "not_ready", "deferred"}:
        return ask_card2
    if choice != "connected":
        # Explicit defer is terminal for this session: stop asking, and never
        # grant execution. A later start requires a fresh connected answer.
        return None
    if not bridge_probe.tcp_listening(port=port):
        return (
            "[PFC 工作流闸门 P3] 用户已确认连接，但 %d 端口实测未监听，不得启动。\n"
            "请让用户重新在 %s GUI 执行两行语句：%s；实测监听后重新提出卡2确认。"
            % (port, dimension.upper(), GUI_BRIDGE_LINES.replace("\n", "；"))
        )
    return None


def compute_block(workflow_directory: Path | None = None) -> str | None:
    """Pure gate evaluation. Returns the blocking question, or None to allow.

    Host-specific wrappers import this function and only translate the output
    token (e.g. Gemini's 'deny'), so the gating logic has a single source of
    truth across every hardcoded host variant.
    """
    directory = workflow_directory or _host.workflow_dir()
    try:
        payload = _host.load_workflow_payload(directory)
    except WorkflowIntegrityError as exc:
        return (
            "[PFC 工作流闸门] 工作流状态完整性校验失败，禁止结束本轮。\n"
            "原因：%s\n"
            "只能使用由 WorkflowStore 写入并签名的状态记录；请重新建立或恢复工作流。"
            % exc
        )
    if payload is None:
        # No workflow state: still enforce the bridge end-of-session gate.
        return _bridge_gate(directory)
    data = payload
    consistency = _consistency_gate(data, directory)
    if consistency is not None:
        return consistency
    task = data.get("task", {})
    if task.get("gate_eligible") is False:
        # BLOCKED/FAILED/INTERRUPTED/SAFETY_STOPPED/CANCELLED are exception
        # states, not evidence that the research has reached P4. The next turn
        # should report the exception and wait for a recovery decision; asking
        # for a P4 plotting decision here is both misleading and unbounded.
        return _bridge_gate(directory)
    stage = str(task.get("current_stage", "P1"))
    status_map = task.get("stage_status", {})
    if status_map.get(stage) == "COMPLETED":
        return _bridge_gate(directory)

    launch_question = _launch_path_gate(task, stage, directory)
    if launch_question is not None:
        return launch_question

    evaluation = _stage_evaluation(
        task,
        stage,
        str(task.get("canonical_state") or "") or None,
    )
    missing = list(evaluation.get("required") or [])
    if not missing:
        # Scientific decisions satisfied; fall through to the end-of-session
        # bridge-connection gate (the last question of a modelling flow).
        return _bridge_gate(directory)

    mandatory = list(evaluation.get("mandatory_missing") or [])
    conditional = list(evaluation.get("conditional_missing") or [])
    invalid_na = list(evaluation.get("invalid_not_applicable") or [])
    next_group = list(evaluation.get("next_question_group") or missing)
    next_group = next_group[:readiness.MAX_RELATED_QUESTIONS]
    slow_note = (
        "\n【慢提问·快建模】现在多问一轮、把矛盾在讨论阶段解决，"
        "胜过建模后推倒重来。每项都要拿到用户真实回答；条件项确实不适用时，"
        "可由用户明确回答「不适用 + 理由」，但强制项不得以不适用关闭。"
        if stage in readiness.STAGE_READINESS else ""
    )
    parts = ["[PFC 工作流闸门 %s] 本阶段仍有未决用户决策。" % stage]
    parts.append(
        "未决项统计：强制项 %d 个，条件项 %d 个。"
        % (len(mandatory), len(conditional))
    )
    if invalid_na:
        parts.append(
            "以下强制项被标为不适用，但强制项不能以「不适用」关闭：%s。"
            % "、".join(invalid_na)
        )
    parts.append(
        "下一组只提出 %s（最多 %d 个彼此相关的问题，按依赖排序）。"
        % ("、".join(next_group), readiness.MAX_RELATED_QUESTIONS)
    )
    parts.append(
        "在结束本轮之前，必须用提问工具提出这一组并等待真实回答；"
        "本组入账后再从 stage_entry_plan.next_question_group 取下一组。"
        "不得把全部未决项一次性罗列给用户，不得预置、推断或代替用户作答。"
        "问题确认后写入当前项目的 IT 决策账本。" + slow_note
    )
    parts.append("注意：这是工作流枢纽，不是可选项。")
    return "\n".join(parts)


def block_for_hook(
    hook_input: dict,
    workflow_directory: Path | None = None,
) -> str | None:
    """Enforce the gate only inside a session that activated PFC scope."""
    directory = workflow_directory or _host.workflow_dir()
    if not scope_gate.is_scope_active(hook_input):
        return None
    return compute_block(directory)


def main() -> int:
    hook_input = read_hook_input()
    workflow_directory = _host.workflow_dir()
    question = block_for_hook(hook_input, workflow_directory)
    if question is None:
        print(json.dumps({"decision": "allow"}))
        return 0
    _log(
        "BLOCK stage missing=%s" % question[:60],
        workflow_directory=workflow_directory,
    )
    print(json.dumps({
        "decision": "block",
        "reason": question,
        "systemMessage": question,
        "followup_message": question,  # Cursor-native alias, harmless elsewhere
    }, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
