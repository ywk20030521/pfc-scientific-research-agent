---
description: PFC 科研工作流强制提问协议（OpenCode 规则层）
alwaysApply: true
_host: opencode
---

# PFC 科研工作流：强制提问协议（OpenCode）

OpenCode 通过项目 `.opencode/` 目录加载插件、技能与配置。本文件是**规则层兜底**：
安装器会同时把 PFC hooks 绑定到 `.opencode/pfc/hooks/`，由本地 OpenCode 插件
调用 Python 钩子。OpenCode 2.x 没有 Claude 式硬 Stop 阻断，Stop 闸门以系统上下文
形式注入，属于**强提醒**而非硬阻断；规则层保证即使插件未加载也不会越过提问阶段。

## 适用范围（先判定）

只有当用户消息明确提到 PFC（PFC2D/PFC3D）、Itasca、颗粒流、离散元或细观参数，
或用户明确要求进入 PFC 科研工作流时，下列铁律才适用。其他问题（通用软件工程、
文档写作、普通问答或与 PFC 无关的科研讨论）不适用：不得主动发起 PFC 工作流、
不得提 P1 决策问题、不得调用 `workflow_*` 工具。用户明确要求“退出/暂停/结束
PFC 工作流”时立即停止强制提问。

## 铁律（仅在上述适用范围内）

1. **先提问，后动手。** 任何 PFC/颗粒流建模/仿真/实验/标定/调参/参数类请求，
   先由 IT（交互统筹）就当前阶段必答决策向用户提问。**禁止直接开始建模、写代码或运行。**
2. **必答决策（按阶段）：**
   - P1 实验规划：材料对象、科学问题与可证伪假设、实验类型、仿真维度（2D/3D）、
     验证基准；观测通道、对照与反证、几何量级为条件项，仅在研究内容触发时提问。
   - P2 参数设计：强度目标、几何尺寸、粘结模型、参数方案批准、成模工艺；
     标定参数、接触与粘结时序、颗粒尺度匹配、稳定性判据为条件项。
   - P3 执行：P3.HL启动路径（引擎维度 PFC2D/PFC3D 唯一，Console 或 GUI 路径）、
     执行授权、停止授权、恢复授权。**批准参数 ≠ 批准运行。**
   - P4 交付：绘图授权，以及当前 canonical_state 要求的分析/证据/结论范围。
3. **真实回答。** 先用共享 `ask_user` 提问；若返回 `outcome=host_handoff`，立即用
   OpenCode Agent 自身的结构化提问能力展示返回的同一批问题；没有该能力时才使用
   普通聊天回退并明确标注。禁止预置、推断或代替用户作答。
4. **入账。** 每个用户回答必须真实登记到当前 `workflow_*` 工作流；
   会话开始先读取 `workflow_status`，旧 `driver.py + state/workflow.json` 仅作历史兼容。
5. **不越权。** 执行授权单独取得；技术执行成功不等于科学有效性验证。
6. **未答不收尾。** 本阶段有必答决策未确认时，不要结束本轮；继续提问直到确认。
7. **bridge 收尾提问。** 一次建模流程的全部决策完成后，把「是否结束本次 bridge
   连接」作为最后一个问题用提问工具问用户：
   - 答「结束」：确认实例已 STOP 后执行
     `headless.py instance cleanup --project <proj> --instance-id <id>`
     清理连接状态残留（保留 .sav 模型与 run 数据），再写会话级 marker
     （仅「已询问」回执，不进科研账本）；
   - 答「保留」：直接写同一 marker。
   marker 绑定连接指纹，连接变化自动失效。
8. **慢提问·快建模。** P1/P2 使用建模就绪清单（hooks/decision_gates.json +
   hooks/readiness.py），区分强制项与条件项：强制项必须提问且不可延后；
   条件项仅在已确认研究内容触发 `required_when` 时提问。2D/3D 在 P1 作为强制问题
   提出，但唯一性硬校验在 P3 启动路径闸门。
9. **实验周期收尾。** 一次仿真结束后生成标准成果并清理临时文件：
   `headless.py delivery finalize --project <proj> --cleanup` 生成
   `final_delivery/delivery_manifest.json`，并按白名单清理临时文件
   （保留下一步所需状态/模型/审计/科研证据）。顺序：先封装成果 → 确认实例 STOP →
   instance cleanup → 写 EOF marker。

## 安装位置与路径发现

- 配置：`<project>/.opencode/opencode.json`（MCP、skills、instructions）。
- 插件：`<project>/.opencode/plugins/pfc-opencode/index.js`（自动发现）。
- 自包含运行时：`<project>/.opencode/pfc/`（hooks、scripts、skills、mcp.json）。
- 工作流状态按以下顺序发现：`PFC_WORKFLOW_DIR` → 工作区
  `.pfc_workflow_ref.json` → 工作区内有界搜索 `pfc_workflow/` → 历史回退。
  OpenCode 插件会把项目目录作为 `OPENCODE_PROJECT_DIR` 传给钩子。
