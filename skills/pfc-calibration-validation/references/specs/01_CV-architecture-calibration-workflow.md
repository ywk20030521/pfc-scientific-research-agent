# CV-01 — CV 总体架构与标定验证工作流强制规范 6.0

> 版本 6.0（与 PFC 生态 6.0 对齐，结构承袭 V1.0）；编号与交叉引用不变。

**规范编号：** CV-01
**规范级别：** 强制（CV 体系上位架构规范）
**适用对象：** `pfc-calibration-validation`（CV）六模块、统一门面与标定项目
**关联规范：** CV-02（数据契约）、CV-03（关系）、CV-04（可辨识性）、CV-05（协商与试算）、CV-06（标定与代理）、CV-07（验证冻结）、CV-08（沉淀验收）、CV-09（模型生命周期）、`CV_BOUNDARIES.md`
**上位约束：** `00_PFC-CV-spec-index.md`；《五大 Skill 职责边界与共享数据契约规范 V2.0》
**版本演进：** 由 `../s4_calibration_spec.md`（原 05 规范 V2.0）的 C1–C8 工作流拆分升级而来；不再依赖旧 S1–S6 / M1–M6 架构。

---

## 1. 设计目标

定义 CV 的唯一定位、内部六模块、标定项目生命周期、状态机与跨 Skill 协作方式。核心回答：**CV 如何从实验目标出发，最终交付一套经过独立工况验证的细观参数？**

本规范定义目标架构与验收口径，**不代表所有能力已经实现**；实现状态见 §9。

## 2. 强制原则

1. **唯一专业计算责任方**：CV 是参数识别、数值标定和独立验证的唯一主责；不启动 PFC、不控制 Run、不直接清洗和渲染数据（见 `CV_BOUNDARIES.md`）。
2. **标定与验证分离**：`CALIBRATED` 与 `INDEPENDENTLY_VALIDATED` 是不同状态，不得通过一次优化收敛直接跳到 `frozen`。
3. **六模块共享一个项目状态**：六模块通过 `ParameterCalibrationEngine` 接到同一个 `CalibrationProject` 与 `S4CalibrationSubsystem`，不得各自创建子系统导致 C1–C8 状态丢失。
4. **科研判断决定冻结**：自动优化不得自行冻结；CV 产出冻结建议，RE 登记，用户经 IT 确认。
5. **诚实边界**：设计层/协议层测试通过（`TESTED`）不等于材料定量标定成功；真实 E2E 未验证时标 `NOT_VERIFIED`。
6. **跨 Skill 经 IT**：CV 不直接调用其他职能 Skill；标定试算经 IT 派发 HL 执行、SV 提供指标、RE 裁定登记。

## 3. 输入输出契约

### 3.1 输入（来自 IT 委托，均为引用而非副本）
- 研究目标、材料对象与已登记假设/判据引用（RE）；
- 真实实验目标数据引用与模型条件元数据（HL/RE）；
- 细观参数体系、单位、范围与可调状态；
- 已完成试算批次与宏观响应引用；
- 预算、时间、最大批次与用户风险偏好。

### 3.2 输出（回执 IT，交 RE 登记）
- `CalibrationProject` 与基准快照；
- 参数—宏观关系证据、敏感性/可辨识性报告；
- 参数方案与试算/验证建议；
- 候选参数与误差指标；
- 独立验证结论、适用范围与冻结建议；
- 完整证据与运行引用链。

每个输出须携带版本、来源引用、验证状态与保真标签（见 CV-08、总索引 §7）。

## 4. 六模块与统一门面

| # | 模块 | 底层引擎 | 主责规范 |
|---|---|---|---|
| 1 | `MappingModule` | `s4_relation.RelationEngine` | CV-03 |
| 2 | `IdentifiabilityModule` | `s4_identifiability.IdentifiabilityEngine` | CV-04 |
| 3 | `SensitivityModule` | `s4_relation` + `s4_identifiability` | CV-04 |
| 4 | `NegotiationModule` | `s4_negotiation.NegotiationEngine` | CV-05 |
| 5 | `CalibrationModule` | `s4_rules` + `s4_next_experiment` + `s4_calibration`(C1–C7) + 代理模型**使用** | CV-06 |
| 6 | `ValidationModule` | `s4_calibration`(C8 + freeze) | CV-07 |

`ParameterCalibrationEngine(project)` 是唯一统一入口。智能标定模型（CV-09）作为跨模块共享资产由门面协调，训练/管理不构成第七个模块。

## 5. 核心工作流：CalibrationProject 生命周期

