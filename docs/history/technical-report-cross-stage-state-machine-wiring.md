# PFC 插件跨阶段状态机接线技术报告

**日期：** 2026-12-04  
**对象：** `pfc-scientific-research-agent` 1.2.4  
**结论边界：** 技术同源链可以自动化验证；科学结论仍为 `NOT_VERIFIED`，RE M1–M6 仍为 `NOT_IMPLEMENTED`。

## 1. 问题判定

“独立工具链能跑，跨阶段状态机没有真正接线”成立。原因不是 Hook 文案不足，而是缺少可信迁移生产者：

- `workflow_assert` 拒绝可信断言；
- `WorkflowStore.set_verified_assertion()` 没有正式调用方；
- 通用 `workflow_advance` 不消费决策账本；
- 执行凭证没有要求 `SIMULATION_READY`；
- 正式工具成功后不推进 canonical state；
- Stop Hook 只检查当前阶段问题，无法发现已完成 Run、标准交付或 SV 产物未入账。

仅在 Stop Hook 中继续增加提示会形成“提示存在、状态不动”的假闭环，因此本次采用核心状态机优先、Hook 审计兜底的分层方案。

## 2. 分层架构

```text
Gateway decision/policy precondition
  -> controlled operation
  -> deterministic verification service
  -> signed verification report
  -> WorkflowStore atomic transition
  -> Stop Hook consistency audit
```

### 2.1 Gateway

- `workflow_decide` 记录真实用户回答并签名。
- `workflow_advance` 只允许由 `hooks/decision_gates.json` 定义的 P1/P2/P3 阶段。
- `DATA_READY`、`ANALYSIS_READY`、`EVIDENCE_REVIEW`、`REPORT_READY` 拒绝通过通用推进写入。
- `issue_execution_credential.py` 要求签名工作流处于 `SIMULATION_READY`，且模型、参数集、run config 与授权哈希一致。

### 2.2 Verification Service

`scripts/pfc_plugin/verification_service.py` 是可信断言唯一支持的正式生产者。调用方只提供路径：

```text
run_data     -> 重读 finalized Run 与 standard delivery -> DATA_READY
analysis     -> 重读 delivery、SV source contract 与 168+ 文件索引 -> ANALYSIS_READY
evidence     -> 重读 SV、CV、RE ledger 与 technical summary -> EVIDENCE_REVIEW
report_scope -> 要求签名“结论范围”决策 -> REPORT_READY
```

每条 verification report 均签名并绑定：

- `assertion`
- `object_type`
- `object_ref`
- `content_hash`
- `producer`
- `scientific_status=NOT_VERIFIED`

未签名报告、对象串换、哈希漂移和调用方注入 PASS 均失败关闭。

### 2.3 Formal Tool Wiring

成功操作会自动触发验证：

- `hl_finalize_run` → `verify_run_data`
- `sv_analyze` → `verify_analysis`
- `re_register` → `verify_evidence`

工具已成功但后置验证失败时，整体结果返回 FAIL，状态保持原阶段，不能继续报告为闭环完成。

### 2.4 Hook 职责

- SessionStart：注入 display stage、canonical state、待决事项。
- UserPromptSubmit：注入“禁止手工推进技术状态”的上下文。
- Stop：只做一致性审计。

Stop 会阻断：

- canonical/display 阶段矛盾；
- `DATA_READY` 前出现标准交付；
- `ANALYSIS_READY` 前出现 SV pipeline；
- 已完成或已 finalize 的 Run 没有验证入账；
- bridge 会话未收尾。

Hook 不复制验证算法，不生成 trusted assertion，不把技术 PASS 提升为科学 PASS。

## 3. 采集与证据路径修复

- `run prepare` 提交最小 `bridge_entry.py`；完整 `capture_case.py` 只作为导入模块，避免 Bridge 对整份采集源码重写。
- 每个 `itasca.command` 写入 `command_trace.jsonl`，记录标签、原文、SHA、状态和异常。
- `static.json` 必须包含 `balls.balls` 与 `walls.walls`，Ball 坐标/半径和 Wall 顶点拓扑必须有效。
- `emit_findings.py --run-id` 为必需参数，不再以 experiment ID 冒充 Run ID。
- findings 自动复制证据到 `project/analysis/findings/<feedback_id>/artifacts/`。
- feedback ingest 校验 Run、delivery manifest、experiment ID、引用路径和逐文件哈希。

## 4. 来源分类

| 来源 | 判定 | 可推进正式状态 |
|---|---|---|
| `FORMAL_AUTHORIZED_RUN` | Run finalize 完成，且 execution nonce 有消费授权审计 | 是 |
| `MANUAL_PFC_EXECUTION` | 真实 PFC 数据存在，但无完整正式授权链 | 否 |
| `AD_HOC_ACCEPTANCE_DATA` | 无完整 Run 或 real-PFC 采集记录 | 否 |

五个手工 UCS 数据可支持数值能力说明，但不能作为正式工作流验收证据。

## 5. 三路验证矩阵

每个缺陷按三个独立方向验证：

