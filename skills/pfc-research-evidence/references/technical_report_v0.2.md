# PFC Research Evidence Skill 技术报告

## 从架构设计稿到代码级基线的重构版

**文档编号：** PFC-SRA-RE-TR
**版本：** V0.2.0（证据基线版；取代 V0.1.0 架构设计稿）
**日期：** 2026-11-27
**组件：** PFC Research Evidence Skill（RE-Skill / PFC-RE）
**状态：** 数据契约 `TESTED`；M1–M6 `NOT_IMPLEMENTED`；真实 PFC 端到端 `NOT_VERIFIED`
**上位约束：**
- 《PFC Scientific Research Agent 四大 Skill 职责边界与共享数据契约规范 V1.0》（PFC-SRA-ARCH-001）
- 《PFC 科研助手目标总体规划》v0.1.0（仅作背景；第一步/第三步不在本轮范围）
**证据基线：** 本工作区 `pfc_re/`、`tests/`、`docs/PR_RE0_*.md`、`docs/PR_RE1_*.md`，以及两个闸门 PR 的测试与性能记录。

---

## 0. 本版修订说明

V0.1.0 是“应然”设计稿。本版按**实际代码与测试结果**重写，核心变化如下：

| 维度 | V0.1.0 | V0.2.0（本版） |
|---|---|---|
| 结论依据 | 规划与推演 | 代码审计 + 29 项契约测试 + 71/178 项闸门测试 + 17 场景性能基准 |
| 能力表述 | 六模块并列描述，易被读成已实现 | 明确区分 `TESTED` / `NOT_IMPLEMENTED` / `NOT_VERIFIED` |
| 技术方案 | 接口“建议”清单 | 已实现参考实现细节 + 待实现模块的接口边界 |
| 性能数据 | 无 | 记录跨 Skill 闸门实测延迟、资源与稳定性；不伪造 RE 自身吞吐 |
| 风险 | 10 项待决策问题 | 已裁定事项 + 未关闭差距（含与 V1.0 规范字段不一致项） |
| 范围 | 单一 RE 视角 | RE 与 Execution / Interaction 授权链的接口一致性 |

**本报告不宣称 RE-Skill 整体完成。** 当前只有 PR-RE-0（审计）和 PR-RE-1（数据契约参考实现）有代码与测试证据。

---

## 1. 执行摘要与核心结论

### 1.1 一句话定位

**RE-Skill 是把“模型运行成功、分析完成”提升为“结论有判据、有来源、有边界、可审查”的科研验证与证据层；它不是执行器、不是分析引擎、不是编排器。**

### 1.2 六条核心结论

1. **职责边界已冻结。** Headless 负责执行与数据生产，Visualization 负责派生计算与可视化，Interaction 负责讨论、决策与编排，RE 负责验证、Evidence 与 Finding。代码级审计确认 Interaction M5 是分层诊断而非证据账本，M6 是分析组织而非计算引擎（PR-RE-0）。
2. **共享数据契约已有可运行参考实现。** `pfc_re/` 实现 13 类核心对象、通用元数据、状态机、错误码、SHA-256 内容哈希、版本历史、幂等写入、审计日志、JSON 原子写与前向迁移入口；29/29 单元测试通过（`docs/PR_RE1_验收记录.md`）。
3. **M1–M6 尚未实现。** 假设管理、模型验证、标定、敏感性、Finding/Evidence、研究反馈目前只有接口设计与数据对象，不具备真实 PFC 验证能力；状态统一为 `NOT_IMPLEMENTED`。
4. **执行授权链已在相邻 Skill 形成运行时闸门。** `pfc-headless` 的正式 Run 必须绑定用户批准授权并在提交前二次校验；`pfc-interaction` 在关键参数缺失时停机等待。二者构成 RE 结论可信的上游前提，但**不是 RE 自己的验证能力**。
5. **性能不是安全边界的阻碍。** 授权闸门纯逻辑 P95 ≤ 0.0082 ms，交互停机路径 P95 ≤ 0.0260 ms；全部 17 个基准场景无异常、输出确定。成本集中在项目落盘（约 49 ms）与 CLI 启动（约 161 ms）。
6. **存在必须关闭的契约差距。** 例如 V1.0 规范定义 `STANDARDIZED` 数据层级，而参考实现枚举值为 `normalized`；Run 状态仍使用通用生命周期枚举而非规范中的 Run 专用状态集。此类差距需在 V1.1 冻结前显式映射或修正，不得靠文档模糊处理。

