# RE-01 — RE 总体架构与科研验证工作流强制规范 6.0
> 版本 6.0（与 PFC 生态 6.0 对齐，结构承袭 V1.0）；编号与交叉引用不变。


**规范编号：** RE-01
**规范级别：** 强制（RE 体系上位架构规范）
**适用对象：** `pfc-research-evidence`（RE）六模块、账本与跨 Skill 接口
**关联规范：** RE-02（数据契约）、RE-03（假设）、RE-04（模型运行数据验证）、RE-05（标定证据审查）、RE-06（稳健性）、RE-07（证据裁定）、RE-08（反馈）、RE-09（验收）、`RE_BOUNDARIES.md`
**上位约束：** `00_PFC-RE-spec-index.md`；《PFC 五大 Skill 职责边界与共享数据契约规范 V2.0》
**版本演进：** 由 `../technical_report_v0.2.md` 的六模块接口设计与 `../pr_roadmap.md` 的 PR-RE-0..7 拆分升级而来；旧版 M3 的参数标定计算、M4 的参数敏感性算法已划归 CV，不得回迁。

---

## 1. 设计目标

定义 RE 的唯一定位、六模块职责、科研生命周期、状态机与跨 Skill 协作方式。核心回答：**RE 如何从研究问题出发，把模型、运行、数据与分析转化为有判据、可追溯、有边界的科研结论？**

本规范定义目标架构与验收口径，**不代表所有能力已经实现**；实现状态见 §9。

## 2. 强制原则

1. **证据先于结论**：结论不得先于证据产生；无来源、无判据时保持 `UNKNOWN` / `NOT_VERIFIED`，不得默认 `PASS`。
2. **唯一账本**：RE 是正式科研对象、Evidence、Finding 的唯一权威归属；其他 Skill 只引用稳定 ID。
3. **单一大脑**：所有跨 Skill 工作由 Interaction 派发与回收；职能 Skill 之间不得直接互相委托。
4. **生产与裁定分离**：Headless 生产运行与数据，SV 生产分析，CV 生产标定结果；RE 审查其证据并裁定与登记。
5. **六模块不越界**：M3 不做标定计算（归 CV），M4 不做参数敏感性计算（归 CV），M2 不做数据清洗与绘图（归 SV）。
6. **状态分层**：能力状态、科研验证状态、Finding 生命周期、证据等级四套语义分离，不得互相替代。
7. **诚实边界**：`TESTED` 不等于 `REAL_ENV_VERIFIED`；模型拟合良好不等于物理机制验证成功；标定成功不等于独立工况验证成功。

## 3. 输入输出契约

### 3.1 输入（均由 Interaction 派发，为引用而非数据副本）

- Interaction：ResearchQuestion、用户确认、Decision 引用、任务上下文；
- Headless：Run、Manifest、Dataset、质量标记、执行状态；
- SV：Analysis、派生指标、统计结果、图表引用、算法版本；
- CV：CalibrationRecord 内容、参数快照、标定结果、独立验证报告、适用范围与局限。

### 3.2 输出（回执 Interaction，交 RE 账本登记）

- 正式 Hypothesis 与证据需求；
- 模型、运行和数据验证报告（实现/数值/数据/物理四类分列）；
- 标定结果证据审查意见与 CalibrationRecord 登记；
- 研究不确定性与稳健性报告；
- 正式 Evidence、Finding、Validation；
- 研究缺口与下一轮研究建议。

每次输出须携带对象 ID、Schema 版本、来源引用、状态、适用范围、局限与反证披露（见 RE-02、RE-07）。

## 4. 六模块体系

| 模块 | 正式名称 | 唯一职责 | 主责规范 |
| --- | --- | --- | --- |
| M1 | Research Hypothesis & Evidence Requirements | 假设、可证伪判据、证据需求、生命周期 | RE-03 |
| M2 | Model, Run & Data Verification | 模型、运行、数据来源与质量验证 | RE-04 |
| M3 | Calibration & Validation Evidence Review | CV 结果审查、CalibrationRecord 登记、独立验证复核 | RE-05 |
| M4 | Uncertainty & Robustness Assessment | 研究层不确定性、稳健性、外推边界 | RE-06 |
| M5 | Evidence Ledger & Finding Synthesis | Evidence 管理、反证冲突、Finding 综合裁定 | RE-07 |
| M6 | Research Feedback & Next-study Recommendation | 证据缺口、下一轮研究建议、科研闭环 | RE-08 |

六模块通过 `ResearchLedger` 共享同一科研账本与 Provenance 关系，不得各自建立互相冲突的账本。模块数量固定为六；数据契约、质量验收和职责边界是支撑六模块的基础规范，不计入模块数量。

> M3 接收 CV 的结果并审查证据完整性、独立验证条件和适用范围，登记正式 CalibrationRecord。参数标定计算全部由 CV 负责。
> M4 研究结论层的不确定性、证据稳健性、重复性与外推边界；CV 研究参数空间的敏感性、耦合与可辨识性。二者可引用彼此结果，不重复实现同一分析引擎。

## 5. 核心工作流：科研生命周期

