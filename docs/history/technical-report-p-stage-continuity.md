# PFC Scientific Research Agent P 阶段连续性修复技术报告

**文档状态：** 已实施（代码、迁移与自动测试层）
**日期：** 2026-12-04
**适用基线：** GitHub `main` 1.2.5（`e1d17a8`）及当前工作区已有补丁
**实施版本：** 1.2.6
**范围：** P1 实验规划 → P2 参数设计与标定 → P3 仿真执行 → P4 分析与证据审查的阶段连续性、正式操作强制入口、状态转换、验证、回执、迁移和验收
**不包含：** 放宽科研决策权、合并科研批准与执行授权、把技术 PASS 升级为科学验证

> 实施说明：本报告的 Patch A–E 已落到 1.2.6。验证证据见
> `docs/history/implementation-p-stage-continuity-1.2.6.md`。自动测试不能替代真实 PFC Run、
> 真实宿主会话或科学验证，相关状态仍保持 `NOT_VERIFIED`。

---

## 0. 结论与实施原则

### 0.1 结论

P→P 断点不是单纯的提示词问题，也不是继续增加 Hook 提示就能解决的问题。根因是控制面没有形成单一闭环：

1. Hook 只能观察对话生命周期，无法知道 Run、Dataset、Analysis 和 Evidence 是否真实完成；
2. MCP Gateway 是动作入口，但并非所有正式动作都在 Gateway 中强制检查阶段、决策和凭据；
3. 技术动作完成后，部分状态由 Agent 再次调用工具推进，未做到“成功动作天然产生验证回执与下一状态”；
4. 执行授权可以绑定模型、参数和 Run 配置，但当前没有把 Workflow 状态快照、转换回执和凭据执行时校验连成一条不可拆分的事务；
5. Hook 在 Stop 时才发现状态不一致，此时用户已经经历了额外的追问或已经完成了未入账操作。

因此，正确边界是：

```text
IT 决策与阶段选择
       |
       v
Gateway 强制前置检查与受控执行
       |
       v
Verification Service 重读产物并生成可信断言
       |
       v
WorkflowStore 原子提交状态转换和转换回执
       |
       v
Hook 只检查一致性、残留回执与越级产物
```

### 0.2 六条不可破坏的约束

1. **Gateway 是正式操作唯一入口。** 正式 PFC 执行、覆盖、中断、恢复、冻结和正式图件不得从 Agent 侧绕过 Gateway。
2. **Verification Service 是可信断言唯一生产者。** 调用方只提交工件位置，不能提交 `PASS`、验证器名称或由 Agent 生成的验证报告。
3. **WorkflowStore 是状态唯一写入者。** 状态转换必须原子提交，并产生可重放、可幂等的转换回执。
4. **Hook 不是业务状态机。** Hook 只读取签名状态并阻断不一致，不制造状态、不执行验证器、不替用户决策。
5. **科研决策、授权意向和操作许可分离。** “进入下一阶段”“批准参数方案”“希望执行”“确认执行范围”不是同一个状态。
6. **技术验证不等于科学验证。** `run_status=PASS`、`data_verification=PASS` 等只能证明技术链和工件完整性，科学状态继续保留 `NOT_VERIFIED`。

---

## 1. 方面一：控制面分层与正式操作强制入口

### 1.1 当前实现与剩余缺口

当前仓库已经存在一批可用基础，但尚未完成统一接线：