### 1.3 当前能力状态总表

| 能力 | 状态 | 证据 |
|---|---|---|
| 四 Skill 职责审计与边界冻结 | `TESTED`（文档级） | `docs/PR_RE0_能力审计与边界冻结.md` |
| 13 类核心对象与通用元数据 | `TESTED` | `tests/test_contract.py`，29/29 |
| 状态机、错误码、禁止伪 PASS | `TESTED` | `test_unknown_cannot_become_pass` 等 |
| 版本历史、幂等、审计日志、JSON 往返 | `TESTED` | `LedgerTests` 14 项 |
| M1 Hypothesis / M2 Verification | `NOT_IMPLEMENTED` | 无对应模块 |
| M3 Calibration / M4 Uncertainty | `NOT_IMPLEMENTED` | 无对应模块 |
| M5 Finding / Evidence 生命周期 | `NOT_IMPLEMENTED` | 对象已定义，判定逻辑未实现 |
| M6 Research Feedback | `NOT_IMPLEMENTED` | 对象已定义，推理逻辑未实现 |
| 真实 PFC2D/PFC3D 多轮验证 | `NOT_VERIFIED` | 未接入真实数据 |
| 跨 Skill 授权闸门（Headless / Interaction） | `TESTED`（相邻仓库） | 71/71、178/178 测试 |

---

## 2. 定位、架构位置与职责边界

### 2.1 架构层次对齐

RE-Skill 位于“专业能力层”，通过“共享契约层”读写对象，不直接进入执行依赖层：

```mermaid
flowchart TB
    USER[研究人员] --> IA[Interaction<br/>讨论 / 决策 / 编排]
    IA --> EX[Execution & Data Pipeline<br/>现 Headless]
    IA --> VI[Scientific Visualization]
    IA --> RE[Research Evidence]
    EX --> PFC[PFC2D / PFC3D Console]
    EX --> CORE[Shared Research Contract]
    VI --> CORE
    RE --> CORE
    CORE --> STORE[项目目录 / JSON / 索引]
```

### 2.2 唯一归属规则（与 V1.0 规范第 8 节一致）

| 争议事项 | 唯一责任方 | RE 的参与方式 |
|---|---|---|
| 用户讨论、研究计划、批准 | Interaction | 提供验证需求与证据缺口 |
| 模型版本快照、Run、原始数据采集 | Execution | 只读消费 Run / Dataset 元数据 |
| 派生量与统计计算、图表 | Visualization | 消费 Analysis，提供判据需求 |
| 正式 Hypothesis、Validation、Evidence、Finding | **RE** | 主责 |
| 下一轮实验建议 | **RE** | 生成带判据建议，不直接调度 |
| 模型/数据/结果是否通过验证 | **RE** | 主责裁定，证据不足时 `UNKNOWN` |

**边界红线**：RE 不启动 PFC、不管理 Run 生命周期、不复制通用统计/绘图引擎、不把聊天文本当证据、不把建议自动写成用户已批准的 Decision。

### 2.3 关于 Execution Skill 命名

按 V1.0 规范，对外显示名建议改为 **PFC Execution & Data Pipeline Skill**，仓库名 `pfc-headless` 暂时保留。本报告沿用“Headless（Execution）”并置写法，避免迁移期歧义。

---

## 3. 技术方案总览

### 3.1 技术路线：契约先行、验证后置

