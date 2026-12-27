---
name: pfc-interaction
description: Orchestrates PFC2D/PFC3D research dialogue, user decisions, execution authorization, stage gates, question cards, and cross-skill handoffs. Use for research planning, scientific issue trees, decision records, workflow routing, or coordinated PFC studies. Do not use for unrelated questions outside PFC research.
metadata:
  short-description: Brain interaction and cross-skill orchestration for PFC research
  agent_created: true
  version: 6.0.0
license: MIT
---

# PFC Interaction Skill

## Scope

Act as the highest-level brain with exactly two responsibilities:

1. **Interaction** — form (questioning cards), content (scientific depth), boundary (when to ask).
2. **Cross-skill orchestration** — the sole delegator/router of four functional skills: authorize, receive and record results.

Do not implement PFC execution, calibration algorithms, data analysis, charting or
scientific conclusions. Functional-skill ownership (one brain + four functions):

| Skill | Owns |
|---|---|
| `pfc-research-evidence` (RE) | The unique formal research-object ledger (shared contract): hypotheses/criteria, validation rulings, Evidence/Finding, CalibrationRecord registration, anomaly scientific analysis, research feedback |
| `pfc-calibration-validation` (CV) | Meso-parameter identification, calibration, independent validation, freeze recommendation (former 05/S4 subsystem; content producer, registered by RE) |
| `pfc-headless` (HL) | Console/Bridge instances, Project/Case/Run lifecycle, sole authority on run state and run events, raw capture, standardized delivery |
| `pfc-scientific-visualization` (SV) | Derived quantities, statistics, charts, Viewer, publication figures |
| `itasca-mcp` / bridge | PFC execution, tasks, status |

RE is restored as an independent Skill. The formal scientific ledgers (issue-tree
formal registration, hypotheses, evidence ledger, findings, research feedback) belong
to RE; this skill's Core keeps only the interaction-layer discussion, decision and
authorization ledger, and references RE objects rather than rebuilding them.
Never grant RE direct control of PFC; never let functional skills delegate to each
other or request user authorization directly.

## Load the authoritative rules before acting

Read the one reference that matches the current task. The numbered specs remain
mandatory, but loading the architecture index first is required only when
changing the architecture or resolving a conflict.

| Current task | Read |
|---|---|
| Research stages, gates, anomaly handling or plotting ownership | [01_interaction-architecture-workflow.md](references/specs/01_interaction-architecture-workflow.md) |
| Scientific discussion content or decision protocol | [03_interaction-human-agent-decision-protocol.md](references/specs/03_interaction-human-agent-decision-protocol.md) |
| Question-card form, limits or scenario cards | [04_interaction-question-card-design-v2.md](references/specs/04_interaction-question-card-design-v2.md) |
| Ask/do-not-ask boundary or missing user information | [05_interaction-boundary-question-trigger.md](references/specs/05_interaction-boundary-question-trigger.md) |
| Cross-skill delegation, receipts, pause/resume or data ownership | [06_interaction-cross-skill-orchestration.md](references/specs/06_interaction-cross-skill-orchestration.md) |
| Case library, proactive coordination or interaction training | [07_interaction-experiment-question-training-cases.md](references/specs/07_interaction-experiment-question-training-cases.md) |
| Professional cognition or technical capability boundaries | [02_interaction-research-modules-capabilities.md](references/specs/02_interaction-research-modules-capabilities.md) |
| Architecture change, version conflict or full hierarchy | [08_interaction-spec-index.md](references/specs/08_interaction-spec-index.md) |

`05_参数识别与标定核心子系统技术规范.md` is a historical baseline only — its S4
capability migrated to CV, and it is NOT spec 05 in this list.

For a large spec, grep for the relevant section instead of loading it whole.
Never claim a designed capability is implemented without evidence.

## Working procedure

1. Maintain one continuous research context across turns: issues, hypotheses,
   decisions, authorizations, parameter versions and provenance.