| 能力 | 当前实现 | 状态判断 | 剩余问题 |
|---|---|---|---|
| 技术验证 | `scripts/pfc_plugin/verification_service.py` | 已存在，拒绝调用方提交 PASS | 需扩展 P1/P2 对象验证、转换回执和 report-scope 自动接线 |
| 可信断言 | `WorkflowStore.set_verified_assertion()` | 已有报告哈希和对象绑定校验 | 断言与状态转换仍不是单一事务回执 |
| Gateway 验证入口 | `workflow_verify` | 已按 `run_data`、`analysis`、`evidence`、`report_scope` 分派 | 仍需与用户回答后的自动动作统一连接 |
| HL 完成自动验证 | `hl_finalize_run` | 已要求 `SIMULATION_READY`，成功后调用 `verify_run_data` | prepare/execute/interrupt 仍需统一阶段预检 |
| SV 完成自动验证 | `sv_analyze` | 已要求 `DATA_READY`，成功后调用 `verify_analysis` | 需保证失败不会留下“已执行未入账”状态 |
| RE 完成自动验证 | `re_register` | 已要求 `ANALYSIS_READY`，成功后调用 `verify_evidence` | 结论范围确认后的自动推进仍需补齐 |
| 执行凭据签发 | `scripts/issue_execution_credential.py` | 已检查 `SIMULATION_READY`、签名账本和对象哈希 | 尚未绑定 Workflow 快照与阶段转换回执 |
| 执行时凭据校验 | `execution_authorization.py` | 已校验签名、账本当前状态、哈希、nonce | 尚未在执行瞬间重新读取 Workflow 当前状态 |
| P1/P2 状态推进 | `workflow_advance` | 已校验必需主题和 `state_machine.json` 对象 | 仍是可由 Agent 直接发起的“裸推进”，没有阶段入口预检回执 |
| Hook | `hooks/stop_guard.py` | 已检查部分未核验 Run/Analysis 和阶段显示一致性 | 还不是完整的残留回执、下游越级和事务一致性审计 |

GitHub `main` 的 1.2.5 最新提交仅处理 PFC3D 墙体拓扑 fail-closed，未实现本报告的连续性改造。

### 1.2 唯一权威矩阵

| 层 | 唯一职责 | 可以写什么 | 不得做什么 |
|---|---|---|---|
| IT / Interaction | 组织讨论、记录用户决策、组织阶段说明 | 决策账本、授权意向、阶段计划 | 直接执行 PFC、直接写技术 PASS、直接跳过 Gateway |
| Gateway | 正式动作前置检查、能力分派、动作回执 | 操作记录、调用结果、待验证回执 | 接受 Agent 自报 PASS、替代用户决策 |
| Verification Service | 重读工件并产生确定性验证结果 | 签名验证报告、可信断言 | 调度工具、向用户提问、产生科学结论 |
| WorkflowStore | 校验状态转换并原子提交 | 当前状态、对象绑定、可信断言、转换回执、审计链 | 执行工具、修改验证结果 |
| HL | PFC 实例和 Run 生命周期 | Run 状态、运行事件、原始数据、标准交付 | 科学归因、正式账本裁定、用户授权 |
| SV | 派生量、统计、图表 | Analysis、Viewer、Figure 产物 | 把分析结果提升为 Finding |
| RE | 正式科研对象与证据裁定 | CalibrationRecord 登记、Evidence、Finding、结论边界 | 控制 PFC、绕过 IT |
| Hook | 对话层一致性兜底 | 阻断原因、状态注入、补录要求 | 制造阶段状态、执行验证、替代 Gateway |

### 1.3 Gateway 的统一前置检查中间件

所有正式操作在进入具体能力前，必须经过同一个函数，不允许每个工具自行拼装部分检查。

建议在 `scripts/pfc_gateway.py` 增加内部方法：

```python
def _guarded_formal_operation(
    self,
    args: dict[str, Any],
    *,
    operation: str,
    expected_states: set[str],
    required_objects: tuple[str, ...] = (),
    required_topics: tuple[str, ...] = (),
    credential_required: bool = True,
) -> dict[str, Any] | None:
    """返回阻断结果；None 表示允许进入实际能力。"""
```

执行顺序固定如下：

1. 加载签名 `WorkflowStore`；
2. 检查项目、实验、对象和当前状态；
3. 检查必需对象及哈希；
4. 检查签名决策账本和必需主题；
5. 若为正式执行，检查授权凭据的工作流快照、nonce 和作用域；
6. 写入 `operation_receipt` 的 `STARTED` 记录；
7. 调用受控能力；
8. 写入 `operation_receipt` 的 `SUCCEEDED/FAILED/PARTIAL` 结果；
9. 若动作产生可验证工件，直接调用 `VerificationService`；
10. 由 `WorkflowStore` 原子推进目标状态；
11. 将验证结果、新状态和下一阶段入口计划一起返回。

统一错误码至少包括：