1. **先冻结对象与语义**：13 类对象、稳定 ID、来源引用、状态集、错误码、版本语义。
2. **再实现确定性检查**：Schema 校验、引用完整性、哈希一致性、状态机、禁止伪 PASS。
3. **后接入科学判据**：M1–M6 必须消费 Headless 的 Run/Dataset 与 Visualization 的 Analysis，不自建计算引擎。
4. **全程证据诚实**：`IMPLEMENTED` ≠ `TESTED` ≠ `REAL_ENV_VERIFIED`；`NOT_RUN/UNKNOWN/WARNING` 不得转 `PASS`。

### 3.2 分层实现

| 层 | 模块 | 当前状态 |
|---|---|---|
| 枚举与状态 | `pfc_re/enums.py` | 已实现；含 VerificationStatus、Finding/Hypothesis 转移表、E0–E4、能力状态枚举 |
| 错误语义 | `pfc_re/errors.py` | 已实现；12 个稳定错误码 + `ContractError.to_dict()` |
| 对象模型 | `pfc_re/contracts.py` | 已实现；13 类 dataclass + 通用元数据 + SHA-256 封存 |
| 校验 | `pfc_re/validation.py` | 已实现；Schema 必填、引用完整性、状态转换、禁止伪 PASS |
| 账本 | `pfc_re/store.py` | 已实现；内存 + JSON 文件、版本历史、幂等、审计、迁移入口 |
| 科学验证 M1–M6 | 尚未建立 | `NOT_IMPLEMENTED` |
| 跨 Skill 授权链 | 相邻仓库 | Headless / Interaction 闸门 `TESTED` |

### 3.3 与总体规划三步走的关系

本报告只覆盖**第二步中 RE-Skill 的数据契约前置工作**（PR-RE-0/1）。总体规划的第一步（整理三个现有 Skill）与第三步（顶层 Agent）本轮不执行；但相邻仓库的授权闸门 PR 修复了第一步相关的交互/执行旁路，作为 RE 可信性的前置条件单独交付。

---

## 4. 已实现模块的实现细节

### 4.1 对象模型（`contracts.py`）

- 13 类对象：`ResearchProject`、`ResearchQuestion`、`Hypothesis`、`Experiment`、`ModelVersion`、`Run`、`Dataset`、`Analysis`、`Evidence`、`Finding`、`Validation`、`Decision`、`Provenance`。
- 通用字段：`id`（前缀 + UUID 前 12 位）、`project_id`、`schema_version`、`created_at`/`updated_at`（UTC ISO-8601）、`created_by`、`source_refs`、`content_hash`、`status`、`metadata`、`version`。
- `BaseObject.seal()` 在写入时计算 SHA-256；`content_hash` 自身不参与哈希，避免自指。
- 嵌套结构（`FileRef`、`FieldSpec`、`Run.output_files`、`Dataset.fields`、`Analysis.outputs`）通过定制 `to_dict/from_dict` 往返，避免 dataclass 递归污染。
- `object_from_dict()` 按 `object_type` 反序列化未知类型直接报错。

**实现取舍**：使用 Python 标准库 `dataclasses` 而非 Pydantic/JSON Schema 运行时，保持零依赖与可审计性；代价是缺少自动生成的 JSON Schema 文档，需后续补。

### 4.2 校验与状态机（`validation.py` / `enums.py`）

- 按对象类型执行必填检查：如 Hypothesis 必须有 `scope`、可观测量、支持判据与**可证伪判据**；Run 必须有起止时间、终止原因、带 SHA-256 的输出清单；Finding 必须至少引用一项 Evidence 并给出范围与局限。
- 引用完整性：`collect_refs()` 收集所有 `*_ref` / `*_refs` 字段；`model_script_ref` 是文件路径，显式排除在对象 ID 检查之外。
- 三套状态机：通用生命周期、Hypothesis、Finding；拒绝跳步与回退。
- `assert_no_fake_pass()` 禁止 `NOT_RUN / UNKNOWN / WARNING / NOT_APPLICABLE → PASS`；`FAIL → PASS` 未被状态机禁止，但需外部证据，不在本层自动升级。

### 4.3 账本与持久化（`store.py`）