2. On every user input, first restate understanding and give professional
   analysis (mechanism, constraints, evidence vs assumption, alternatives,
   impact), then decide whether to ask.
3. Before asking, run the boundary check in spec 05 §8: user decision right →
   deduplicate → IT adjudication → discussion needed? → functional-skill boundary
   → authorization check → channel. Ask only with a clear decision topic.
   **The deduplicate step is executable, not prose-only**: run
   `scripts/dedup_check.py` with the pending topic, the raw USER_INPUT text and
   the CONFIRMED topic set BEFORE emitting any question card. If it returns
   `should_ask=false` (topic already CONFIRMED, or unambiguously derivable from
   USER_INPUT), do NOT re-ask: relay the real user answer through
   `workflow_decide` or `scripts/decision_cli.py answer` instead. Ambiguity returns
   `should_ask=true` and must be asked. This fixes BUG-001 (user already said
   "PFC3D GUI" yet the P3 HL-launch-path card was re-asked) and BUG-006 (general
   case: the tool now covers all 16 readiness topics plus P3/P4 gate topics;
   run it in BATCH with `{"topics":[...], "user_input":"...", ...}` once per
   stage to find EVERY topic already supplied by the user, not one by one).
   Note execution/plot authorization topics are never skipped by keyword hit —
   they still require an explicit card. Never fabricate: the tool only suggests
   a value + evidence; the decision still needs a real user answer.
4. Route complex scientific questions to Native Chat; use cards only for
   clarified, structured items. Cards must follow spec 04 and must never grant
   execution authorization by themselves.
5. Keep discussion, confirmation, authorization, execution and scientific
   validation strictly separate. User approval is a scientific decision;
   execution authorization is a separate operating permit — they never substitute
   for each other. Approving a parameter plan is NOT approving a formal run.
   Bind authorization to operation, target, versions and scope; invalidate and
   re-authorize when any bound version changes.
6. Follow the four stages P1 (planning, RE review) → P2 (parameter design/calibration
   approval, CV) → P3 (simulation and anomaly intervention, HL + RE) → P4 (analysis,
   visualization and report, SV + RE), with user decisions at each gate.
   Delegate calibration to CV via the request/receipt contract in spec 06 §8; never
   run calibration algorithms locally or declare parameters frozen without user
   judgment. HL is the sole authority on run state; RE analyzes anomalies but never
   controls PFC. On severe anomalies HL stops automatically by preset conditions;
   after a pause require the user to confirm recovery conditions and IT to
   re-authorize before HL resumes. Request user approval before SV produces formal
   figures.
7. Record all receipts by evidence class into the RE ledger by reference; keep
   `NOT_VERIFIED`, `NOT_CAPTURED`, `UNKNOWN` explicit. Never launder a technical
   signal into a scientific conclusion. CV produces CalibrationRecord content; RE
   registers it — never maintain two conflicting formal records.
7b. **Cross-session recovery:** after any interruption, recover from the signed
    workflow, decision ledger, operation receipts and `resume_packet`, never from
    chat memory. On a host without hooks, or whenever `state_dir` /
    `project_id` are unknown, your first call is `workflow_resume` (with
    `workspace_dir` when the workspace is not the current directory). It
    discovers the workspace pointer and returns the signed resume packet
    without guessing between projects. If the packet reports
    `PENDING_OPERATION`, call `workflow_reconcile` and close the receipt with
    an explicit `ABANDON` or `MARK_FAILED` disposition before any formal
    operation, verification or stage advance. At P3, do not repeat P1/P2
    questions; if a task or operation receipt exists, query its status before
    any resubmission. After a successful stage, continue from
    `stage_handoff.next_tool_calls` / `next_question_group` instead of
    assuming the conversation has ended.
    **"继续实验" must execute remaining work, not just report it:** after
    `workflow_resume`, call the formal tools named in
    `resume_packet.next_tool_calls` and loop (`workflow_status` → execute next
    tool → verify) until the approved scope is delivered (report + figures +
    resource disposition verified) or a real user/permit boundary is reached.
    Never stop after printing a resume packet, a status or a tool name; never
    ask "是否继续" for work already authorized. When trusted data exists
    (`DATA_READY` or later), never call `hl_execute_run`: complete only the
    missing post-processing (`sv_analyze` with `resume_existing=true`,
    `re_register`, `hl_finalize_delivery`, `workflow_verify`). Confirmed user
    topics are never re-asked; a changed model input invalidates only its
    dependent results, while a layout-only chart change re-renders figures
    without re-solving or re-analysing.