```text
WORKFLOW_STAGE_INVALID
WORKFLOW_STAGE_NOT_READY
WORKFLOW_OBJECT_MISSING
WORKFLOW_OBJECT_STALE
WORKFLOW_DECISIONS_INCOMPLETE
WORKFLOW_ENTRY_PRECHECK_REQUIRED
EXECUTION_CREDENTIAL_REQUIRED
EXECUTION_CREDENTIAL_STALE
EXECUTION_STAGE_MISMATCH
EXECUTION_OPERATION_OUT_OF_SCOPE
VERIFICATION_INPUT_MISSING
VERIFICATION_FAILED
TRANSITION_RECEIPT_CONFLICT
```

### 1.4 正式操作必须全部经 Gateway

第一阶段至少覆盖以下入口：

| 能力 | Gateway 工具 | 预期状态 | 授权要求 |
|---|---|---|---|
| HL prepare | `hl_prepare_run` | `SIMULATION_READY` | 必需 |
| HL execute | `hl_execute_run` | `SIMULATION_READY` | 必需 |
| HL finalize | `hl_finalize_run` | `SIMULATION_READY` | 必需 |
| HL interrupt | `hl_interrupt_run` | `SIMULATION_READY`/`RECOVERY_REQUIRED` | 必需 |
| SV analyze | `sv_analyze` | `DATA_READY` | 分析范围决策 |
| RE register | `re_register` | `ANALYSIS_READY` | 无执行授权，但必须有技术对象 |
| Report scope | `workflow_verify(kind=report_scope)` | `EVIDENCE_REVIEW` | 结论范围决策 |

设计约束：

- `hl_prepare_run`、`hl_execute_run` 和 `hl_interrupt_run` 不能只在底层凭据中检查；Gateway 必须在开始动作前返回明确阻断结果。
- 底层 HL 仍保留凭据校验，形成纵深防御。
- 正式操作回执必须包含 `operation_id`、输入对象哈希、输出工件引用和 `verification_status`。
- 部分成功必须返回 `PARTIAL`，不得折算为 `PASS`。

### 1.5 反绕过策略

“不要绕过网关”不能只写成 Skill 文本。需要多层约束：

1. 插件向 Agent 只注册 Gateway 工具，不注册 raw `itasca_*` MCP 工具；
2. 执行凭据绑定 Workflow 状态快照和对象哈希；
3. HL 执行时重新读取 Workflow，状态变化或哈希变化立即拒绝；
4. 正式 HL CLI 必须携带凭据；
5. 对支持 PreToolUse 的宿主，拒绝 Agent 直接调用 raw PFC 工具；
6. 对不支持完整 Hook 的宿主，仍由 Gateway 和 HL 校验保证 fail closed；
7. 本地 shell 脚本属于宿主机安全边界，若要求更强隔离，需额外使用 OS 级执行白名单或容器，不应虚称 Hook 能完全阻止。

---

## 2. 方面二：状态机事务化与 P1→P4 自动接线

### 2.1 canonical state 与用户可见 P 阶段的映射

当前 `workflow/state_machine.json` 的状态不是 P1/P2/P3/P4 本身，而是技术就绪状态。必须保持一个显示映射，禁止 Hook、Skill 和 Gateway 各自推断。

建议继续由 `scripts/pfc_plugin/stage_policy.py::display_stage()` 作为唯一映射：

| canonical state | 用户可见阶段 | 含义 |
|---|---|---|
| `PROJECT_READY` | P1 | 项目边界已建立，开始研究规划 |
| `RESEARCH_PLANNING` | P1 | P1 方案形成与 RE 审查 |
| `CALIBRATION_READY` | P2 | 参数、标定计划和判据已准备 |
| `SIMULATION_READY` | P3 | 模型、参数、Run 配置和执行准备已完成 |
| `DATA_READY` | P4 | 正式 Run 数据已完成验证 |
| `ANALYSIS_READY` | P4 | SV 分析源完整性已验证 |
| `EVIDENCE_REVIEW` | P4 | RE 技术证据审查已完成 |
| `REPORT_READY` | P4 | 结论范围已确认，报告可生成 |

### 2.2 阶段入口必须先预检，不再询问“是否进入 Pn”

阶段边界采用“自动推进到下一个真实决策点”的原则：

- 若上一阶段完成且下一阶段没有实质用户决策，自动进入并汇报，不单独提问；
- 若下一阶段存在科学决策或授权，只询问该具体事项；
- 不再使用“是否进入 P2”“是否进入 P3”这类没有决策内容的泛化问题。

在 `stage_policy.py` 增加确定性入口计划：

