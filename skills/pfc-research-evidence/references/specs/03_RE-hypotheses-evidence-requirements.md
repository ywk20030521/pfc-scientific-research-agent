# RE-03 — RE 研究假设与证据需求强制规范 6.0
> 版本 6.0（与 PFC 生态 6.0 对齐，结构承袭 V1.0）；编号与交叉引用不变。


**规范编号：** RE-03（对应模块 M1：Research Hypothesis & Evidence Requirements）
**规范级别：** 强制
**适用对象：** `ResearchQuestion`、`Hypothesis`、证据需求清单及其生命周期
**关联规范：** RE-01（架构）、RE-02（对象契约）、RE-04（假设验证）、RE-07（证据裁定）、RE-08（反馈）、`RE_BOUNDARIES.md`
**上位约束：** `00_PFC-RE-spec-index.md`

---

## 1. 设计目标

定义研究假设如何形成、如何具备可证伪判据、如何导出证据需求，以及假设如何版本化与状态迁移。核心回答：**一个研究问题如何被转化为可被证据检验、可被反证、可追溯的正式假设？**

## 2. 强制原则

1. **可证伪性**：Hypothesis 必须有支持判据**和**反证判据；缺少反证判据的假设不得进入 `ACTIVE`。
2. **范围显式**：必须声明适用范围、可观测变量与预期响应；范围外不得直接外推结论。
3. **需求先行**：在实验或标定前提出证据需求清单，明确需要哪些 Run、Dataset、Analysis、独立验证证据。
4. **正式记录唯一**：Interaction 组织讨论与澄清，RE 维护正式记录；聊天内容不自动成为正式 Hypothesis。
5. **版本与封存**：假设变更产生新版本，已封存判据不得静默覆盖。
6. **诚实状态**：证据不足时假设保持 `INCONCLUSIVE` 或 `UNKNOWN`，不得写为 `SUPPORTED`。

## 3. 输入输出契约

### 3.1 输入

- Interaction 派发的 ResearchQuestion 与用户讨论结论；
- 已有文献、实验参考数据或前期 Finding 的引用（不是正文副本）；
- CV 提供的技术约束（如参数可达范围），Interaction 提供用户偏好与预算约束。

### 3.2 输出

- 正式 `ResearchQuestion` / `Hypothesis` 对象（含 scope、可观测量、支持判据、反证判据）；
- 证据需求清单（所需对象类型、来源、判据、最低证据等级）；
- 假设状态与版本记录；
- 供 Interaction 与用户讨论的结构化反馈。

## 4. 核心机制

### 4.1 假设结构

Hypothesis 最低字段（在 RE-02 通用元数据之上）：

- `research_question_ref`：关联研究问题；
- `statement`：结构化陈述；
- `scope`：适用范围（材料、模型、工况、维度、参数区间）；
- `observables`：可观测变量与预期响应；
- `support_criteria`：支持判据（可检验的阈值或方向）；
- `falsification_criteria`：反证判据；
- `evidence_requirements`：证据需求清单；
- `status` / `version`：状态与版本。

### 4.2 可证伪判据规则

- 判据必须可观测、可测量、可复现，且有明确通过/失败边界；
- 支持判据与反证判据不得是同一条件的两种写法；
- 无法在现有数据采集能力下观测的判据，必须标为需求缺口，不得默认满足；
- 判据变更须产生新版本，并触发 RE-08 的证据缺口分析。

### 4.3 证据需求清单

每项需求应声明：

| 字段 | 说明 |
| --- | --- |
| `evidence_type` | Run / Dataset / Analysis / CalibrationRecord / 独立验证 / 文献引用 |
| `source_ref` | 期望来源对象或来源类型 |
| `criterion_ref` | 关联的支持或反证判据 |
| `min_confidence` | 最低证据等级（E0–E4） |
| `status` | 已满足 / 缺失 / 无法获取 / 不适用 |

### 4.4 生命周期

`DRAFT → ACTIVE → SUPPORTED / REFUTED / INCONCLUSIVE → SUPERSEDED`。

- `DRAFT → ACTIVE`：要求判据完整、范围明确、证据需求已登记；
- `→ SUPPORTED`：须有符合 RE-07 判据的正式 Evidence，且无未披露反证；
- `→ REFUTED`：反证判据被满足；
- `→ INCONCLUSIVE`：证据不足以支持或反证；
- `→ SUPERSEDED`：被新版本假设替代，旧版本保留。

所有迁移须记录触发对象 ID、版本与时间。

## 5. 关键边界裁定

- M1 不替代 Interaction 与用户讨论研究问题；不把用户讨论文本直接写成正式假设。
- M1 不代替 CV 计算参数关系或宏观—细观机制；CV 提供技术约束，RE 只登记判据。
- M1 不代替 Headless 设计或执行 PFC 模型；只提出证据需求。
- 证据需求通过 Interaction 派发，不由 RE 直接调度其他 Skill。

## 6. 禁止事项与异常处理

**禁止：** 无反证判据的假设进入 `ACTIVE`；用主观评价替代可检验判据；把 `UNKNOWN` 写为 `SUPPORTED`；静默修改已冻结判据；将普通聊天内容登记为正式证据或假设。

**异常处理：**

- 判据不可观测：登记为证据需求缺口，状态保持 `DRAFT`，经 Interaction 与用户讨论；
- 研究问题模糊：返回结构化问题清单，不自行补全科研意图；
- 与已有假设冲突：登记冲突，交 RE-07 处理，不静默覆盖旧假设。

## 7. 验收指标与实现状态

**验收清单：**

- [ ] Hypothesis 必填 scope、可观测量、支持判据、反证判据，缺失时 Schema 校验失败；
- [ ] 状态机拒绝跳步与非法回退；
- [ ] 每条判据可追溯到至少一项证据需求；
- [ ] 判据变更产生新版本且旧版本只读保留；
- [ ] 证据不足时状态为 `INCONCLUSIVE` / `UNKNOWN`。

**实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
| --- | --- | --- |
| Hypothesis 对象字段、Schema 校验、可证伪必填 | `TESTED` | `../pr_re1_acceptance.md` SchemaTests |
| Hypothesis 状态机（含非法跳步拒绝） | `TESTED` | 同上 StateMachineTests |
| 证据需求清单与假设形成推理 | `NOT_IMPLEMENTED` | `../pr_roadmap.md` PR-RE-2 |
| 与真实研究问题的端到端假设管理 | `NOT_VERIFIED` | 无真实 E2E |

对象与状态机测试通过只证明契约层可用，不代表假设形成能力已实现。
