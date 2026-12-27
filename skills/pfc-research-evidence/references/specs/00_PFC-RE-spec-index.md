# PFC Research Evidence — 强制技术规范总索引 6.0
> **版本说明：** 本规范体系版本 6.0，与 PFC 生态 6.0（一个大脑 + 四职能）对齐；结构承袭 V1.0（由用户重构建议建立的 11 文件体系），编号 00–09 与全部交叉引用保持不变。


**文件名：** `00_PFC-RE-spec-index.md`
**适用 Skill：** `pfc-research-evidence`（RE）
**简称：** RE
**版本：** 6.0
**架构版本：** PFC 五大 Skill 架构 V2.0
**状态：** 规范制定稿
**规范级别：** 强制
**上位约束：** `PFC_五大Skill职责边界与共享数据契约规范_V2.0.md`；`PFCI-ORCH-5.0`（跨 Skill 统筹协作规范）
**历史依据：** `../technical_report_v0.2.md`、`../pr_re0_audit.md`、`../pr_re1_acceptance.md`、`../data_contract.md`、`../skill_boundaries.md`、`../pr_roadmap.md`

> 本索引是 RE 规范体系的上位约束文件，其他九份专项规范与边界文件不得与其冲突。本索引不替代任何一份专项规范。
> 九份专项规范对应九个**强制约束层级**，不是九个必须新建的代码模块；RE 当前代码仍以 `scripts/pfc_re/` 的契约层为基线，M1–M6 尚待实现（见 §11）。

---

## 1. 规范目的

本索引统一规定 PFC Research Evidence（RE）的功能体系、模块结构、技术规范、跨 Skill 职责边界、科研工作流和验收要求。

RE 是 PFC Scientific Research Agent 的科研验证与证据管理职能，负责将模型、仿真、数据和分析结果转化为具有明确判据、来源、可信等级、适用范围和局限性的科研证据及研究结论。

RE 不负责 PFC 执行、参数标定计算、通用数据处理、可视化和跨 Skill 调度。

核心目标：

1. 使研究假设具有明确、可证伪的判据。
2. 使模型、运行和数据具有可审查的可信度。
3. 使参数标定和独立验证结果具有完整证据链。
4. 使研究结论能够追溯至原始数据、运行记录和分析结果。
5. 使反证、冲突、不确定性和适用边界得到显式管理。
6. 使每一轮研究都能够依据证据缺口提出下一轮研究建议。

## 2. 上位架构与强制原则

RE 必须遵守《PFC 五大 Skill 职责边界与共享数据契约规范 V2.0》。

系统结构：

- 一个大脑：`pfc-interaction`
- 四个职能 Skill：
  - `pfc-headless`
  - `pfc-scientific-visualization`
  - `pfc-calibration-validation`
  - `pfc-research-evidence`

强制原则：

1. Interaction 是唯一用户交互入口和跨 Skill 编排入口。
2. 职能 Skill 之间不得直接互相委托。
3. RE 是科研对象正式账本和 Evidence/Finding 的唯一权威归属。
4. 每类共享科研对象必须具有唯一权威所有者。
5. 大型数据通过稳定 ID、FileRef、Manifest、版本和哈希引用，不在 Skill 之间复制完整数据。
6. 所有科研结论必须有明确判据和证据来源。
7. `NOT_RUN`、`UNKNOWN`、`WARNING`、`NOT_APPLICABLE` 不得自动转换为 `PASS`。
8. 软件测试通过不等于真实 PFC 环境验证通过。
9. 模型拟合良好不等于物理机制验证成功。
10. 标定成功不等于独立工况验证成功。
11. 证据不足时必须保留 `UNKNOWN` 或 `NOT_VERIFIED`。
12. 历史证据、参数快照、判据和已封存结论不得被静默覆盖。

## 3. RE 六模块功能体系

### M1：Research Hypothesis & Evidence Requirements

研究假设与证据需求管理。

负责：

- 结构化研究假设；
- 假设适用范围；
- 可观测变量和预期响应；
- 支持判据与反证判据；
- 证据需求清单；
- 假设状态及版本管理。

不负责：

- 替代 Interaction 与用户讨论研究问题；
- 代替 CV 计算参数关系；
- 代替 Headless 设计或执行 PFC 模型。

→ 详见 RE-03。

### M2：Model, Run & Data Verification

模型、运行和数据可信度验证。

负责：

- 模型配置与版本一致性检查；
- 模型实现完整性审查；
- 数值运行质量证据审查；
- Run 与 Dataset 关联检查；
- 数据完整性、来源和质量标记审查；
- 实现验证、数值验证、数据验证和物理验证分层报告。

不负责：

- 启动或控制 PFC；
- 采集原始数据；
- 执行通用清洗和统计计算；
- 将正常结束或力比收敛直接解释为物理验证成功。