```python
def build_stage_entry_plan(
    current_state: str,
    target_state: str,
    workflow: dict[str, Any],
    decisions: list[dict[str, Any]],
) -> dict[str, Any]:
    ...
```

返回结构建议：

```json
{
  "status": "READY",
  "from_state": "RESEARCH_PLANNING",
  "target_state": "CALIBRATION_READY",
  "display_stage": "P2",
  "automatic_actions": [
    "加载已批准的实验方案",
    "进入 P2 参数设计",
    "准备 CV 可辨识性诊断"
  ],
  "required_user_decisions": [],
  "missing_objects": [],
  "missing_topics": [],
  "missing_receipts": [],
  "authorization_required": false,
  "next_tool_calls": [
    "cv_calibrate"
  ],
  "idempotency_key": "P1->P2:project:context-version"
}
```

若 `status` 为 `BLOCKED` 或 `NEEDS_USER`：

- `BLOCKED` 只列不可推断的缺失对象或回执，并自动完成可自动完成的绑定；
- `NEEDS_USER` 只列一个最窄的实质待决事项；
- 前端和 Chat 都展示同一份入口计划，不允许 Hook 另造一套文案。

`workflow_status` 应直接返回当前阶段的入口计划；`workflow_advance` 必须在内部再次计算，不能信任调用方传入的缺失项或 `ready=true`。

### 2.3 WorkflowStore 的原子转换协议

当前 `WorkflowStore.advance()` 已做签名、对象和断言校验，并原子写入状态文件。下一步应把它升级成完整转换事务：

```text
load signed record
  -> check expected_record_version
  -> validate transition rule
  -> validate input object hashes
  -> validate trusted assertions and reports
  -> validate decision and authorization references
  -> construct transition receipt
  -> append receipt to signed record history
  -> update state
  -> atomically replace record
  -> append best-effort external audit mirror
```

建议接口：

```python
def preflight_transition(
    self,
    target_state: str,
    *,
    expected_version: int,
) -> dict[str, Any]:
    ...

def commit_transition(
    self,
    target_state: str,
    *,
    expected_version: int,
    trigger_receipts: list[str],
    decision_refs: list[str] = (),
    authorization_refs: list[str] = (),
    idempotency_key: str,
) -> dict[str, Any]:
    ...
```

核心约束：

1. `expected_version` 防止并发覆盖；
2. `idempotency_key` 保证同一验证回执重放不重复推进；
3. 同一幂等键、同一输入哈希、同一目标状态返回原回执；
4. 同一幂等键但输入或目标不同返回 `TRANSITION_RECEIPT_CONFLICT`；
5. 状态记录中的签名历史是权威事务日志，外部 JSONL 只是可读镜像；
6. 外部审计写入失败不能被当作状态提交失败，但必须记录镜像告警，后续重放补齐；
7. 不能只写 `state`，还必须写“谁触发、依据什么、输入哈希是什么、验证器是什么”。

### 2.4 转换表

| 当前状态 | 转换条件 | 验证器 | 可信断言 | 目标状态 |
|---|---|---|---|---|
| `PROJECT_READY` | `research_question`、`hypothesis`、`evidence_requirements` 完整 | P1 对象契约验证 | 对象存在、ID 可解析、内容哈希一致 | `RESEARCH_PLANNING` |
| `RESEARCH_PLANNING` | P1 定稿、P2 参数计划与用户批准 | P1/P2 readiness + 决策账本 | `p1_design_finalized`、`p2_plan_approved` | `CALIBRATION_READY` |
| `CALIBRATION_READY` | `model`、`parameter_set`、`run_config` 完整且哈希一致 | 版本与绑定验证 | `execution_bundle_verified` | `SIMULATION_READY` |
| `SIMULATION_READY` | 正式 Run 完成、交付验证、来源为正式授权 Run | `verify_run_data` | `run_status=completed`、`data_verification=PASS` | `DATA_READY` |
| `DATA_READY` | SV Analysis 与其来源契约完整 | `verify_analysis` | `source_integrity=PASS` | `ANALYSIS_READY` |
| `ANALYSIS_READY` | CV 结果、RE 技术账本和 Evidence 引用完整 | `verify_evidence` | `evidence_integrity=PASS` | `EVIDENCE_REVIEW` |
| `EVIDENCE_REVIEW` | 用户确认结论范围 | `verify_report_scope` | `claim_scope=TECHNICAL_SAME_SOURCE_CHAIN_ONLY` | `REPORT_READY` |

