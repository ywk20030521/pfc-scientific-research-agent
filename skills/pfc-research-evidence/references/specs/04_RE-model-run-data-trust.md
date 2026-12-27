# RE-04 — RE 模型运行与数据可信度验证强制规范 6.0
> 版本 6.0（与 PFC 生态 6.0 对齐，结构承袭 V1.0）；编号与交叉引用不变。


**规范编号：** RE-04（对应模块 M2：Model, Run & Data Verification）
**规范级别：** 强制
**适用对象：** `ModelVersion`、`Run`、`Dataset`、`Validation` 及四类验证报告
**关联规范：** RE-01（架构）、RE-02（对象契约）、RE-03（假设判据）、RE-05（标定审查）、RE-07（证据裁定）、RE-09（验收）、`RE_BOUNDARIES.md`
**上位约束：** `00_PFC-RE-spec-index.md`

---

## 1. 设计目标

定义模型、运行与数据的可信度验证如何审查与分层报告。核心回答：**RE 如何在不执行 PFC、不重做数据清洗的前提下，判定上游产物是否具备作为科研证据的可信度？**

## 2. 强制原则

1. **四类验证分层**：实现验证、数值验证、数据验证、物理验证必须分列报告，不得合并成一个“验证通过”。
2. **来源可追溯**：Run 必须能追溯到 Experiment、ModelVersion、PFC 版本、维度、种子、环境与输出文件哈希。
3. **区分状态**：`FORMAL_AUTHORIZED` 的 Run 才可进入正式证据链；Pilot Run 只用于方法试跑。
4. **事实提供与证据审查分离**：Headless 提供执行事实与 `quality_flags`，RE 审查其对结论的影响，不重复采集与清洗。
5. **诚实边界**：正常结束或力比收敛不等于物理模型正确；元数据缺失时标 `UNKNOWN` / `NOT_VERIFIED`，不得推测填值标通过。
6. **不自治执行**：硬性安全停止条件由 Headless 执行；RE 发现异常只返回结构化问题给 Interaction。

## 3. 输入输出契约

### 3.1 输入

- Headless：Run、Manifest、Dataset、质量标记、执行状态、Checkpoint 信息；
- SV：数据质量检查结果、派生指标定义与算法版本；
- RE 账本：Experiment、ModelVersion 的登记引用与假设判据。

### 3.2 输出

- Verification Report，按实现/数值/数据/物理四类分列，每类给出 `PASS / FAIL / WARNING / NOT_RUN / NOT_APPLICABLE / UNKNOWN`；
- Run/Dataset 正式登记引用与来源关系；
- 缺失元数据与异常清单；
- 供 Interaction 处理的结构化问题。

## 4. 四类验证内容

### 4.1 实现验证

- 模型配置与版本一致性：ModelVersion 与 Experiment、Run 引用一致；
- 模型实现完整性：脚本引用、参数快照、接触模型、颗粒级配等配置可追溯；
- 变更控制：模型或参数变更产生新 ModelVersion，不静默覆盖。

### 4.2 数值验证

- 运行质量证据：时间步、能量平衡、力比、收敛指标等由 Headless/SV 提供的事实；
- 数值稳定性证据审查：异常终止、非物理振荡、时间步敏感性等须显式披露；
- 不得将力比收敛或正常结束直接解释为物理验证成功。

### 4.3 数据验证

- Dataset 完整性：来源、单位、量纲、时间基准、采样间隔、行数、文件哈希；
- 数据质量标记：`quality_flags` 的来源与影响审查；
- 分层口径：raw / normalized / derived 层级须明确（G1 层级命名差距未关闭前标 `NOT_VERIFIED`）；
- RE 不执行通用清洗，只核查口径与来源。

### 4.4 物理验证

- 模型输出与实验参考数据或已知物理机制的对比；
- 须有明确判据与来源；无独立工况时不得宣称独立验证成功；
- 与 CV 的边界：参数技术层面的独立工况验证由 CV 负责，RE 负责科研证据审查与正式登记（见 RE-05）。

## 5. Run 最低追溯要求

Run 必须携带（见 RE-02 §5.1）：`experiment_ref`、`model_version_ref`、`pfc_version`、`dimension`、`seed`、`environment`、`started_at` / `ended_at`、`termination_reason`、`data_collection_config`、`output_files`（path + size + sha256）。

上游 Manifest 常缺模型版本 ID、参数快照、随机种子、环境与哈希；RE 必须通过 Experiment / ModelVersion 对象补齐引用，**不能补齐时标 `UNKNOWN` / `NOT_VERIFIED`**，不得填充推测值。

## 6. 状态与异常处理

- 验证结果状态：`PASS` / `FAIL` / `WARNING` / `NOT_RUN` / `NOT_APPLICABLE` / `UNKNOWN`；禁止从后四类自动升级为 `PASS`；
- 执行异常或不明状态：由 Headless 核实，RE 不自行重试、不改运行状态；
- 数据质量异常：登记异常标记并评估其对结论的影响，不修改原始数据；
- 硬性安全停止：Headless 自主执行，RE 事后审查证据，不等待 RE 或用户。

## 7. 禁止事项

- 启动 PFC、控制进程、管理 Run 生命周期或重建数据采集管线；
- 执行通用清洗、统计或绘图；
- 把正常结束、力比收敛写成物理验证成功；
- 元数据缺失时填推测值并标通过；
- 把 Pilot Run 作为正式 Finding 的源对象。

## 8. 验收指标与实现状态

**验收清单：**

- [ ] 四类验证分列报告，任一类不得缺省合并；
- [ ] Run 最低追溯字段齐全，缺项标 `UNKNOWN` 且有缺失清单；
- [ ] 禁止伪 PASS 有守护测试；
- [ ] 与 Headless Manifest / SV Analysis 的字段映射可验证；
- [ ] 真实 PFC Run 与 Dataset 接入后验证报告可复现。

**实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
| --- | --- | --- |
| Run / Dataset / Validation 对象与字段契约 | `TESTED` | `../pr_re1_acceptance.md`，29/29 |
| 四类验证报告生成与判定逻辑 | `NOT_IMPLEMENTED` | `../pr_roadmap.md` PR-RE-2 |
| 真实 PFC Manifest 字段映射 | `NOT_VERIFIED` | `../pr_re0_audit.md` §1/§4 |
| 物理验证裁定 | `NOT_IMPLEMENTED` | 无判据引擎与真实数据 |

契约字段齐备不等于验证能力已实现；当前不得输出任何模型/数据验证通过的结论。