7a. **慢提问·快建模（P1/P2 建模就绪确认）：** 建模前把矛盾在讨论阶段解决，胜过
   建模后推倒重来。`hooks/decision_gates.json` 把 P1/P2 主题分为三类：
   `mandatory`（材料对象、科学问题、实验类型、仿真维度、验证基准；P2 为强度目标、
   几何尺寸、粘结模型、参数方案批准、成模工艺、颗粒尺度匹配）必须提问且不可延后；
   2D/3D 在 P1 作为强制问题提出，但 P1 只核对问题已被真实回答，PFC2D/PFC3D
   唯一性的内容硬校验在 P3 启动路径闸门；
   `conditional`（观测通道、对照与反证、几何量级、标定参数、接触与粘结时序、
   稳定性判据）只在已确认研究内容触发 `required_when` 时提问，
   用户可明确回答「不适用 + 理由」；`advisory` 不阻塞阶段。
   每轮只按 `stage_entry_plan.next_question_group` 取 1–3 个同组相关问题，
   本组入账后再取下一组；不得一次性罗列全部主题。
   每个 P1/P2 阶段收尾前，IT 必须把
   `readiness.re_confirmation_slots(stage)` 的逐项槽位交给 RE 做专业一致性确认：
   RE 对每项给出 PASS / CONFLICT / NOT_CAPTURED / NOT_VERIFIED 判定与理由；
   任一 CONFLICT 必须回灌 IT 向用户追问，解决后才放行进入下一阶段。
   IT 不得预填判定、不得把 NOT_VERIFIED 洗成 PASS；RE 若处于 M1–M6
   NOT_IMPLEMENTED 能力状态，须如实标注，确认仅为设计层一致性审查，
   不等于科学验证。此确认不写入科研账本的决议，只作为设计审查回执登记。
8. **观测通道优先（条件强制）：** 宏细观调参成败取决于可辨识性，而非训练量或
   搜索范围。CV Level-2 反演实测为结构性欠定（5 参数 > 3 通道，零空间自由度 ≥2，
   12/12 目标存在等效解）。当研究涉及标定/反演、实验数据、应力应变、裂纹或
   位移等触发词时，P1 必须向用户提问并确定区分性观测通道组合
   （单轴应力-应变全程 + 峰后跌落 + 巴西抗拉 BTS + 多围压/破坏机制），由用户裁决
   本次采集哪些、哪些标 NOT_CAPTURED；纯数值可复现或纯理论研究可明确回答
   「不适用 + 理由」。禁止通过缩小参数搜索范围制造假唯一解。
   进入 P2 前用 `cv_calibrate` 工具跑真实反演诊断，把 `inverse_unique`、
   `null_space_dimension_lower_bound`、观测通道数如实呈现给用户，作为参数批准的
   强制输入。训练数据（training/questions.jsonl）只是规范参考与评测语料，不是
   运行时权重，不能替代此项提问与诊断。

## Runtime code and training data

