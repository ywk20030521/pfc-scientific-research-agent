# Skill Boundaries — 职责边界裁定（五大架构版，2026-11-28）

上位规范：`PFC_五大Skill职责边界与共享数据契约规范_V2.0.md`（取代四大 V1.0）；跨 Skill 调度协议见 `PFCI-ORCH-5.0`（07 规范）。代码级审计证据见 `pr_re0_audit.md`；上位架构见 `technical_report_v0.2.md` §2。

架构：**一个大脑（pfc-interaction）+ 四个职能**（headless / visualization / research-evidence / calibration-validation）。职能 Skill 之间不得互相委托；所有跨 Skill 任务由大脑派发与回收。

## 1. 唯一归属

| 能力事项 | Headless / Execution | Visualization | Interaction（大脑） | RE-Skill | CV（pfc-calibration-validation） |
|---|---|---|---|---|---|
| PFC 进程与命令 | 主责 | 不负责 | 调度 | 不负责 | 不负责 |
| Run 状态与恢复 | 主责 | 不负责 | 协调 | 只读引用 | 只读引用 |
| 原始数据采集 | 主责 | 不负责 | 定义需求 | 登记 Dataset | 消费指标引用 |
| 清洗与派生量 | 提供数据 | 主责 | 调度 | 检查口径 | 参数误差计算 |
| 图表与三维渲染 | 不负责 | 主责 | 调度 | 审查是否误导 | 不负责 |
| 模型/数据/数值验证 | 提供元数据 | 提供数据检查 | 组织用户审查 | **主责** | 参数范围诊断 |
| 标定算法与流程（六模块） | 执行仿真批次 | 提供指标 | 组织与授权 | 判据定义与结果裁定 | **主责** |
| CalibrationRecord | — | — | 组织确认 | **主责**（登记与版本） | 内容生产 |
| 参数冻结 | — | — | 组织用户确认 | 证据复核 | 建议（用户裁定） |
| 敏感性与不确定性 | 执行批次 | 描述统计 | 协调 | 主责设计与解释（通用层） | 参数可辨识性范围内敏感性 |
| 科研对象账本 / Finding / Evidence | 提供来源 | 提供来源 | 交互层组织 | **主责** | 提供来源 |
| 下一轮验证建议 | 提供执行能力 | 提供分析能力 | 用户确认与调度 | 主责（研究层） | 参数域建议 |

## 2. 已裁定的重叠

- **Headless Manifest**：已有 PFC 版本、输出文件清单与质量标记；缺模型版本 ID、参数快照、随机种子、环境与哈希。RE 通过 ModelVersion/Run/Dataset 对象补齐，不重做采集。
- **Visualization Analysis**：有 18 类分析与物理量指标；缺 analysis_id、dataset_ref、algorithm_version。RE 消费指标并用契约包装，不重建绘图/统计引擎。
- **Interaction（大脑）**：唯一编排入口与用户决策入口；RE 废除期间由 Core 临时承接的正式账本已回迁 RE，Core 的 v501 模块转为交互层组织/展示，正式对象引用 RE 账本。RE 不复用 `correction_proposals` 作为推荐引擎，也不重建批准账本。
- **CV（pfc-calibration-validation）**：标定计算与流程（六模块、C1–C8、代理模型）归 CV 主责；RE 保留判据定义、独立验证证据复核、结果裁定与 CalibrationRecord 登记。标定计算不得回迁 RE；CV 不得拥有账本或裁定最终结论。
- **证据引用语义**：Interaction 的 `evidence_refs` 是 artifact/task ID；RE 的 `Evidence` 是带方向、来源版本和声明的对象。两者转换必须在 PR-RE-5 明确定义。

## 3. 禁止行为

- 不启动 PFC、不管理 Run 生命周期；
- 不做通用清洗、绘图或三维渲染；
- 不做标定算法计算（归 CV）；
- 不取代 Interaction（大脑）的用户沟通、审批与跨 Skill 调度；不与其他职能 Skill 直接互调；
- 不在无数据、无判据、无来源时输出科学结论；
- 不把拟合良好写成物理验证成功；
- 不覆盖历史模型参数版本、不删除历史证据、不静默改变已冻结判据。