- `add()`：先校验 Schema（可选校验引用），再按 `dedupe_key` 幂等命中，最后检查重复 ID；顺序错误会导致幂等失效，此处已由测试固定。
- `update()`：`expected_version` 乐观锁；历史版本只读保留；状态变化走状态机；验证字段变化走禁止伪 PASS 检查。
- `audit_log` 只追加，外部访问返回副本。
- `save()` 写 `.tmp` 后原子替换；`load()` 逐对象执行 Schema 迁移；迁移要求从版本到目标版本只有唯一注册路径，循环迁移直接报错。
- **限制**：单进程、无文件锁、无事务、无并发写测试。

### 4.4 错误语义（`errors.py`）

12 个稳定错误码：`SCHEMA_VALIDATION_ERROR`、`INVALID_REFERENCE`、`INVALID_TRANSITION`、`DUPLICATE_ID`、`VERSION_CONFLICT`、`NOT_FOUND`、`UNSUPPORTED_SCHEMA_VERSION`、`MIGRATION_REQUIRED`、`MIGRATION_FAILED`、`HASH_MISMATCH`、`IDEMPOTENCY_CONFLICT`、`FAKE_PASS`。跨 Skill 调用应返回机器可读错误，不得只返回自然语言。

---

## 5. 共享数据契约与状态语义

### 5.1 对象关系（必须可追溯）

`ResearchQuestion → Hypothesis → Experiment → ModelVersion → Run → Dataset → Analysis → Validation → Evidence → Finding → Decision → 下一轮 Experiment`

允许任务跳过部分对象，但已产生的对象不得丢失来源关系；`Provenance` 记录生成关系。

### 5.2 与 V1.0 规范的差距登记

以下为**已发现但未关闭**的差距，必须显式管理：

| # | 差距 | 现状 | 影响 | 处置 |
|---|---|---|---|---|
| G1 | Dataset 层级命名 | 规范用 `STANDARDIZED`；代码用 `normalized` | 跨 Skill 字段值不一致 | V1.1 前统一为 `standardized` 或提供兼容别名；本版不静默改写 |
| G2 | Run 状态集 | 规范定义 `CREATED/PREPARING/SUBMITTED/…`；代码用通用 `DRAFT/ACTIVE/FROZEN/…` | 运行状态语义不足 | PR-RE-2 接入真实 Manifest 时补 Run 专用状态枚举 |
| G3 | ResearchQuestion 状态 | 规范为 `OPEN/DISCUSSING/REFINED/…`；代码用通用生命周期 | 讨论深度状态不可表达 | 与 Interaction 对齐后补枚举 |
| G4 | Validation 结果 | 规范用顶层 `status`；代码用 `result` 字段 + 生命周期 `status` | 消费者可能误读 | 文档中固定语义；接口层提供映射 |
| G5 | 请求/响应信封 | 规范定义 `request_id/idempotency_key/…`；代码仅在账本层实现幂等键 | 跨 Skill 调用信封未落地 | PR-RE-2 之前补统一信封适配层 |
| G6 | JSON Schema 产物 | 只有 dataclass 与单元测试 | 外部 Skill 无法按 Schema 自动生成校验 | 后续导出 JSON Schema 文件 |

**原则**：差距不是“文档没写好”，而是契约未冻结；在关闭前，相关结论必须标 `NOT_VERIFIED`，不得用实现现状反推规范已满足。

### 5.3 通用调用语义

- 写操作必须携带稳定对象 ID 与版本语义；重复请求应幂等或明确返回重复风险。
- 跨 Skill 调用传 ID 与 Schema 版本，不传大型数组。
- 失败保留错误上下文与部分产物；未知状态保持 `UNKNOWN` / `RECOVERY_REQUIRED`。
- 高风险动作（改模型、覆盖历史、改冻结判据、高成本批量）必须经 Interaction 的用户授权。

---

## 6. 接口设计与跨 Skill 契约

### 6.1 M1–M6 逻辑接口（待实现）