→ 详见 RE-04。

### M3：Calibration & Validation Evidence Review

参数标定与独立验证证据审查。

负责：

- 接收 CV 的标定结果；
- 检查标定数据与目标实验数据的来源；
- 审查标定条件和独立验证条件是否真正分离；
- 审查 CV 的参数适用范围、局限和失败记录；
- 审查独立验证证据；
- 登记正式 CalibrationRecord；
- 形成科研证据层面的验证裁定。

不负责：

- 宏观—细观关系计算；
- 参数敏感性、可辨识性计算；
- 参数协商和优化；
- 代理模型训练；
- 真实 PFC 标定试算；
- 代替 CV 生成技术标定结果。

→ 详见 RE-05。**M3 不负责参数标定计算：宏观—细观关系、敏感性、可辨识性、参数协商、代理模型、主动学习和真实 PFC 试算全部由 CV 负责。**

### M4：Uncertainty & Robustness Assessment

研究层不确定性与稳健性评价。

负责：

- 数据来源不确定性；
- 测量与数据处理误差的证据审查；
- 重复试验和随机性证据；
- 研究结论稳健性；
- 证据一致性和冲突分析；
- 适用范围和外推限制；
- 研究结论对关键证据变化的敏感程度。

不负责：

- CV 参数空间中的敏感性和可辨识性计算；
- SV 通用统计分析；
- 替代 CV 的参数不确定性模型。

→ 详见 RE-06。**CV 研究参数空间中的敏感性、参数耦合、可辨识性和标定不确定性；RE 研究研究结论层面的不确定性、证据稳健性、重复性、数据质量影响和外推边界。二者可互相引用结果，但不得各自实现一套相同的参数分析引擎。**

### M5：Evidence Ledger & Finding Synthesis

科研证据账本与结论综合。

负责：

- Evidence 正式登记；
- Evidence 来源、方向、版本和声明；
- 支持证据、反证和冲突证据管理；
- Finding 创建、审查和状态迁移；
- E0–E4 证据置信等级；
- 结论与证据的双向追溯；
- 结论范围、局限和反证披露。

不负责：

- 将普通聊天内容直接认定为正式证据；
- 将同一数据的多种绘图视为独立证据；
- 隐藏不支持结论的证据；
- 以主观判断替代判据。

→ 详见 RE-07。

### M6：Research Feedback & Next-study Recommendation

科研反馈与下一轮研究建议。

负责：

- 识别研究证据缺口；
- 根据 Finding 和 Evidence 生成下一轮研究建议；
- 明确建议的目标、判据、预期观测量；
- 分析预期信息价值、成本和风险；
- 识别需要补充的实验工况或数据；
- 提供研究闭环状态和建议；
- 向 Interaction 返回可供用户决策的结构化建议。

不负责：

- 直接调度其他 Skill；
- 直接启动实验；
- 自动批准高成本实验；
- 替代用户作出最终科研决策。

→ 详见 RE-08。

## 4. 九份强制技术规范

| 编号 | 文件 | 约束范围 |
| --- | --- | --- |
| RE-01 | `01_RE-architecture-validation-workflow.md` | 系统架构、六模块、科研生命周期、模块接口和状态机 |
| RE-02 | `02_RE-shared-objects-data-contract.md` | 对象 Schema、数据契约、版本、来源、哈希、审计、跨 Skill 数据语义与 G1–G6 |
| RE-03 | `03_RE-hypotheses-evidence-requirements.md` | 假设、可证伪判据、证据需求及生命周期 |
| RE-04 | `04_RE-model-run-data-trust.md` | 模型、Run、Dataset、数值和数据质量验证 |
| RE-05 | `05_RE-calibration-validation-evidence-review.md` | CV 结果审查、CalibrationRecord、独立验证证据 |
| RE-06 | `06_RE-uncertainty-robustness.md` | 研究层不确定性、重复性、稳健性和外推边界 |
| RE-07 | `07_RE-evidence-ledger-conclusion.md` | Evidence、Finding、反证、冲突、可信等级 |
| RE-08 | `08_RE-feedback-next-study.md` | 研究反馈、证据缺口、下一轮研究建议 |
| RE-09 | `09_RE-quality-acceptance-release-governance.md` | 测试、集成、真实 PFC E2E、审计和发布 |

另有独立文件：

- `00_PFC-RE-spec-index.md`（本文件）
- `RE_BOUNDARIES.md`

上述 11 份文件共同构成 RE 强制规范体系。任何实现、重构或功能扩展不得违反本索引规定的职责边界与科研有效性原则。

**规范优先级（冲突裁定顺序）：**