```mermaid
flowchart TD
    A[Interaction 组织研究问题] --> B[RE 登记 ResearchQuestion / Hypothesis 与证据需求]
    B --> C[Interaction 确认方案]
    C --> D[CV 参数分析与标定 / RE 提供判据与数据引用]
    D --> E[RE 审查并登记 CalibrationRecord]
    E --> F[Interaction 授权 → Headless 执行 PFC]
    F --> G[Headless 生产 Run / Dataset / Manifest]
    G --> H[SV 清洗 / 派生量 / 统计 / 可视化]
    H --> I[RE 消费 Analysis 并审查来源口径]
    I --> J[M2 验证 / M3 验证审查 / M4 稳健性评价]
    J --> K[M5 Evidence 与 Finding 裁定]
    K --> L[M6 证据缺口与下一轮建议]
    L --> M[Interaction 交用户决策]
    M -->|新一轮| B
```

四阶段与总索引 §6 一致：①研究假设与实验设计；②模型和参数准备；③仿真执行与异常处理；④数据分析、验证与结论。

**硬性安全停止条件**由 Headless 按自身安全规则执行，不得等待 RE 或用户；RE 只消费执行结果并审查证据完整性。

## 6. 状态机

**能力状态：** `IMPLEMENTED` / `TESTED` / `REAL_ENV_VERIFIED` / `NOT_VERIFIED` / `NOT_IMPLEMENTED` / `DEPRECATED`。

**科研验证状态：** `PASS` / `FAIL` / `WARNING` / `NOT_RUN` / `NOT_APPLICABLE` / `UNKNOWN`；禁止 `NOT_RUN / UNKNOWN / WARNING / NOT_APPLICABLE → PASS`。

**Hypothesis：** `DRAFT → ACTIVE → SUPPORTED / REFUTED / INCONCLUSIVE → SUPERSEDED`。

**Finding：** `OPEN → REVIEWED → ACTIONED → VERIFIED`，分支 `REFUTED / INCONCLUSIVE / SUPERSEDED`。

**证据等级：** `E0` 无证据 / `E1` 探索性 / `E2` 范围内支持 / `E3` 独立验证 / `E4` 多条件稳健；等级版本化，不等同统计显著性。

状态转换须记录触发事件、操作者、时间与输入版本；失败不得伪装完成。任何能力升级和科研裁定必须有对应证据。

## 7. 关键边界裁定

- RE 不启动 PFC、不管理 Run 生命周期、不重建数据采集管线（Headless）。
- RE 不做通用清洗、统计、绘图与三维渲染（SV）。
- RE 不做参数标定计算、不训练代理模型、不直接发起参数扫描（CV）。
- RE 不建立独立审批链、不替用户决策、不直接调度其他 Skill（Interaction）。
- 只有 `FORMAL_AUTHORIZED` 的 Run 可作为正式 Finding 的源对象；Pilot Run 须显式限定，不进入正式证据链。

完整职责矩阵与冲突裁定见 `RE_BOUNDARIES.md`。

## 8. 禁止事项与异常处理

**禁止：** 用对象定义或接口骨架冒充功能实现；在证据不足时输出 PASS；把同一数据的多种绘图当作独立证据；隐藏反证或超出适用范围外推；覆盖历史模型参数版本、删除历史证据或静默改变已冻结判据；把相邻 Skill 的测试成绩计为 RE 自身能力。

**异常处理：**

- 上游元数据缺失（模型版本、参数快照、种子、环境、哈希）：标记 `UNKNOWN` / `NOT_VERIFIED`，输出缺失清单，经 Interaction 请求补充；
- Run 执行异常或不明状态：消费 Headless 诊断，不自行重试，由 Headless 核实；
- Analysis 无稳定 ID / dataset_ref / algorithm_version：先包装为契约对象并记录来源文件哈希，再进入审查；
- 职责重叠：按 `RE_BOUNDARIES.md` §9 的裁定顺序处理，不得就地扩张本 Skill 职责。

## 9. 验收指标与实现状态

**验收清单：**

- [ ] 六模块恰为六个，职责与 §4 一致，M3/M4 无 CV 算法回迁；
- [ ] 四套状态语义分离，禁止伪 PASS 有守护测试；
- [ ] 每条状态转换可追溯到事件、版本与时间；
- [ ] 跨 Skill 输入经 Interaction，RE 不直接调用其他职能 Skill；
- [ ] 至少覆盖一个真实 PFC 多轮科研闭环。

**实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
| --- | --- | --- |
| 14 类科研对象 + 账本 + 状态机 | `TESTED` | `../pr_re1_acceptance.md`，29/29 |
| 六模块科研工作流 | `NOT_IMPLEMENTED` | `../pr_roadmap.md`、`SKILL.md` |
| 跨 Skill 接口实际映射 | `NOT_VERIFIED` | `../pr_re0_audit.md` §2/§4 |
| 真实 PFC 多轮科研闭环 | `NOT_VERIFIED` | 无真实 E2E |

设计层/协议层测试通过不等于科研验证成立。调用六模块能力时须先检查实现状态并返回 `NOT_IMPLEMENTED`。
