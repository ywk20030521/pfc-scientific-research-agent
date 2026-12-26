# P 阶段连续性修复实施记录（1.2.6）

**日期：** 2026-12-04
**远端基线：** `e1d17a8`（1.2.5）
**实施版本：** 1.2.6
**验证范围：** 代码、迁移、单元/集成测试、发布清单、Generic MCP smoke
**未验证范围：** 真实 PFC Run、真实宿主完整 P1→P4 会话、科学结论

---

## 1. 已实施

### Workflow 事务底座

- `WorkflowStore` 记录升级到 schema `1.1.0`，增加 `record_version` 和
  `transition_receipts`。
- `preflight_transition()` 只读检查对象、可信断言和 expected version。
- `commit_transition()` 在同一跨进程文件锁内完成版本检查、幂等检查、状态更新、
  转换回执和原子替换。
- 同一幂等键和相同输入重放返回原回执；键冲突返回
  `TRANSITION_RECEIPT_CONFLICT`。
- 旧记录显式迁移；旧状态保留，但无回执历史标记为
  `TRANSITION_HISTORY_UNVERIFIED`，不会自动获得执行凭据。

### 阶段入口计划

- `stage_policy.build_stage_entry_plan()` 统一返回下一 canonical state、
  display stage、缺失对象、未决用户事项、下一工具和幂等键。
- `workflow_status` 和 `research_route` 返回同一份 `stage_entry_plan`。
- `workflow_advance` 重新计算计划；`BLOCKED`、`NEEDS_USER` 和过期版本均拒绝。
- 没有实质决策时不再生成“是否进入下一阶段”的泛化问题。
- `CALIBRATION_READY -> SIMULATION_READY` 经 P2 决策和对象绑定推进；P4 技术
  状态仍只能由 Verification Service 推进。

### Gateway 正式操作入口

- HL prepare/execute/finalize/interrupt 统一检查项目、阶段、模型、参数和
  Run 配置，并校验签名执行凭据。
- SV analyze 与 RE register 统一检查阶段、对象和用户决策。
- 正式操作开始前写 signed operation receipt，结束后写
  `SUCCEEDED`、`FAILED` 或 `PARTIAL`。
- 动作成功但验证失败时保留原 Workflow 状态，标记
  `executed_unrecorded=true`，不得返回 `PASS`。

### 决策与执行授权

- 决策账本增加 `STAGE_CONTINUATION`、`SCIENTIFIC_APPROVAL`、
  `AUTHORIZATION_INTENT`、`OPERATION_PERMIT`、`RECOVERY_CONDITION`、
  `RECOVERY_PERMIT` 和 `LEGACY_UNCLASSIFIED`。
- 只有单独确认的 `OPERATION_PERMIT` 可生成 operation permit。
- 执行凭据绑定 Workflow state、record version/hash、
  `CALIBRATION_READY -> SIMULATION_READY` transition receipt，以及决策账本快照。
- HL 执行时重新读取并验证 Workflow、转换回执、决策账本、模型/参数哈希、
  context version 和 nonce。

### Hook 兜底

- 保留 canonical/display 阶段一致性、提前出现 Run/交付/SV 产物检查。
- 新增未完成或 `PARTIAL` operation receipt 检查。
- 新增 `EVIDENCE_REVIEW` 前出现报告范围产物的检查。
- Hook 仍只读取和阻断，不写 Workflow、不生成可信断言、不替用户决策。

---

## 2. 验证证据

| 检查 | 结果 |
|---|---|
| 根测试 `tests/` | 155/155 PASS |
| Headless 测试 | 28/28 PASS |
| RE 测试 | 3/3 PASS |
| Python 编译检查 | PASS |
| 构建清单 | 691 文件，committed/tree/packaged 三方一致 |
| Generic MCP smoke | 26 tools、5 resources、PASS |
| 隔离 Codex 1.2.6 安装态 doctor | `installation_ready=true`；install manifest、MCP、Hook binding 与 SessionStart/Stop/UserPromptSubmit 全 PASS |
| 安装态 Generic MCP smoke | 在隔离安装树运行，26 tools、5 resources、PASS |
| P1→P4 集成测试 | `PROJECT_READY` 顺序推进至 `ANALYSIS_READY`，逐跳有 transition receipt |
| P4 后续链 | `ANALYSIS_READY -> EVIDENCE_REVIEW -> REPORT_READY` 自动转换测试 PASS |
| 并发事务 | 两并发提交仅一个成功，另一个因版本冲突拒绝 |
| 凭据失效 | Workflow 或决策账本签发后变化均拒绝执行 |

关键测试文件：

- `tests/test_workflow_transactions.py`
- `tests/test_stage_continuity.py`
- `tests/test_p_stage_continuity_e2e.py`
- `tests/test_gateway_security.py`
- `tests/test_execution_credential_guard.py`
- `tests/test_verification_service.py`
- `tests/test_hook_state_adapter.py`

**构建清单 SHA-256：**
`sha256:769fbbdd01633f7af9769c0ef15558332964fb2c1a7277d9b97ad35ec071c6ef`

---

## 3. 尚未关闭

- 未运行真实 PFC Console/GUI Run，不能声称本补丁已在真实模型上完成
  P1→P4。
- 未升级或改动用户现有 WorkBuddy 1.2.5 安装，也未在真实宿主会话中验证多轮提问。
- 隔离 Codex 安装态 `doctor` 已 PASS；其 `verification_status` 仍为
  `NOT_VERIFIED`，因为该临时树没有真实同源科研交付链。
- 科学状态保持 `NOT_VERIFIED`；技术同源链 PASS 不是材料、参数标定或独立验证
  结论。

因此，本次可以声明“P 阶段连续性断点已在代码、迁移和自动测试层关闭”，不能声明
“真实科研闭环已经通过”。