1. 五大 Skill 职责边界与共享数据契约总规范（上位约束 V2.0）；
2. 本 RE 强制技术规范总索引；
3. `RE_BOUNDARIES.md`（职责边界裁定）；
4. RE-01 总体架构与科研验证工作流；
5. RE-02 至 RE-09 专项强制规范；
6. Skill 内部实现文档、算法说明、PR 设计与开发计划；
7. 代码当前行为。

**代码现状不能反向改变强制规范。** 规范中描述的目标能力不得自动标记为已实现；实现状态与验收证据独立记录（见 §11）。

## 5. 共享科研对象与权威归属

RE 是共享科研对象正式账本的唯一权威所有者。

当前核心对象包括：

`ResearchProject`、`ResearchQuestion`、`Hypothesis`、`Experiment`、`ModelVersion`、`Run`、`Dataset`、`Analysis`、`Evidence`、`Finding`、`Validation`、`Decision`、`Provenance`。

对象权威归属：

| 对象或能力 | 权威归属 |
| --- | --- |
| ResearchProject | RE |
| ResearchQuestion 的正式记录 | RE |
| Hypothesis | RE |
| Experiment 正式记录 | RE |
| ModelVersion / Run 的执行事实 | Headless 提供，RE 登记引用 |
| Dataset 正式登记 | RE |
| Analysis 计算结果 | SV 生产，RE 登记引用 |
| CalibrationRecord | CV 生产内容，RE 登记、版本管理和证据审查 |
| Validation | RE 正式登记和证据裁定 |
| Evidence | RE |
| Finding | RE |
| Decision | 用户授权事实由 Interaction 管理；RE 只登记科研决策引用 |
| Provenance | RE 统一维护跨对象来源关系 |

不得因为某个 Skill 产生了对象内容，就让该 Skill 自动成为该对象的正式账本所有者。

## 6. 五大 Skill 工作流

所有跨 Skill 工作由 Interaction 统一派发和回收；职能 Skill 之间不得直接互相委托。

### 阶段一：研究假设与实验设计

1. Interaction 与用户讨论研究问题。
2. Interaction 将研究问题及初步实验方案交由 RE。
3. RE 创建或更新正式 ResearchQuestion/Hypothesis，提出证据需求和可证伪判据。
4. Interaction 与用户讨论并确认方案。
5. RE 登记正式 Experiment 和相关版本引用。

### 阶段二：模型和参数准备

1. Interaction 协调 CV 进行参数分析与标定。
2. CV 负责参数机制、敏感性、可辨识性、参数协商和标定计算。
3. RE 提供科研判据、目标数据引用和证据要求。
4. CV 返回参数方案、标定结果及验证计划。
5. RE 审查并登记 CalibrationRecord。
6. 用户通过 Interaction 确认正式模型配置。

### 阶段三：仿真执行与异常处理

1. Interaction 将正式授权任务提交 Headless。
2. Headless 执行 PFC 并生产 Run、原始数据和 Manifest。
3. RE 消费运行事件和质量标记，检查证据完整性。
4. RE 发现科研证据异常时向 Interaction 返回结构化问题。
5. Interaction 组织用户决策和必要的执行控制。
6. 硬性安全停止条件由 Headless 按自身安全规则执行，不得等待 RE 或用户。
7. 运行完成后，RE 登记 Run/Dataset 及其来源关系。

**执行授权链：** 只有带 `FORMAL_AUTHORIZED` 授权事实的 Run 可进入正式 Finding 证据链；`UNACCEPTED_TECHNICAL_PILOT` 只能用于方法试跑，引用时必须显式限定（依据 `../technical_report_v0.2.md` §6.2）。

### 阶段四：数据分析、验证与结论

1. Headless 将数据交付 SV。
2. SV 执行清洗、派生量、统计分析和可视化。
3. RE 消费 Analysis，审查其来源、口径和适用范围。
4. CV 负责参数标定层面的技术验证；RE 负责科研证据审查和正式验证登记。
5. RE 形成 Evidence 和 Finding。
6. RE 识别证据缺口并生成下一轮研究建议。
7. Interaction 将结果和建议交给用户决策。

## 7. RE 与其他 Skill 的接口要求

所有跨 Skill 工作由 Interaction 统一派发和回收。

RE 的跨 Skill 输入：

- Headless：Run、Manifest、Dataset、质量标记、执行状态。
- SV：Analysis、派生指标、统计结果、图表引用和算法版本。
- CV：CalibrationRecord 内容、参数快照、标定结果、独立验证报告、适用范围和局限。
- Interaction：ResearchQuestion、用户确认、Decision 引用和任务上下文。

RE 的跨 Skill 输出：

- 假设和证据需求；
- 模型、运行和数据验证报告；
- 标定结果证据审查；
- 正式 Evidence、Finding、Validation；
- 研究不确定性与稳健性报告；
- 下一轮研究建议。