P1/P2 中出现的科学判断仍由用户完成；上面的“自动”只表示系统自动执行对象检查、签名校验和状态提交，不自动生成用户决定。

### 2.5 各阶段接线

#### P1：研究规划

```text
PROJECT_READY
  -> Gateway 检查研究问题/假设/证据要求对象
  -> RE 提供对象引用
  -> WorkflowStore 原子进入 RESEARCH_PLANNING
  -> IT 直接汇报 P1 开始，不询问“是否进入 P1”
```

P1 收尾：

```text
P1 方案定稿
  -> RE 设计一致性回执
  -> 检查 P1/P2 readiness
  -> 若 P2 无未决科学问题：自动提交 RESEARCH_PLANNING -> CALIBRATION_READY
  -> 直接汇报 P2 的首个动作
```

若存在参数目标、可辨识性或接受标准争议，只询问该争议，不额外询问是否进入 P2。

#### P2：参数设计与标定

```text
CALIBRATION_READY
  -> CV 可辨识性诊断
  -> CV 参数协商
  -> 用户批准参数方案和接受标准
  -> 绑定 model / parameter_set / run_config
  -> 计算版本与哈希
  -> WorkflowStore 提交 CALIBRATION_READY -> SIMULATION_READY
```

注意：

- 参数方案批准不等于执行授权；
- `SIMULATION_READY` 表示“具备发起授权的技术准备”，不表示已经允许运行；
- 若进入 P3 需要用户选择启动路径或实验维度，应在 `CALIBRATION_READY -> SIMULATION_READY` 预检中处理，不先问一个空洞的“是否进入 P3”。

#### P3：正式 Run

```text
CALIBRATION_READY -> SIMULATION_READY
  -> Gateway 生成精确执行包：
       project / experiment / model / parameter / run-config / output / scope
  -> 检查所有绑定和哈希
  -> 展示一次准确的执行确认卡
  -> 用户确认 operation permit
  -> 签发短时 execution credential
  -> Gateway 再次检查 Workflow + credential
  -> HL prepare / execute
  -> HL finalize
  -> VerificationService.verify_run_data
  -> WorkflowStore 提交 SIMULATION_READY -> DATA_READY
  -> IT 汇报 P4 已进入数据验证/分析准备
```

如果用户在 P2 结束时就表达“进入 P3 并授权”，应记录为 `AUTHORIZATION_INTENT`，但不能据此直接签发 permit。只有精确 Run 范围、版本、哈希和输出路径全部完成预检后，才展示最终授权确认。

#### P4：分析、证据与报告

```text
DATA_READY
  -> 自动进入 P4 分析准备
  -> 用户批准分析范围/绘图范围（如存在实质选择）
  -> SV analyze
  -> verify_analysis
  -> ANALYSIS_READY
  -> RE technical review
  -> verify_evidence
  -> EVIDENCE_REVIEW
  -> 用户确认结论范围
  -> verify_report_scope
  -> REPORT_READY
```

用户已经确认分析范围时，不得在 SV 完成后再问一次“是否进入分析”。P4 的下一问题只能来自真实未决事项，例如图件范围、结论边界或数据限制。

### 2.6 决策类型必须细分

当前容易把“进入下一阶段”“批准科研方案”“执行授权”混成一个回答。建议在决策账本中显式记录：

| `decision_kind` | 含义 | 是否可触发执行 |
|---|---|---|
| `STAGE_CONTINUATION` | 用户明确要求暂定推进或接受阶段边界 | 否 |
| `SCIENTIFIC_APPROVAL` | 用户批准研究方案、参数方案、接受标准或结论范围 | 否 |
| `AUTHORIZATION_INTENT` | 用户表示愿意在未来执行，但精确对象尚未绑定 | 否 |
| `OPERATION_PERMIT` | 用户明确许可已列出对象、版本、范围和有效期的操作 | 是 |
| `RECOVERY_CONDITION` | 用户确认异常恢复条件和参数/模型变更状态 | 否 |
| `RECOVERY_PERMIT` | 用户单独许可恢复运行的具体操作 | 是 |