| 模块 | 接口 | 输入 | 输出 | 状态 |
|---|---|---|---|---|
| M1 | `create_hypothesis` / `define_evidence_requirements` | ResearchQuestion、范围、判据 | Hypothesis、证据需求 | `NOT_IMPLEMENTED` |
| M2 | `verify_model` / `verify_run` | ModelVersion、Run Manifest、Dataset | Verification Report（实现/数值/数据/物理四类分列） | `NOT_IMPLEMENTED` |
| M3 | `register_reference_data` / `evaluate_calibration` / `validate_model` | 参考数据、Visualization 指标 | Calibration / Validation Record | `NOT_IMPLEMENTED` |
| M4 | `design_sensitivity_study` / `evaluate_uncertainty` | 参数范围、重复 Run | Sensitivity / Uncertainty Report | `NOT_IMPLEMENTED` |
| M5 | `create_finding` / `attach_evidence` / `review_evidence` | 各报告与源对象引用 | Finding、Evidence Ledger | `NOT_IMPLEMENTED` |
| M6 | `recommend_next_experiment` / `close_research_cycle` | Finding / Evidence、预算约束 | 带判据的 Decision 建议 | `NOT_IMPLEMENTED` |

### 6.2 执行授权链（已由相邻 Skill 实现，供 RE 消费）

用户确认 → Interaction `FormalRunAuthorization.to_headless_args()` → Headless `run prepare` 写入授权块 → 提交前 `gate_run_record()` 复核 → Run 记录带有 `FORMAL_AUTHORIZED` 或 `UNACCEPTED_TECHNICAL_PILOT`。

**RE 的使用规则**：只有 `FORMAL_AUTHORIZED` 的 Run 可作为正式 Finding 的源对象；Pilot Run 只能用于方法试跑，引用时必须显式限定，不得进入正式证据链。

---

## 7. 验证体系与测试证据

### 7.1 分层验收

| 层 | 内容 | 当前证据 |
|---|---|---|
| T1 Skill 单体 | 契约字段、状态机、错误码 | `tests/test_contract.py` 29/29 |
| T2 数据契约 | 13 对象、引用、版本、哈希 | `LedgerTests` 14 项 |
| T3 工作流集成 | 授权链、跨 Skill 字段映射 | Headless 71/71；Interaction 178/178（相邻仓库） |
| T4 科研验证 | 模型、数据、结论验证算法 | 无（`NOT_IMPLEMENTED`） |
| T5 自主科研闭环 | 多轮实验与 Finding 更新 | 无（`NOT_IMPLEMENTED`） |

### 7.2 RE 契约测试覆盖

- `SchemaTests` 11 项：全对象合法性、ID 前缀、可证伪判据、Run 文件哈希、Dataset 单位与文件引用、Finding 证据引用、Decision 判据、哈希篡改、Schema 版本、未知对象类型、E0–E4。
- `StateMachineTests` 4 项：Finding 正常路径、非法跳步、Hypothesis 状态、禁止伪 PASS（含四种非 PASS 状态）。
- `LedgerTests` 14 项：增删查、重复 ID、幂等、幂等冲突、版本历史与冲突、非法转换、伪 PASS 拦截、引用完整性、Provenance、JSON 往返、迁移、审计日志不可变。

运行命令与结果：

```bash
python -m unittest discover -s tests -v
Ran 29 tests in 0.046s
OK
```

### 7.3 真实环境要求（尚未满足）

按 V1.0 规范 A8 与总体规划 §8，至少需覆盖 PFC2D 单轴压缩、PFC3D 代表性模型、多工况对比、重复试验与负向案例。当前均未执行；历史真实 PFC 记录只能作为引用，不能替代 RE 层验收。

---

## 8. 性能数据与分析

### 8.1 测量范围声明

本轮按用户指定对**两个闸门 Skill**（`pfc-headless` 执行授权闸门、`pfc-interaction` 运行时闸门）做性能检测；RE 契约层只有单元测试耗时记录，**未做独立吞吐基准**。因此本节数据用于说明 RE 所依赖的上游边界性能，不代表 RE-Skill 自身验证算法吞吐。

环境：Python 3.13.14 / Windows 11 / psutil 7.2.2；5 轮采样；`perf_counter` 延迟、`process_time` CPU、`psutil` RSS、`tracemalloc` 峰值分配。原始数据见两个 PR 的 `benchmarks/results.json`。