所有接口必须包含稳定 ID、Schema 版本、来源引用、状态、错误信息和幂等语义。跨 Skill 传 ID 与 Schema 版本，不传大型数组；重复请求须幂等或明确返回重复风险（G5，见 RE-02）。

## 8. 科研状态与能力状态

能力状态：

`IMPLEMENTED`、`TESTED`、`REAL_ENV_VERIFIED`、`NOT_VERIFIED`、`NOT_IMPLEMENTED`、`DEPRECATED`。

科研验证状态：

`PASS`、`FAIL`、`WARNING`、`NOT_RUN`、`NOT_APPLICABLE`、`UNKNOWN`。

证据等级：

`E0`、`E1`、`E2`、`E3`、`E4`。

Finding 生命周期：

`OPEN → REVIEWED → ACTIONED → VERIFIED`

允许分支：

`REFUTED`、`INCONCLUSIVE`、`SUPERSEDED`。

任何能力升级和科研裁定必须有对应证据。不得把能力状态与科研验证状态混用；`TESTED` 不得自动升级为 `REAL_ENV_VERIFIED`；合成数据、单元测试通过不构成真实 PFC 证据。

## 9. 强制验收要求

RE 发布必须通过以下层次：

1. 契约层：对象、Schema、版本、哈希、幂等、状态机。
2. 模块层：M1–M6 各自功能测试。
3. 集成层：与 Headless、SV、CV、Interaction 的数据映射和引用测试。
4. 证据层：反证、冲突、伪 PASS、范围外推和追溯测试。
5. 真实环境层：真实 PFC2D/PFC3D Run、Dataset、Analysis、CalibrationRecord 接入。
6. 端到端层：至少一个完整多轮科研闭环。
7. 回归层：历史对象、Schema 迁移、审计记录和兼容性测试。

不得用合成数据替代真实 PFC E2E 验收。→ 详见 RE-09。

## 10. 实施顺序

| 顺序 | 规范 / PR | 工作 |
| --- | --- | --- |
| 1 | RE-01 + RE_BOUNDARIES | 架构与边界冻结 |
| 2 | RE-02 | 修复 G1–G6 数据契约差距 |
| 3 | RE-03 + RE-04 | 假设、模型、运行和数据验证 |
| 4 | RE-05 | 标定结果与独立验证证据审查 |
| 5 | RE-06 | 不确定性和稳健性评价 |
| 6 | RE-07 | Evidence/Finding 正式闭环 |
| 7 | RE-08 | 研究反馈和下一轮建议 |
| 8 | RE-09 | 集成、真实环境和发布验收 |

## 11. 现有能力迁移原则与实现状态

1. 保留 `scripts/pfc_re/` 已实现的 14 类对象、状态机、错误码、哈希、版本、幂等和审计能力。
2. 保留已有 29 项契约测试，不得在重构中丢失。
3. 先处理 G1–G6，再扩展 M1–M6。
4. 对未实现功能必须返回 `NOT_IMPLEMENTED`。
5. 不得用对象定义、接口骨架或文档声明冒充功能实现。
6. 不得把相邻 Skill 的测试成绩计为 RE 自身能力成绩。
7. 所有新增模块必须有单独测试、集成测试和能力状态记录。

**当前实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
| --- | --- | --- |
| 14 类对象、通用元数据、状态机、错误码 | `TESTED` | `../pr_re1_acceptance.md`，29/29 |
| 内容哈希、版本历史、幂等、审计日志、JSON 持久化、迁移入口 | `TESTED` | `../pr_re1_acceptance.md` |
| 代码级审计与边界冻结 | `TESTED`（文档级） | `../pr_re0_audit.md` |
| G1–G6 契约差距关闭 | `NOT_VERIFIED` | `../technical_report_v0.2.md` §5.2，未关闭 |
| M1–M6 科研模块 | `NOT_IMPLEMENTED` | `../pr_roadmap.md`、`SKILL.md` |
| 真实 PFC2D/PFC3D 多轮科研闭环 | `NOT_VERIFIED` | 无真实 E2E |

## 12. 规范变更要求

所有强制规范变更必须：

- 说明变更原因和影响范围；
- 检查与五大 Skill 总边界的一致性；
- 检查输入输出契约和对象所有权；
- 更新相关验收案例；
- 保留历史版本与变更记录；
- 不得通过删除失败案例或降低科学判据来制造通过结果；
- 修改任一规范时，检查其余八份文件、`RE_BOUNDARIES.md` 与 `SKILL.md` 的交叉引用和一致性，保持编号 01–09 对齐。

---

**最终原则：RE 不生产仿真、不生产参数、不生产通用分析；RE 负责判断这些产物能否成为可信科研证据，以及这些证据究竟允许得出什么结论。**