建议将 `AUTHORIZATION_INTENT` 与 `OPERATION_PERMIT` 分离。这样可以承接用户“进入 P3 并授权”的自然表达，同时不会把它洗成没有绑定范围的正式执行许可。

### 2.7 执行凭据与执行时复核

执行凭据除当前已有字段外，必须增加：

```json
{
  "workflow": {
    "state": "SIMULATION_READY",
    "record_path": "...",
    "record_version": 17,
    "record_sha256": "...",
    "transition_receipt_id": "...",
    "transition_receipt_sha256": "..."
  },
  "authorization": {
    "operation": "run.execute",
    "target": "...",
    "scope": "..."
  },
  "nonce": "...",
  "expires_utc": "..."
}
```

执行前由 HL 复核：

1. 重新读取 Workflow；
2. 当前状态仍为 `SIMULATION_READY`；
3. Workflow 记录哈希与凭据快照一致；
4. 对应 transition receipt 仍有效；
5. 模型、参数和 Run 配置哈希未变化；
6. 决策账本、操作许可和 context version 未变化；
7. nonce 未消费；
8. 授权范围覆盖当前 operation。

任一项变化都返回 `EXECUTION_CREDENTIAL_STALE` 或更具体错误，不得回退到“重新尝试即可”。

### 2.8 Workflow 转换回执

建议在签名 Workflow 记录中增加：

```json
{
  "transition_receipts": {
    "tr-...": {
      "transition_id": "tr-...",
      "idempotency_key": "SIMULATION_READY->DATA_READY:run-123:manifest-sha",
      "from_state": "SIMULATION_READY",
      "to_state": "DATA_READY",
      "expected_record_version": 21,
      "trigger_receipts": ["op-finalize-..."],
      "input_objects": [
        {"type": "simulation_run", "ref": "...", "sha256": "..."},
        {"type": "dataset", "ref": "...", "sha256": "..."}
      ],
      "validators": [
        {"id": "hl.run_data.verify", "version": "1.0.0"}
      ],
      "trusted_assertions": {
        "run_status": "completed",
        "data_verification": "PASS"
      },
      "decision_refs": [],
      "authorization_refs": ["auth-..."],
      "scientific_status": "NOT_VERIFIED",
      "created_utc": "..."
    }
  }
}
```

转换回执是审计、重放、幂等和 Hook 一致性检查的共同依据。

### 2.9 异常、恢复和回退

- L3 安全异常仍由 HL 按预设条件立即停止，不等待用户；
- 恢复条件确认是科学决策；
- 恢复运行许可是独立的 operation permit；
- 参数或模型变化会使旧 Workflow 转换、旧标定和旧授权失效；
- P3→P2/P1 回退必须创建带证据的 rollback transition receipt；
- 旧授权必须标记为 `INVALIDATED`，不能继续复用；
- 回退后重新进入时只重做受影响对象，不推翻未受影响工作。

---

## 3. 方面三：工程实施、迁移与验收

### 3.1 文件级改造清单

| 优先级 | 文件 | 改造内容 |
|---|---|---|
| P0 | `workflow/state_machine.json` | 为转换增加 validator、required receipts、idempotency policy、phase 映射 |
| P0 | `scripts/pfc_plugin/stage_policy.py` | 新增统一 `build_stage_entry_plan()`、`preflight_transition()`、唯一 display-stage 映射 |
| P0 | `scripts/pfc_plugin/runtime.py` | 增加 expected version、transition receipt、幂等重放、单事务状态提交 |
| P0 | `scripts/pfc_gateway.py` | 统一 `_guarded_formal_operation()`；给 HL prepare/execute/interrupt 增加阶段检查；返回阶段入口计划 |
| P0 | `scripts/pfc_plugin/verification_service.py` | 保留现实现，补充 P1/P2 对象验证；所有验证返回 transition receipt 引用 |
| P0 | `scripts/issue_execution_credential.py` | 凭据绑定 Workflow 状态、record hash 和 transition receipt |
| P0 | `skills/pfc-headless/scripts/pfc_headless/execution_authorization.py` | 执行时重新读取 Workflow，验证快照和转换回执 |
| P1 | `scripts/pfc_plugin/decision_ledger.py` | 增加 `decision_kind`、`authorization_intent`、`supersedes` 和 follow-up verification hook |
| P1 | `hooks/stop_guard.py` | 只做状态失配、下游越级、未消费回执、bridge 未收尾四项兜底 |
| P1 | `hooks/session_start.py` / `hooks/prompt_gate.py` | 注入真实阶段、下一动作、未完成回执；禁止用提示替代 Gateway |
| P1 | `scripts/modules/question_cards.py` | 不再生成泛化“是否进入 Pn”卡片；P3 授权卡只在精确绑定完成后生成 |
| P1 | `tests/test_gateway_security.py` 等 | 增加连续性、授权意图、阶段预检和自动推进测试 |
| P2 | `README.md` / `SKILL.md` / 规范 01/03/04/05/06 | 更新为“自动到决策点、Hook 只兜底”的可执行描述 |

