# RE-08 — RE 科研反馈与下一轮研究建议强制规范 6.0
> 版本 6.0（与 PFC 生态 6.0 对齐，结构承袭 V1.0）；编号与交叉引用不变。


**规范编号：** RE-08（对应模块 M6：Research Feedback & Next-study Recommendation）
**规范级别：** 强制
**适用对象：** 证据缺口分析、下一轮研究建议、研究闭环状态
**关联规范：** RE-01（架构）、RE-02（对象契约）、RE-03（假设）、RE-05（标定审查）、RE-06（稳健性）、RE-07（证据裁定）、RE-09（验收）、`RE_BOUNDARIES.md`
**上位约束：** `00_PFC-RE-spec-index.md`

---

## 1. 设计目标

定义 RE 如何基于 Evidence / Finding 识别证据缺口、生成带判据的下一轮研究建议，并推动科研闭环。核心回答：**现有证据还缺什么？下一轮研究应验证什么？代价与风险是否值得？**

## 2. 强制原则

1. **证据缺口驱动**：建议必须来源于具体的 Finding、Evidence 缺口或未满足判据，不得凭空生成。
2. **建议不等于批准**：RE 只产出带判据的结构化建议；用户经 Interaction 确认与调度；RE 不自动批准高成本实验。
3. **判据完整**：每条建议须含目标、判据、预期观测量、成本、风险与预期信息价值。
4. **不越权调度**：RE 不直接调度其他 Skill、不启动实验、不把建议写成已获批准的 Decision。
5. **闭环可追溯**：建议 → 用户决策 → 新一轮 Experiment → 新 Evidence → Finding 更新，全链可追溯。
6. **诚实状态**：研究闭环未验证时保持 `NOT_VERIFIED`，不得用建议数量冒充闭环完成。

## 3. 输入输出契约

### 3.1 输入

- RE 账本：Finding、Evidence、Validation、CalibrationRecord、稳健性报告引用；
- Interaction：预算、时间、用户风险偏好、已批准决策引用；
- CV：参数域建议（作为引用，不重新计算）；
- Headless / SV：执行能力与数据分析能力说明（用于成本估计）。

### 3.2 输出

- 证据缺口清单（缺失对象、缺失判据、缺失来源、冲突未决）；
- 下一轮研究建议（每条含目标、判据、预期观测量、成本、风险、信息价值）；
- 研究闭环状态；
- 交 Interaction 供用户决策的结构化结果。

## 4. 核心机制

### 4.1 证据缺口分析

缺口类型：

| 类型 | 说明 |
| --- | --- |
| 对象缺失 | 判据所需的 Run / Dataset / Analysis 未登记 |
| 来源缺失 | 引用无稳定 ID 或哈希，无法追溯 |
| 判据缺失 | Hypothesis 的反证判据或验证阈值不可检验 |
| 独立性缺失 | 无独立工况或隔离证据，无法升 E3 |
| 重复性缺失 | 无重复 Run / 多种子证据，稳健性 `UNKNOWN` |
| 冲突未决 | 反证与支持证据冲突，Finding `INCONCLUSIVE` |
| 范围外推 | 结论超出适用范围，需新工况验证 |

### 4.2 下一轮研究建议结构

每条建议须包含：

- `target`：要验证的假设或要关闭的缺口；
- `criteria`：通过/失败判据（可检验）；
- `expected_observables`：预期观测量与采集口径；
- `information_value`：预期信息价值（该实验能减少多少不确定性）；
- `cost`：计算/实验/时间成本；
- `risk`：失败风险与安全约束；
- `source_refs`：触发该建议的 Finding / Evidence 引用；
- `status`：建议 / 已批准 / 已执行 / 已关闭；
- `human_approval_required`：高成本动作必须为 true。

### 4.3 优先级与预算

- 按信息价值 / 成本比与风险排序，给 Interaction 提供决策依据；
- 预算耗尽时停止生成高成本建议，转向低成本补充证据；
- 不得为追求闭环而降低判据或删除失败案例。

### 4.4 研究闭环

`Finding → 证据缺口 → 下一轮建议 → 用户确认（Interaction）→ 新一轮 Experiment/Run → 新 Evidence → Finding 更新`。

闭环状态：`OPEN` / `IN_PROGRESS` / `CLOSED_WITH_EVIDENCE` / `CLOSED_INCONCLUSIVE` / `NOT_VERIFIED`。无真实 PFC 多轮证据时保持 `NOT_VERIFIED`。

## 5. 关键边界裁定

- RE 提供证据缺口与研究建议，不决定用户要做什么；
- Interaction 负责用户确认、审批与跨 Skill 调度；
- Headless 负责执行能力，SV 负责分析能力，CV 负责参数域建议；
- RE 不复用 Interaction 的 `correction_proposals` 作为推荐引擎，也不重建批准账本。

## 6. 禁止事项与异常处理

**禁止：** 凭空生成建议；把建议写成已批准的 Decision；自动启动实验或调度 Skill；隐藏高成本风险；用建议数量冒充科研闭环完成；降低判据制造通过。

**异常处理：** 缺口依赖的上游能力不可用时，返回结构化依赖说明交 Interaction；用户拒绝建议时记录原因，不反复推送；预算变化时重新排序并保留历史建议版本。

## 7. 验收指标与实现状态

**验收清单：**

- [ ] 每条建议可追溯到具体 Finding / Evidence 缺口；
- [ ] 建议含目标、判据、预期观测量、成本、风险与信息价值；
- [ ] 高成本建议标 `human_approval_required=true`；
- [ ] 建议与用户批准、执行结果分离记录；
- [ ] 至少一个真实 PFC 多轮闭环可复现。

**实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
| --- | --- | --- |
| Decision 对象字段（判据、成本、风险、人工批准） | `TESTED`（契约层） | `../pr_re1_acceptance.md` SchemaTests |
| 证据缺口分析与下一轮建议生成 | `NOT_IMPLEMENTED` | `../pr_roadmap.md` PR-RE-6 |
| 真实 PFC 多轮研究闭环 | `NOT_VERIFIED` | 无真实 E2E |

Decision 对象可登记不等于推荐能力已实现；当前版本不得输出“闭环已完成”结论。
