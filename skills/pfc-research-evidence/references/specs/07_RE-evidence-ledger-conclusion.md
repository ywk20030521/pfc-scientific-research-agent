# RE-07 — RE 证据账本与科研结论裁定强制规范 6.0
> 版本 6.0（与 PFC 生态 6.0 对齐，结构承袭 V1.0）；编号与交叉引用不变。


**规范编号：** RE-07（对应模块 M5：Evidence Ledger & Finding Synthesis）
**规范级别：** 强制
**适用对象：** `Evidence`、`Finding`、反证/冲突管理、E0–E4 证据等级与结论裁定
**关联规范：** RE-01（架构）、RE-02（对象契约）、RE-03（假设）、RE-04（验证）、RE-05（标定审查）、RE-06（稳健性）、RE-08（反馈）、RE-09（验收）、`RE_BOUNDARIES.md`
**上位约束：** `00_PFC-RE-spec-index.md`

---

## 1. 设计目标

定义 Evidence 的正式登记、反证与冲突管理、Finding 的综合裁定与双向追溯。核心回答：**什么产物可以成为正式科研证据？什么结论允许从这些证据中得出？结论的边界在哪里？**

## 2. 强制原则

1. **唯一账本**：RE 是 Evidence 与 Finding 的唯一权威所有者；其他 Skill 只提供来源，不建立第二套账本。
2. **证据先于结论**：没有来源引用不得形成正式 Evidence；没有可检验判据不得写 PASS。
3. **反证不得隐藏**：支持证据、反证与冲突证据必须同等登记与披露。
4. **双向追溯**：Finding → Evidence → Dataset/Run/Analysis/CalibrationRecord 可向下追溯；源对象 → Finding 可向上追溯。
5. **等级版本化**：E0–E4 不等同统计显著性；等级变更须有证据与版本记录。
6. **结论有边界**：Finding 必须给出适用范围、局限与反证披露；超出范围不得外推。
7. **语义分离**：Interaction 的 `evidence_refs` 是 artifact/task ID，与 RE 的 `Evidence` 对象语义不同；两者转换须显式定义，不得混用。

## 3. 输入输出契约

### 3.1 输入

- RE 账本中已登记的 Hypothesis、Validation、CalibrationRecord、稳健性报告引用；
- Headless / SV / CV 提供的来源对象引用（Run、Dataset、Analysis、标定结果）；
- Interaction 提供的用户讨论结论引用（不是聊天正文）。

### 3.2 输出

- 正式 `Evidence` 对象（来源、方向、版本、声明）；
- 正式 `Finding` 对象（证据、范围、局限、反证、置信等级、状态）；
- 反证与冲突清单；
- 供 RE-08 生成下一轮建议的证据缺口清单。

## 4. 核心机制

### 4.1 Evidence 登记

Evidence 最低要求：

- 来源引用（`source_refs`）：指向 Run / Dataset / Analysis / CalibrationRecord / 文献引用；
- 方向：支持 / 反证 / 中性 / 冲突；
- 版本与内容哈希；
- 声明：该证据支持或反驳什么判据（关联 Hypothesis 的判据）；
- 保真标签：SYNTHETIC / NUMERICAL_PFC_SCAN / REAL_EXPERIMENT 等；
- 状态：`PASS / FAIL / WARNING / NOT_RUN / NOT_APPLICABLE / UNKNOWN`。

**不得登记为 Evidence 的内容：** 普通聊天内容；未经引用的主观评价；同一数据的不同绘图（不视为独立证据）；无来源的 agent 自述。

### 4.2 反证与冲突管理

- 反证判据被满足时，登记反证 Evidence，并触发 Finding 的 `REFUTED` 分支评估；
- 多证据方向冲突时，登记冲突关系，不得选择性地只保留支持证据；
- 冲突无法裁定时，Finding 状态为 `INCONCLUSIVE`，并生成 RE-08 的证据缺口。

### 4.3 E0–E4 证据等级

| 等级 | 含义 |
| --- | --- |
| E0 | 无证据 |
| E1 | 探索性证据 |
| E2 | 范围内支持 |
| E3 | 独立验证支持 |
| E4 | 多条件稳健支持 |

- 等级版本化，不等同统计显著性；
- 升级须有对应证据（E3 须有独立验证证据；E4 须有多条件稳健性证据）；
- 不得因拟合良好或代理模型预测准确直接升级。

### 4.4 Finding 生命周期

`OPEN → REVIEWED → ACTIONED → VERIFIED`；分支 `REFUTED` / `INCONCLUSIVE` / `SUPERSEDED`。

- `OPEN`：基于已登记证据创建，范围与局限必填；
- `REVIEWED`：完成证据充分性、反证与冲突审查；
- `ACTIONED`：相关决策已由 Interaction 经用户确认执行；
- `VERIFIED`：Action 后的结果已被新证据验证；
- 拒绝跳步与非法回退；历史版本只读保留。

### 4.5 裁定规则

- 证据不足 → `UNKNOWN` / `INCONCLUSIVE`，不得写 `SUPPORTED`；
- 无独立工况 → 不得宣称独立验证成功，等级不升 E3；
- 超范围外推 → 标 `OUT_OF_DOMAIN` 并降级；
- 禁止伪 PASS：`NOT_RUN / UNKNOWN / WARNING / NOT_APPLICABLE → PASS` 必须由状态机拒绝。

## 5. 关键边界裁定

- Evidence / Finding 为 RE 唯一主责；CV / SV / Headless 只提供来源；
- Interaction 的展示与沟通不生成正式 Finding；用户最终决策不由 Agent 代替；
- 已封存证据不得静默覆盖或删除；变更产生新版本；
- 结论必须明确适用范围、限制与反证披露。

## 6. 禁止事项与异常处理

**禁止：** 将普通聊天内容直接认定为正式证据；将同一数据的多种绘图视为独立证据；隐藏不支持结论的证据；以主观判断替代判据；把建议写成已获用户批准的 Decision；把 TESTED 写成 REAL_ENV_VERIFIED。

**异常处理：** 证据引用无效返回 `INVALID_REFERENCE`；非法状态迁移返回 `INVALID_TRANSITION`；伪 PASS 返回 `FAKE_PASS`；哈希不匹配返回 `HASH_MISMATCH`；证据冲突无法裁定时保持 `INCONCLUSIVE` 并上报 Interaction。

## 7. 验收指标与实现状态

**验收清单：**

- [ ] Evidence 必填来源引用与方向，无引用时校验失败；
- [ ] Finding 必填范围、局限与至少一项证据；
- [ ] 反证与冲突证据完整登记并可查询；
- [ ] 禁止伪 PASS、非法跳步有守护测试；
- [ ] Finding → 源对象双向追溯可验证；
- [ ] 真实 PFC 证据接入后裁定可复现。

**实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
| --- | --- | --- |
| Evidence / Finding 对象、字段、状态机、E0–E4 | `TESTED`（契约层） | `../pr_re1_acceptance.md`，29/29 |
| 账本登记、版本、幂等、审计、追溯查询 | `TESTED`（契约层） | 同上 LedgerTests |
| 证据审查、反证冲突裁定、Finding 综合判定逻辑 | `NOT_IMPLEMENTED` | `../pr_roadmap.md` PR-RE-5 |
| 真实 PFC 证据链与正式 Finding 闭环 | `NOT_VERIFIED` | 无真实 E2E |

对象可登记不等于判定逻辑已实现；当前版本不产生正式 Finding。