### 3.2 推荐的补丁顺序

#### Patch A：事务底座

1. `StageEntryPlan`；
2. `preflight_transition()`；
3. `commit_transition()`；
4. Workflow 记录版本和 transition receipt；
5. 单元测试覆盖幂等、并发冲突、失败原子性。

#### Patch B：正式操作强制入口

1. Gateway 统一前置中间件；
2. HL prepare/execute/finalize/interrupt 全部接入；
3. 授权凭据绑定 Workflow 快照；
4. HL 执行时再次校验；
5. 负向测试验证任何裸调用均被拒绝。

#### Patch C：自动推进与决策分类

1. P1/P2 status 返回入口计划；
2. P2 完成自动进入 `SIMULATION_READY` 准备；
3. 精确授权卡在绑定完成后生成；
4. P3 finalize 自动 `DATA_READY`；
5. SV/RE 自动 `ANALYSIS_READY`/`EVIDENCE_REVIEW`；
6. P4 结论回答触发 `verify_report_scope`。

#### Patch D：Hook 收口

1. 移除所有“靠 Hook 提醒推进阶段”的逻辑；
2. 保留 canonical/display 一致性；
3. 增加下游产物越级检查；
4. 增加未消费 `operation_receipt` / `verification_pending` 检查；
5. 保留 bridge cleanup。

#### Patch E：迁移与发布

1. manifest 与安装副本重建；
2. 旧 Workflow 签名记录迁移；
3. 旧 decision ledger 迁移；
4. 安装态 doctor；
5. P1→P4 回归报告。

### 3.3 向后兼容与迁移

Workflow schema 建议从 `1.0.0` 升到 `1.1.0`：

- 新字段可缺省；
- 旧记录首次读取时不自动填 PASS；
- 迁移时对现有对象重新计算哈希；
- 旧记录没有 transition receipt 的，标记 `TRANSITION_HISTORY_UNVERIFIED`；
- 只有重新验证成功后才能建立新 receipt；
- 不把旧状态直接视为已完成。

Decision ledger 迁移：

- 旧 `CONFIRMED` 记录保留原状态；
- 若无法判断是科学批准还是操作许可，增加 `decision_kind=LEGACY_UNCLASSIFIED`；
- legacy 记录不能签发新执行凭据；
- 用户需在新的精确授权卡上重新确认，不能静默升级。

### 3.4 测试矩阵

#### A. WorkflowStore 单元测试

- 不允许跳过中间状态；
- 缺少对象时拒绝转换；
- 哈希变化时拒绝转换；
- `expected_version` 过期时返回冲突；
- 相同 idempotency key 重放返回原 receipt；
- 相同 key、不同输入时返回 conflict；
- 验证器失败不改变状态；
- 状态文件写入失败不产生半完成 receipt；
- 外部审计镜像失败时权威签名记录仍可恢复；
- rollback 使旧授权失效但保留审计链。

#### B. Gateway 测试

- `hl_prepare_run` 在 `CALIBRATION_READY` 下拒绝；
- `hl_execute_run` 缺授权拒绝；
- `hl_interrupt_run` 越阶段拒绝；
- `workflow_advance` 对 `WORKFLOW_DECISIONS_INCOMPLETE` 返回完整 missing topic；
- `workflow_status` 返回阶段入口计划；
- 自动推进失败返回 `POST_ACTION_VERIFICATION_FAILED`，不得返回 PASS；
- 正式操作成功返回 operation receipt 和新 workflow state。

#### C. P1/P2 连续性测试