| 缺陷 | 方向 A | 方向 B | 方向 C |
|---|---|---|---|
| 无可信验证服务 | 正向后置迁移测试 | Gateway 注入 PASS 拒绝 | 未完成/篡改产物拒绝 |
| 凭证绕过阶段 | 正常签发 | `SIMULATION_READY` 前拒绝 | 账本签名篡改拒绝 |
| 通用推进绕过 | 签名决策满足后 PASS | 未满足决策拒绝 | 技术目标直接拒绝 |
| 工具未接线 | finalize 自动调用 | SV 自动调用 | RE 自动调用 |
| Hook 只看当前阶段 | 阶段矛盾阻断 | 下游交付泄漏阻断 | 完成 Run 未入账阻断 |
| 采集/拓扑断点 | bridge entry 静态检查 | 命令失败精确留痕 | 缺失 balls/walls 拒绝 |
| findings Run ID | 真实 Run ID 正例 | 空 Run ID 拒绝 | experiment ID 冒充拒绝 |
| 来源混淆 | 正式 Run | 手工 PFC | 临时数据 |

真实 PFC3D r4 标准交付另做独立哈希链验证：delivery manifest
`sha256:eb2c8995ca05657d30cbf05219e19ce1657ebe2520316b194e673e2ca708b326`，
SV 索引中 168 个 scientific files 全部通过。

隔离真实 E2E `bridge_e2e_r7` 进一步通过 PFC3D 9.0.0 + Bridge 0.6.18：

```text
instance.start
-> bridge_entry.py
-> 15 frames / 396 balls / 2 walls / 84 wall-vertex rows
-> COMPLETED / finalize VALIDATED
-> FORMAL_AUTHORIZED_RUN
-> DATA_READY
-> sv_analyze
-> ANALYSIS_READY
```

该 E2E 同时验证了 solve 命令列表逐条执行、每 Run 唯一 Python 模块加载、
动态墙拓扑的初始/最终快照，以及命令失败精确留痕。

## 6. 正确运行顺序

```text
workflow_create
-> workflow_decide P1/P2 decisions
-> workflow_bind verified objects
-> workflow_advance RESEARCH_PLANNING/CALIBRATION_READY/SIMULATION_READY
-> workflow_decide OPERATION_PERMIT (run.prepare)
-> execution_credential_issue
-> hl_prepare_run
-> workflow_decide OPERATION_PERMIT (run.execute)
-> execution_credential_issue
-> hl_execute_run
-> hl_run_status                 [read-only]
-> workflow_decide OPERATION_PERMIT (run.finalize)
-> execution_credential_issue
-> hl_finalize_run  [auto run_data verification]
-> workflow_decide analysis questions + plotting authorization
-> sv_analyze      [auto analysis verification]
-> cv_inspect + workflow_decide evidence review
-> re_register     [auto evidence verification]
-> workflow_decide conclusion scope
-> workflow_verify report_scope -> REPORT_READY
```

## 7. 未解决与不在本次声明范围

- Bridge 0.6.18 的最小入口与真实 PFC3D E2E 已通过；更复杂模型仍需各自验证。
- RE M1–M6 科学审查仍未实现。
- 科学结论仍为 `NOT_VERIFIED`。
- 手工历史数据不会被追溯提升为正式授权 Run。

## 8. 跨会话中断的三项接线（实现补充）

工具层状态机已经由验证服务推进；会话层此前仍依赖 Hook。本次补充三个机制：

1. **恢复入口 `workflow_resume`**：无需参数即可按
   `PFC_WORKFLOW_DIR -> 工作区指针 -> 有界搜索` 发现签名工作流。
   写入/读取指针都不替代签名校验；多项目时返回
   `WORKFLOW_PROJECT_AMBIGUOUS`，不自动选择。`workflow_create` 会自动写入
   `.pfc_workflow_ref.json`，因此未安装 Hook 的宿主也能在新会话恢复。
2. **崩溃对账 `workflow_reconcile`**：恢复包在任意阶段发现
   `STARTED/PARTIAL/EXECUTED_UNRECORDED` 回执时，不再只提示 P3 查询，而是把
   `next_action` 设为 `reconcile_operation`。新正式操作、`workflow_verify`
   和 `workflow_advance` 都会被阻断，直到回执以显式 `ABANDON` /
   `MARK_FAILED` 处置关闭。处置结果重新签名并写入
   `reconciliations.jsonl`，未知结果永远不会被提升为成功。
3. **阶段交接 `stage_handoff`**：正式操作、验证、推进和状态查询在成功后直接
   返回下一状态、下一步工具调用和待提问主题，Agent 不需要额外调用
   `workflow_status` 才能继续对话。

另外，`RECOVERY_REQUIRED -> SIMULATION_READY` 现在要求已确认的
`RECOVERY_PERMIT` 或 `RECOVERY_CONDITION` 决策；Kimi/TRAE/DeepSeek
Harness/generic MCP 适配器声明 `bootstrap_required=true`，其首个动作必须是
`workflow_resume`。