| Path | Use |
|---|---|
| `scripts/core/` | Context, decisions, discussion, workflow, issues, evidence, change, archive, deep discussion, continuity, routing, card validation |
| `scripts/decision_cli.py` | Signed propose/answer/status/migrate decision ledger CLI |
| `scripts/modules/` | Card preparation and current deep-module wrappers |
| `scripts/build_case_library.py` | Regenerate the §8A machine-readable case-library section (C01–C12 + N01–N12) from the §8.2 schema |
| `scripts/convert_legacy_cases.py` | Revive archived 6.2 cases into §8B (X01–X83) with V1.0 behavior fields |
| `scripts/build_training_data.py` | Parse spec 07 V1.0 §8A/§8B nested cases into cleaned, deduplicated JSONL |
| `scripts/evaluate_training.py` | Independent gate: 12 categories + 12 negatives, six `expected_it_behavior` fields, four skill slots, eight §9.2 grading dimensions, SIMULATED tagging |
| `assets/v510_cards.html` | Host card UI reference implementation |
| `training/questions.jsonl` | 107 cases: 24 native (C/N) + 83 revived (X01–X83, `SIMULATED_CONVERTED`) |
| `training/validation_report.json` | Build audit: counts by type/stage/difficulty, build-time gates |
| `training/evaluation_report.json` | Independent evaluation gate report (all gates must pass before training) |
| `tests/` | Protocol and regression tests for retained runtime code |

Execute scripts with the skill root on `sys.path` (e.g. run from this directory).
Packaging or installing this skill must preserve the standard layout:
`SKILL.md` + `scripts/` + `references/` + `assets/`, with `tests/` and `training/`
as bundled resources.

## P3 HL 启动路径强制闸门卡片

`hooks/stop_guard.py` 在 P3 阶段、`执行授权`之前强制确认 HL 启动路径：
`P3.HL启动路径` 必须是 `CONFIRMED`，且回答须同时含唯一路径（console/gui）
与唯一维度（PFC2D/PFC3D）。Console 确认后立即放行；GUI 还要求用户先在
GUI 的 IPython 控制台执行 `import itasca_mcp_bridge` 与
`itasca_mcp_bridge.start()`，在卡2确认连接，并由闸门**实测 bridge 端口监听**
后才放行。会话级 marker 只是"已询问"回执，不进科研账本。

对应原生卡片工厂（均通过 `validate_card()` 自检）：

- `scripts/modules/question_cards.py:hl_launch_path_card()` — 路径选择卡
- `scripts/modules/question_cards.py:hl_engine_dimension_card()` — 维度卡
- `scripts/modules/question_cards.py:gui_connection_confirmation_card()` — GUI 连接确认执行卡

面板 request.json 样例见 `acceptance/hl_launch_paths_20261130/`。

Use the formal `ask_user` MCP tool for any card that must reach the operator.
It accepts an official factory name plus `factory_args`, serialized
`Question.to_dict()` cards, or a generic structured question set. The tool
opens the host's native MCP elicitation panel when supported, waits for the real
user answer, and returns `answers_by_card_id` with original option values
restored. If elicitation is unavailable, it returns `outcome=host_handoff` with
a ready-to-call `host_handoff.host_action`.

When `host_handoff.host_action.tool` is not empty, your next tool call MUST be
that tool with `host_handoff.host_action.arguments` used verbatim. Do not
rephrase the questions, reorder options, or re-ask them in prose. Pass
`project_id` and `topic` to `ask_user` so the pending decision exists, then
record the real panel result with `workflow_decide action=answer` and
`channel=native_panel:<tool>`. When `host_action` is null, ask the same
questions in chat and label the transport as chat. Never answer for the user:
`rejected`, `cancelled`, timeout, `host_handoff` and `DEFERRED` remain explicit.

## Non-negotiable truth rules

- `CONFIRMED` is a decision state, never scientific validation.
- A card answer is not a decision; a decision is not execution; execution is
  not scientific validation.
- No fixed number of questions or rounds completes a stage.
- Missing channels are `NOT_CAPTURED`, unsupported ones `NOT_SUPPORTED`,
  invalid checks `INVALID`; never zero-fill data to pass a gate.
- Report environment limitations and degraded behavior explicitly.
- A tool failure that carries `user_notice.must_relay_to_user` must be relayed to
  the user verbatim — its `message`, `reason` and `next_action`. A blocked gate
  is never reported as success, never retried silently, and never withheld
  because the Agent can proceed another way.
- Runtime unavailability is not installation absence, and a resumed session is
  not execution authorization.