- P1 完成且无新决策时，不生成“是否进入 P2”问题；
- P1 有真实争议时，只生成该争议卡；
- P2 用户批准后，不重复询问“进入 P3”；
- P2 执行包不完整时，只列具体缺失项，不生成 A/B/C 伪选择；
- 用户已回答“进入 P3”后，后续只生成一次精确授权卡；
- 已确认主题不会在两个通道重复。

#### D. HL/SV/RE E2E

- `SIMULATION_READY` 后 prepare/execute/finalize 全链；
- finalize 后自动 `DATA_READY`；
- DATA_READY 前禁止 SV analyze；
- SV 完成后自动 `ANALYSIS_READY`；
- ANALYSIS_READY 前禁止 RE register；
- RE 完成后自动 `EVIDENCE_REVIEW`；
- report scope 确认后自动 `REPORT_READY`；
- 任一步失败保留前态和失败 receipt；
- 重启会话后不重复已确认事项；
- 断点恢复不产生重复授权。

#### E. 反绕过测试

- 无 Gateway 调用 HL formal operation 被拒绝；
- raw `itasca_*` 不在 Agent 工具清单；
- 伪造 credential 被拒绝；
- 过期 credential 被拒绝；
- nonce 重放被拒绝；
- Workflow 在签发后被改变时 credential 失效；
- model/parameter/run-config 哈希变化时 credential 失效。

#### F. Hook 测试

- canonical/display 阶段不一致时阻断；
- P1/P2 已经存在 Run/Dataset/Analysis 时阻断；
- `verification_pending` 未处理时阻断；
- 仅在 `WAITING_FOR_USER` 且存在真实事项时阻断；
- 已确认事项、无实质问题时不阻断；
- Hook 自身不执行 PFC、不写 PASS。

### 3.5 验收指标

| 指标 | 目标 |
|---|---|
| 正式操作经过 Gateway 覆盖率 | 100% |
| 状态转换带签名 transition receipt 比例 | 100% |
| 可信断言由 Verification Service 产生比例 | 100% |
| P1/P2/P3/P4 泛化“是否继续/是否进入”问题 | 0 |
| 已确认事项重复提问 | 0 |
| 状态转换后的 Hook 状态失配 | 0 |
| 未验证 Run 导致的 `DATA_READY` | 0 |
| 未核验 Analysis 导致的 `ANALYSIS_READY` | 0 |
| 凭据阶段/哈希失效仍执行 | 0 |
| 科学状态被技术 PASS 洗白 | 0 |

### 3.6 风险与控制

| 风险 | 控制 |
|---|---|
| 自动推进掩盖缺失用户决策 | 只有 `StageEntryPlan.required_user_decisions=[]` 才能自动推进 |
| Gateway 与 Hook 各自定义阶段 | `stage_policy.display_stage()` 作为唯一映射 |
| 旧调用方绕过新预检 | `workflow_advance` 默认 fail closed；提供显式迁移命令 |
| 验证服务被伪造报告绕过 | 只接受工件路径，重读并计算哈希；报告由服务签名 |
| 执行时使用旧凭据 | 凭据绑定 Workflow record hash、transition receipt 和有效期 |
| 自动重试造成重复执行 | operation idempotency key + nonce + per-operation receipt |
| 失败回滚破坏已成功动作 | 状态失败不回滚已经落盘的科学工件；标记 `EXECUTED_UNRECORDED` 并阻断后续 |
| 科学结论被越级 | `scientific_status=NOT_VERIFIED` 固定存在于验证报告，不能由 technical PASS 修改 |

### 3.7 交付物定义

本问题完成的判定不是“系统提示更连贯”，而是以下事项同时成立：

1. 阶段入口有可审计 StageEntryPlan；
2. 正式操作无 Gateway 前置检查即拒绝；
3. HL/SV/RE 成功动作自动产生验证回执并推进状态；
4. Workflow 转换是签名、幂等、可重放事务；
5. 执行凭据绑定 Workflow 快照并在执行时复核；
6. Hook 只做一致性兜底，关闭前能发现残留未核验操作；
7. P1→P2、P2→P3、P3→P4 无泛化阶段追问和重复授权；
8. 全套负向测试、E2E 测试、安装态 doctor 和 manifest 校验通过。

只有满足以上条件，才能把“P→P 断点已解决”作为可验证结论，而不是仅凭对话文本或 Hook 行为判断。