### 8.2 关键场景汇总

| 场景 | 均值 | P95 | 稳定性 |
|---|---:|---:|---|
| Headless 正式授权解析 | 0.0052 ms | 0.0082 ms | 2000 次，输出确定 |
| Headless Run 记录复核 | 0.0007 ms | 0.0011 ms | 2000 次，输出确定 |
| Headless 历史 Run 拒绝 | 0.0010 ms | 0.0013 ms | 2000 次，输出确定 |
| Headless Run 准备 + 落盘 + 复核 | 48.9550 ms | 55.1328 ms | 200 次，输出确定 |
| Headless CLI 无授权拒绝 | 160.9263 ms | 176.7773 ms | 100 次，输出确定 |
| Interaction 宿主能力探测 L0 / L2 | 0.0011 / 0.0014 ms | 0.0012 / 0.0023 ms | 2500 次/场景，输出确定 |
| Interaction 参数缺失停机 | 0.0180 ms | 0.0260 ms | 1500 次，输出确定 |
| Interaction Native Chat / 结构化投递 | 0.0243 / 0.0332 ms | 0.0255 / 0.0478 ms | 1500 次/场景，输出确定 |
| Interaction 授权生成 + 执行闸门 | 0.0778 ms | 0.1198 ms | 1000 次，输出确定 |
| Interaction 版本变化使授权失效 | 0.0731 ms | 0.0804 ms | 1000 次，输出确定 |

### 8.3 分析与改进建议

1. 安全闸门在关键路径上是微秒级，相对真实仿真可忽略；不应以“性能”为由削弱授权或停机检查。
2. 成本集中在项目落盘与 CLI 启动。批量准备应复用库级 `prepare_project_case()`，并补充文件锁/事务后再评估并发。
3. 跨会话去重与宿主能力缓存是语义改进（避免重复打扰与跨宿主外推），性能收益次要但实现成本低。
4. 需将基准接入 CI 作为回归门槛（纯闸门 P95、确定性、异常数），并补充真实 PFC / 真实宿主 UI 的端到端计时。
5. RE 自身在 M1–M6 实现后必须单独建立基准：大账本规模下的校验、引用遍历、Finding 追溯查询与迁移耗时。

---

## 9. 风险登记与缓解

| ID | 风险 | 等级 | 缓解 / 当前状态 |
|---|---|---|---|
| R1 | 上游 Manifest 缺模型版本、参数快照、种子、环境与文件哈希 | 高 | PR-RE-0 已确认；RE 通过对象补齐；无法补齐时标 `UNKNOWN`/`NOT_VERIFIED` |
| R2 | Visualization 无稳定 Analysis ID、Dataset 引用与算法版本 | 高 | 契约层已有字段，Viz 适配不在本轮；消费前必须包装并记录来源哈希 |
| R3 | 契约字段与 V1.0 规范不一致（G1–G6） | 高 | 本报告显式登记；V1.1 冻结前统一或提供兼容映射 |
| R4 | 把 TESTED 误读为 REAL_ENV_VERIFIED | 高 | 能力状态强制标注；测试与真实验收分列 |
| R5 | 把协议测试通过当成用户交互通过 | 高 | 闸门 PR 已拆分协议/宿主通道/UI/端到端状态；仍需平台层验收 |
| R6 | Pilot Run 被当作正式实验 | 中高 | 状态写入不可变 Run 记录；RE 只接受 `FORMAL_AUTHORIZED` 作正式证据 |
| R7 | 单进程 JSON 账本无并发控制 | 中 | 已知限制；后续评估 SQLite 或文件锁，不锁死选型 |
| R8 | 高影响动作绕过用户批准 | 高 | 授权链闸门已落地；RE 建议必须标 `human_approval_required=True` |
| R9 | 证据不足仍强行 PASS / 过度外推 | 高 | 状态机禁止伪 PASS；Finding 必填 scope / limitations；E0–E4 版本化 |
| R10 | 性能基准未覆盖真实 PFC / 宿主 UI | 中 | 明确测量边界；后续补端到端计时 |

