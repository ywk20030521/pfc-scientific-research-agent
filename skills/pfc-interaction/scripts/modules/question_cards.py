"""提问卡片工厂（PFCI-CARD-6.0，强制）。

三类基础卡片 DISCUSSION / PARAMETER / EXECUTION 全部经 validate_card() 校验
（规范 04 §12）。6.0 新增四类专用场景卡片，均复用基础卡片类型与 UI 体系。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from scripts.core import (
    AUTHOR_INPUT_NEEDED, CardStatus, CardType, Option, Question,
    QuestionPriority, validate_card,
)


def _check(q: Question) -> Question:
    errors = validate_card(q)
    if errors:
        raise ValueError("卡片自检未通过 %s: %s" % (q.id, "; ".join(errors)))
    return q


def discussion_card(
    qid: str, title: str, description: str,
    options: List[Option], recommendation: str = "",
    stage_id: str = "研究", known_context: Optional[List[str]] = None,
    priority: QuestionPriority = QuestionPriority.P1,
    reason: str = "", progress_idx: int = 0, progress_total: int = 0,
) -> Question:
    """A 科研讨论卡：开放目标/假设/机理，保留补充说明与暂不确定。"""
    q = Question(
        id=qid, prompt=title, title=title, description=description,
        card_type=CardType.DISCUSSION, priority=priority, stage_id=stage_id,
        options=options, recommendation=recommendation,
        known_context=known_context or [], reason=reason,
        allow_free_text=True, free_text_hint="其他变量",
        allow_defer=True, submit_label="形成暂定方案",
        progress_idx=progress_idx, progress_total=progress_total,
    )
    q.recommendation = recommendation  # panel_prompt() adds the "建议：" label
    return _check(q)


def parameter_card(
    qid: str, title: str, description: str,
    options: List[Option], unit: str = "",
    stage_id: str = "设计", known_context: Optional[List[str]] = None,
    priority: QuestionPriority = QuestionPriority.P1,
    reason: str = "", recommendation: str = "",
    technical_basis: str = "", allow_free_text: bool = True,
    author_input_needed: bool = False,
    progress_idx: int = 0, progress_total: int = 0,
) -> Question:
    """B 参数决策卡：单选/多选/数值+单位，标注来源与确认状态。"""
    q = Question(
        id=qid, prompt=title, title=title, description=description,
        card_type=CardType.PARAMETER, priority=priority, stage_id=stage_id,
        options=options, unit=unit,
        known_context=known_context or [], reason=reason,
        recommendation=recommendation, technical_basis=technical_basis,
        allow_free_text=allow_free_text,
        free_text_hint="其他变量",
        allow_defer=True, submit_label="提交答案",
        author_input_needed=author_input_needed,
        progress_idx=progress_idx, progress_total=progress_total,
    )
    q.recommendation = recommendation  # panel_prompt() adds the "建议：" label
    return _check(q)


def execution_card(
    qid: str, title: str, description: str,
    action: str, target: str, impact: str,
    stage_id: str = "执行", priority: QuestionPriority = QuestionPriority.P0,
    technical_basis: str = "",
) -> Question:
    """C 执行确认卡：列出动作/对象/影响，明确授权，无默认勾选与静默延后。"""
    opts = [
        Option("确认执行", "CONFIRM_EXECUTE", source="agent_proposal",
               rationale="仅在用户明确选择后获得执行授权"),
        Option("取消 / 返回检查", "CANCEL", source="agent_proposal",
               rationale="不执行任何操作"),
    ]
    q = Question(
        id=qid, prompt=title, title=title, description=description,
        card_type=CardType.EXECUTION, priority=priority, stage_id=stage_id,
        options=opts, known_context=[action, target, impact],
        reason="; ".join([action, target, impact]),
        technical_basis=technical_basis,
        allow_defer=False, required=True, submit_label="确认执行",
    )
    return _check(q)


# --- 6.0 four dedicated scenarios (spec 04 section 3.4) -----------------

def review_feedback_card(
    qid: str, title: str, description: str, options: List[Option],
    review_source: str = "RE", recommendation: str = "",
    stage_id: str = "P1", known_context: Optional[List[str]] = None,
) -> Question:
    """P1 实验方案审查反馈卡：复用科研讨论卡，展示 RE 审查问题与判断项。"""
    ctx = ["审查来源: %s" % review_source] + list(known_context or [])
    return discussion_card(
        qid=qid, title=title, description=description, options=options,
        recommendation=recommendation, stage_id=stage_id, known_context=ctx,
        reason="RE 审查反馈，需用户判断争议点",
    )


def parameter_approval_card(
    qid: str, title: str, description: str, options: List[Option],
    unit: str = "", stage_id: str = "P2", recommendation: str = "",
    known_context: Optional[List[str]] = None,
    identifiability: Optional[Dict[str, Any]] = None,
) -> Question:
    """P2 参数协商与批准卡：复用参数决策卡，明确批准≠运行。

    SCI-001 fix: IT SKILL.md §8 / CV SKILL.md require the real inversion
    diagnostics (inverse_unique, null_space_dimension_lower_bound, observable
    channel count) to be presented as a MANDATORY input to parameter approval.
    Accept an ``identifiability`` dict and render it into the card context so
    the user cannot approve a parameter plan while unaware of structural
    underdetermination. Missing/invalid values are labelled explicitly; no
    diagnostic is ever silently upgraded to a unique solution.
    """
    ctx = list(known_context or []) + [
        "批准参数方案 ≠ 批准正式运行（正式运行在 P3 单独授权）"]
    if identifiability is None:
        ctx.append("可辨识性诊断: NOT_CAPTURED（未运行 cv_calibrate；不得据此声明唯一解）")
    else:
        inv = identifiability.get("inverse_unique", "NOT_CAPTURED")
        nsd = identifiability.get("null_space_dimension_lower_bound", "NOT_CAPTURED")
        ch = identifiability.get("observable_channels", "NOT_CAPTURED")
        eq = identifiability.get("equivalent_solutions", "NOT_CAPTURED")
        ctx.append("可辨识性诊断: inverse_unique=%s；零空间下界=%s；观测通道=%s；等效解=%s"
                   % (inv, nsd, ch, eq))
        if inv is False or str(inv).lower() in ("false", "no"):
            ctx.append("结构性欠定：参数不可唯一识别；禁止据拟合唯一解或缩小搜索范围造假唯一解")
    return parameter_card(
        qid=qid, title=title, description=description, options=options, unit=unit,
        stage_id=stage_id, recommendation=recommendation,
        known_context=ctx, reason="CV 参数协商结果待用户批准",
    )


def recovery_authorization_card(
    qid: str, title: str, description: str,
    action: str, target: str, impact: str,
    anomaly_level: str = "L2", run_event_id: str = "",
    recovery_condition_confirmed: bool = False,
    checkpoint_ref: str = "", stage_id: str = "P3",
) -> Question:
    """P3 异常处置与恢复授权卡：复用执行确认卡，分离恢复条件确认与恢复授权。"""
    if not recovery_condition_confirmed:
        raise ValueError(
            "必须先由用户确认恢复条件（科研决策），再生成恢复运行授权卡")
    ctx = [
        "异常等级: %s" % anomaly_level,
        "运行事件: %s" % (run_event_id or "未提供"),
        "恢复条件: 已由用户确认",
        "恢复起点: %s" % (checkpoint_ref or "未指定"),
        "科研决策与操作许可分离：本卡仅授予恢复运行操作许可",
    ]
    if anomaly_level == "L3":
        ctx.append("严重异常：HL 已按预设停止条件立即停止并保留证据")
    q = Question(
        id=qid, prompt=title, title=title, description=description,
        card_type=CardType.EXECUTION, priority=QuestionPriority.P0,
        stage_id=stage_id,
        options=[
            Option("授权恢复运行", "CONFIRM_RESUME", source="agent_proposal",
                   rationale="仅限绑定检查点与版本的恢复操作"),
            Option("取消 / 保持暂停", "CANCEL", source="agent_proposal",
                   rationale="不恢复运行"),
        ],
        known_context=[action, target, impact] + ctx,
        reason="; ".join([action, target, impact]),
        allow_defer=False, required=True, submit_label="授权恢复",
    )
    return _check(q)


def plotting_approval_card(
    qid: str, title: str, description: str,
    analysis_scope: str, figure_scope: str,
    stage_id: str = "P4", options: Optional[List[Option]] = None,
) -> Question:
    """P4 绘图与分析批准卡：复用执行确认卡，确定 SV 分析与图件范围。"""
    opts = options or [
        Option("批准分析与图件范围", "CONFIRM_PLOT", source="agent_proposal",
               rationale="仅限下列明确范围，未批准不生成正式图件"),
        Option("暂缓 / 仅探索性 DRAFT", "DRAFT_ONLY", source="agent_proposal",
               rationale="探索性图件标注 DRAFT，不作为正式交付"),
    ]
    q = Question(
        id=qid, prompt=title, title=title, description=description,
        card_type=CardType.EXECUTION, priority=QuestionPriority.P0,
        stage_id=stage_id, options=opts,
        known_context=["分析范围: %s" % analysis_scope,
                       "图件范围: %s" % figure_scope,
                       "未获批准不得生成正式图件"],
        reason="SV 分析与绘图范围待用户批准",
        allow_defer=True, submit_label="批准范围",
    )
    return _check(q)


def card_from_question_set(item: Dict[str, Any], stage_id: str = "设计") -> Question:
    """Convert an existing question_set item into a spec-compliant card.

    Used by the panel renderer so that every question shown to the operator —
    including M1/M2 legacy question sets — passes validate_card() first.
    Shortens over-long titles/descriptions by splitting into discussion only
    when necessary; otherwise the original concise text is kept.
    """
    qid = str(item.get("id") or item.get("question_id") or "q")
    prompt = str(item.get("question") or item.get("prompt") or qid)
    title = prompt.split("\n")[0][:20]
    desc = ""
    if "\n" in prompt:
        desc = prompt.split("\n", 1)[1][:50]
    if not desc:
        desc = "请作出一个明确决策，结果将进入后续分析。"
    opts: List[Option] = []
    for o in item.get("options", []):
        if isinstance(o, str):
            opts.append(Option(o[:18], o, source="agent_proposal"))
        elif isinstance(o, dict):
            label = str(o.get("label") or o.get("question") or "")[:18]
            opts.append(Option(
                label, o.get("value", label),
                unit=str(o.get("unit", "")),
                source=str(o.get("source") or "agent_proposal"),
                basis=str(o.get("basis") or o.get("description") or "")[:40],
                recommended=bool(o.get("recommended")),
            ))
    if not opts:
        opts = [Option("确认", "CONFIRM", source="agent_proposal"),
                Option("返回讨论", "DISCUSS", source="agent_proposal")]
    ctype = CardType(item.get("card_type", CardType.PARAMETER.value))
    return parameter_card(
        qid, title, desc, opts,
        stage_id=stage_id,
        priority=QuestionPriority(item.get("priority", QuestionPriority.P1.value)),
        reason=str(item.get("why", "")),
    ) if ctype != CardType.EXECUTION else execution_card(
        qid, title, desc, "执行操作", "当前模型", "见卡片说明", stage_id=stage_id)


def decision_summary(q: Question, answer: Any) -> Dict[str, Any]:
    """规范 6.7/6.10：提交后复述将被记录的选择。"""
    return {
        "question_id": q.question_id,
        "card_type": q.card_type.value,
        "title": q.title,
        "answer": answer,
        "deferred": str(answer) == "DEFERRED",
        "author_input_needed": str(answer) == AUTHOR_INPUT_NEEDED,
        "requires_execution_approval": q.card_type == CardType.EXECUTION,
        "status": CardStatus.DEFERRED.value if str(answer) == "DEFERRED"
                  else CardStatus.ANSWERED.value,
        "known_context": q.known_context,
        "submit_label": q.submit_label,
    }


# --- P3 HL 双路径强制闸门卡片（Stop hook 回喂使用） -----------------------

def hl_launch_path_card(qid: str = "hl_launch_path", stage_id: str = "P3") -> Question:
    """P3 强制路径选择卡：Console 立即启动 / GUI 手动启动。

    与 hooks/stop_guard.py 的 LAUNCH_PATH_TOPIC 配套。该卡只决定路径，
    维度由 hl_engine_dimension_card 单独确认，避免单卡多决策。
    """
    q = Question(
        id=qid, prompt="选择HL启动路径", title="选择HL启动路径",
        description="两条路径均已跑通，请选择本次执行方式。",
        card_type=CardType.PARAMETER, priority=QuestionPriority.P0,
        stage_id=stage_id,
        options=[
            Option("Console 无头启动", "console", source="agent_proposal",
                   basis="插件自动拉起 console 并启动 bridge，选后立即启动"),
            Option("GUI 手动启动", "gui", source="agent_proposal",
                   basis="用户在 2D/3D GUI 输入两行 bridge 语句并确认连接后再启动"),
        ],
        known_context=[
            "两条路径均已在真实 PFC 环境跑通",
            "Console 由插件拉起；GUI 由用户管理窗口与生命周期",
            "最终均连接 bridge 端口 9001",
        ],
        reason="Stop 闸门要求：路径决定启动方式，必须在执行授权前由用户确认",
        allow_defer=False, required=True, submit_label="确认路径",
    )
    return _check(q)


def hl_engine_dimension_card(qid: str = "hl_engine_dimension",
                             stage_id: str = "P3") -> Question:
    """P3 强制引擎维度卡：PFC2D / PFC3D，必须唯一。"""
    q = Question(
        id=qid, prompt="确认引擎维度", title="确认引擎维度",
        description="本次 PFC 执行使用哪个维度的引擎？",
        card_type=CardType.PARAMETER, priority=QuestionPriority.P0,
        stage_id=stage_id,
        options=[
            Option("PFC2D", "pfc2d", source="agent_proposal",
                   basis="打开 pfc2d GUI 或由插件拉起 pfc2d console"),
            Option("PFC3D", "pfc3d", source="agent_proposal",
                   basis="打开 pfc3d GUI 或由插件拉起 pfc3d console"),
        ],
        known_context=["维度决定实例 ID、GUI 窗口与 RunConfig，选错会导致实例无法启动"],
        reason="Stop 闸门要求：路径决策必须同时明确 2D/3D，不得两者都写",
        allow_defer=False, required=True, submit_label="确认维度",
    )
    return _check(q)


def gui_connection_confirmation_card(qid: str = "gui_connection_confirm",
                                     stage_id: str = "P3",
                                     dimension: str = "pfc2d",
                                     port: int = 9001) -> Question:
    """P3 GUI 路径连接确认卡：两行语句 + 真实监听检查后才启动。"""
    lines = "import itasca_mcp_bridge；itasca_mcp_bridge.start()"
    q = Question(
        id=qid, prompt="确认GUI桥接连接", title="确认GUI桥接连接",
        description="请在 GUI 执行两行语句后确认连接状态。",
        card_type=CardType.EXECUTION, priority=QuestionPriority.P0,
        stage_id=stage_id,
        options=[
            Option("已连接，开始启动", "connected", source="agent_proposal",
                   rationale="仅在 bridge 实测监听后才允许启动"),
            Option("尚未连接，暂缓", "not_ready", source="agent_proposal",
                   rationale="不启动任何 PFC 进程，可回 GUI 完成后重新确认"),
        ],
        known_context=[
            "在 %s GUI 的 IPython 控制台输入：%s" % (str(dimension).upper(), lines),
            "Bridge 监听端口：%d" % int(port),
            "Stop 闸门会实测端口；口头确认不能替代监听事实",
        ],
        reason="GUI 路径必须先确认 bridge 就绪，再开始执行",
        technical_basis="bridge.start() 由用户在 GUI 内执行，插件不接管 GUI 生命周期",
        allow_defer=False, required=True, submit_label="确认执行",
    )
    return _check(q)


__all__ = [
    "discussion_card", "parameter_card", "execution_card", "decision_summary",
    "review_feedback_card", "parameter_approval_card",
    "recovery_authorization_card", "plotting_approval_card",
    "hl_launch_path_card", "hl_engine_dimension_card",
    "gui_connection_confirmation_card",
]
