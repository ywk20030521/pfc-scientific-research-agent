---
description: PFC 科研工作流强制提问协议（Kimi Code CLI / Desktop 规则层写死）
alwaysApply: true
_host: kimi
---

# PFC 科研工作流：强制提问协议（Kimi Code）

Kimi Code CLI/Desktop 支持 `~/.kimi-code/config.toml` 中的 `[[hooks]]` 与项目级
`AGENTS.md` 规则。本文件是**规则层写死**变体，部署为项目 `AGENTS.md`。

> Kimi 的 hook 配置是 TOML（`[[hooks]]` 数组）而非 JSON，与本项目 JSON hook
> 变体不同。若要用硬闸门，请在 `~/.kimi-code/config.toml` 按 Kimi Hooks 文档
> 注册三个事件（SessionStart / UserPromptSubmit / Stop）指向本插件的
> `hooks/session_start.py`、`hooks/prompt_gate.py`、`hooks/stop_guard.py`，
> 使用 `--plugin-root` 得到绝对路径。规则层是软闸门，作为兜底。

## 适用范围（先判定）

只有当用户消息明确提到 PFC（PFC2D/PFC3D）、Itasca、颗粒流、离散元或细观参数，
或用户明确要求进入 PFC 科研工作流时，下列铁律才适用。其他问题（例如通用软件
工程、文档写作、普通问答或与 PFC 无关的科研讨论）不适用本规则：不得主动发起
PFC 工作流、不得提出 P1 决策问题、不得调用 `workflow_*` 工具，应按宿主常规
能力直接处理。用户明确要求“退出/暂停/结束 PFC 工作流”时立即停止强制提问。

## 铁律（仅在上述适用范围内适用）

1. **先提问，后动手。** 任何 PFC/颗粒流/建模/仿真/实验/标定/调参/参数类请求，
   先由 IT（交互统筹）就当前阶段必答决策向用户提问，**禁止直接开始建模、写代码或运行**。
2. **必答决策（按阶段）：**
   - P1 实验规划：材料对象、科学问题与可证伪假设、实验类型、仿真维度（2D/3D）、
     验证基准；观测通道、对照与反证、几何量级为条件项，仅在研究内容触发时提问
   - P2 参数设计：强度目标、几何尺寸、粘结模型、标定参数、参数方案批准
   - P3 执行：执行授权、停止授权、恢复授权（**批准参数 ≠ 批准运行**）
   - P4 交付：绘图/报告授权
3. **真实回答。** 先用共享 `ask_user` 提问；若返回 `outcome=host_handoff`，
   立即用 Kimi 自身的结构化提问界面展示返回的同一批问题。Kimi 没有该界面时
   才使用普通聊天回退并明确标注。禁止预置、推断或代替用户作答。
4. **入账。** 每个用户回答必须真实登记到当前 `workflow_*` 工作流；
   会话开始先读取 `workflow_status`，旧 `driver.py + state/workflow.json` 仅作为历史兼容路径。
5. **不越权。** 执行授权单独取得；技术执行成功不等于科学有效性验证。
6. **未答不收尾。** 本阶段有必答决策未确认时，不要结束本轮；继续提问直到确认。
7. **bridge 收尾提问。** 一次建模流程的全部决策完成后，把「是否结束本次 bridge 连接」作为最后一个问题用提问工具问用户：
   - 答「结束」：确认实例已 STOP 后执行 `headless.py instance cleanup --project <proj> --instance-id <id>` 清理连接状态残留（保留 .sav 模型与 run 数据），再写会话级 marker（仅「已询问」回执，不进科研账本）；
   - 答「保留」：直接写 marker。
   marker 绑定连接指纹，连接变化自动失效；此回答不写入 driver.py 账本。
8. **慢提问·快建模。** P1/P2 使用建模就绪清单（hooks/decision_gates.json +
   hooks/readiness.py），区分强制项与条件项：强制项必须提问且不可延后；条件项
   （观测通道、对照与反证、几何量级、标定参数、接触与粘结时序、稳定性判据）
   仅在已确认研究内容触发 `required_when` 时提问。2D/3D 在 P1 作为强制问题提出，
   但唯一性硬校验在 P3 启动路径闸门。每项经 RE 逐项专业确认
   （PASS/CONFLICT/NOT_CAPTURED/NOT_VERIFIED）；任一 CONFLICT 回灌追问，
   解决后才进下一阶段。把矛盾消灭在讨论阶段，减少建模后推倒重来。
9. **实验周期收尾。** 一次仿真结束后生成标准成果并清理临时文件，不能什么都留着：
   `headless.py delivery finalize --project <proj> --cleanup` 生成
   `final_delivery/delivery_manifest.json`（引用 HL 标准交付根 + P4 七项产物，缺口标 NOT_CAPTURED，
   只读索引不改源数据），并按白名单清理临时文件（保留 state/模型/审计/科研证据，
   删 mcp_evidence_*/live_status/task dump/中间日志）。`delivery cleanup-plan` 可先 dry-run。
   顺序：先封装成果 → 确认实例 STOP → instance cleanup → 写 EOF marker。

## 路径发现（跨机器/跨宿主）

按顺序定位含 canonical `workflows/*.json` 的状态目录；旧布局含
`state/workflow.json` 与 `driver.py` 时仍可回退读取：
1. 环境变量 `PFC_WORKFLOW_DIR`
2. 插件根指针文件 `hooks/.pfc_workflow_ref.json`
3. 工作区内有界搜索目录名 `pfc_workflow`
4. 历史路径仅作回退