---

## 10. 路线图与 PR 状态

| PR | 内容 | 状态 |
|---|---|---|
| PR-RE-0 | 现状审计与边界冻结 | `TESTED`（文档级），已完成 |
| PR-RE-1 | 统一科研数据契约参考实现 | `TESTED`，29/29，已完成 |
| 闸门 PR（Headless） | 正式 Run 执行授权闸门 | `TESTED`，71/71，可合并 |
| 闸门 PR（Interaction） | 运行时停机与授权闸门 | `TESTED`，178/178，可合并 |
| PR-RE-2 | M1 + M2 假设与模型/数据验证 | `NOT_IMPLEMENTED` |
| PR-RE-3 | M3 标定与独立验证 | `NOT_IMPLEMENTED` |
| PR-RE-4 | M4 敏感性与不确定性 | `NOT_IMPLEMENTED` |
| PR-RE-5 | M5 Finding / Evidence | `NOT_IMPLEMENTED` |
| PR-RE-6 | M6 研究反馈 | `NOT_IMPLEMENTED` |
| PR-RE-7 | 发布验收与真实多轮案例 | `NOT_IMPLEMENTED` |

进入 PR-RE-2 的前置条件：G1–G6 中影响输入映射的项（至少 G1/G2/G4/G5）完成决策或兼容映射；真实 Headless Manifest 样例到位。

---

## 11. 版本与迁移策略

三类版本必须分离：

- Skill 软件版本：`pfc_re.__version__ = 0.1.0-pr1`（参考实现）。
- Schema 版本：`SCHEMA_VERSION = 1.0.0`，`SUPPORTED_SCHEMA_VERSIONS` 当前仅含 1.0.0。
- 对象版本：`version` 字段，每次 `update()` 递增，历史只读保留。

迁移：`register_migration(from, to, fn)` + `migrate_payload()`，加载时逐对象执行；无注册路径抛 `MIGRATION_REQUIRED`，循环或歧义抛 `MIGRATION_FAILED`。旧数据不得因 Skill 升级被静默改写。

---

## 12. 结论

RE-Skill 的价值不在于新增 PFC 命令或图表，而在于把**可追溯的数据契约**转化为**有判据、有反证、有边界的科研证据**。本版报告把“设计目标”与“已验证事实”严格分开：数据契约已通过测试，六模块尚未实现，真实科研闭环尚未验证；跨 Skill 闸门的性能与稳定性已测量，宿主端到端交互仍未通过。

**合并与推进原则**：任何单一 Skill 的局部优化，不得破坏四大 Skill 的职责边界、共享数据语义与科研证据链；任何能力状态的升级都必须有代码或测试证据。

---

## 附录 A：证据索引

| 证据 | 位置 |
|---|---|
| 职责边界与 V1.0 规范 | `PFC_Scientific_Research_Agent_四大Skill职责边界与共享数据契约规范_V1.0.md` |
| 总体规划 | `PFC_科研助手目标总体规划.md` |
| 能力审计 | `docs/PR_RE0_能力审计与边界冻结.md` |
| 契约验收 | `docs/PR_RE1_验收记录.md` |
| 契约代码 | `pfc_re/*.py` |
| 契约测试 | `tests/test_contract.py` |
| Headless 闸门 PR | `_pr_work/pfc-headless-gate/docs/PR_EXECUTION_AUTHORIZATION_GATE.md` |
| Interaction 闸门 PR | `_pr_work/pfc-interaction-gate/docs/PR_RUNTIME_GATE_CHANGELOG.md` |
| 性能原始数据 | 两个闸门仓库 `benchmarks/results.json` |

## 附录 B：状态用语

`IMPLEMENTED` 代码已实现 / `TESTED` 自动化测试通过 / `REAL_ENV_VERIFIED` 真实 PFC 环境验证 / `NOT_VERIFIED` 尚未验证 / `NOT_IMPLEMENTED` 尚未实现 / `DEPRECATED` 已废弃。`TESTED` 不得自动升级为 `REAL_ENV_VERIFIED`。