```mermaid
flowchart TD
    A[创建 CalibrationProject] --> B[实验目标与真实数据导入 模型条件与参数体系确认]
    B --> C[基准模型运行与质量诊断]
    C -->|不通过| D[诊断/补数据/修正模型]
    D --> C
    C -->|通过| E[宏观—细观关系分析 五层机制]
    E --> F[敏感性 / 可辨识性 / 耦合分析]
    F --> G[参数协商与试验设计]
    G --> H[真实 PFC 标定试算 IT授权→HL执行→SV指标]
    H --> I[误差分析与参数修正]
    I --> J{标定目标满足?}
    J -->|否| G
    J -->|是| K[独立工况验证]
    K --> L{验证通过?}
    L -->|否| G
    L -->|是| M[生成参数冻结建议]
    M --> N[用户确认与 RE 正式登记]
```

八环节 C1–C8 保留并与六模块对齐：C1 目标确定 → C2 参数体系 → C3 关系分析 → C4 初值与范围协商 → C5 标定方案 → C6 试算与诊断 → C7 参数修正与联合标定 → C8 独立验证与冻结。八环节可反复迭代：例如 C7 无法同时匹配 E 与强度时，必须回退判断耦合、模型结构或实验约束，而非继续调参。

## 6. 关键边界裁定（三条）

- CV 是参数识别、数值标定和独立验证的唯一专业计算责任方。
- CV 不启动 PFC、不控制 Run、不直接清洗和渲染数据。
- CV 产生 `CalibrationRecord` 内容；RE 负责证据审查、正式登记和版本管理。

## 7. 状态机

主状态：
`draft → baseline_pending → baseline_validated → screening → relation_analysis → identifiability_review → calibration_planned → awaiting_approval → running → analyzing → negotiating → calibration_converged → validation_pending → validated → frozen`。

关键区分：`calibration_converged`（标定收敛）≠ `validated`（独立验证通过）≠ `frozen`（用户确认+RE登记）。异常状态：`blocked_missing_data`、`blocked_model_invalid`、`run_failed`、`analysis_failed`、`uncertain_execution`、`budget_exhausted`、`validation_failed`、`out_of_domain`、`cancelled`。

状态转换须记录触发事件、操作者、时间、输入版本与失败原因；失败不得伪装完成，不确定执行状态须先由 HL 核实，不得重复提交造成重复运行。

## 8. 禁止事项与异常处理

**禁止：** 跳过基准诊断直接调参；绕过 IT 请求执行授权；将 `partial`/`failed` 伪装为 `completed`；在元数据缺失时填充推测值并标通过；将标定收敛写成已验证。

**异常处理：**
- 数据/模型条件缺失或异常：暂停进入 `blocked_*`，输出缺失清单，经 IT 请求用户/RE 补充；
- 试算失败或数值异常：消费 HL/RE 诊断，不作为标定证据，除非显式标记为失败机制研究数据；
- 条件指纹变化（级配/孔隙率/制样/接触模型/PFC 版本）：判定旧关系库、敏感性矩阵与代理模型失效或降级，要求重新基准化；
- 预算耗尽：停止自动搜索，转 CV-05 的 Next-Best Experiment 决策。

## 9. 验收指标与实现状态

**验收清单：**
- [ ] 六模块恰为 6 个且顺序正确，门面共享同一项目与工作流状态（守护测试存在）；
- [ ] 标定收敛与独立验证通过是不同状态，不能跳到 `frozen`；
- [ ] 每条状态转换可追溯到事件、版本与失败原因；
- [ ] 跨 Skill 试算经 IT，CV 不直接运行 PFC；
- [ ] 端到端至少覆盖一个真实 PFC 科研任务的标定—验证闭环。

**实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
|---|---|---|
| 六模块 + 统一门面 + C1–C8 工作流 | `TESTED`（设计/协议层） | `PFC-CV六模块重构验收记录.md`（57 tests） |
| 代理模型训练/预测（合成数据） | `TESTED_SYNTHETIC` | `PFC-CV代理模型训练验收记录.md` |
| 真实 PFC 多轮标定 + 独立工况验证 | `NOT_VERIFIED` | 三份验收记录一致声明 |
| 跨会话 S4 持久化 | `NOT_IMPLEMENTED` | 验收记录 |
| 智能标定闭环（CV-09 高级能力） | `NOT_IMPLEMENTED` / PLANNED | 总索引 §6.6 为目标约束 |

设计层测试通过不等于材料参数定量标定成功；调用六模块时须如实标注证据等级与适用范围。
