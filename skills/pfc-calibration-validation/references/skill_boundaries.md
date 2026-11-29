> **历史版本（2026-11-28）**：本文件已升级为 CV 6.0 正式边界规范 `specs/CV_BOUNDARIES.md`。冲突时以 6.0 版为准；本文件仅作历史追溯保留。

# Skill Boundaries — 职责边界裁定（6 模块聚焦版 · 五大架构，2026-11-28 · 历史）

本 Skill 只负责**一个功能**：宏观参数与细观参数调整——建立一套细观参数，使 PFC 模型复现指定宏观力学响应，并用独立工况验证可信度。该功能按 05 规范六项核心能力拆为 6 个模块（mapping / identifiability / sensitivity / negotiation / calibration / validation）。科研管理能力（账本、Finding/Evidence、假设、研究反馈、模型验证、通用不确定性）由**恢复后的 `pfc-research-evidence`** 主责；本 Skill 是唯一标定计算引擎，产出 CalibrationRecord 内容，登记与裁定归 RE，调度归 pfc-interaction（大脑）。架构：一个大脑 + 四职能（见《五大Skill职责边界与共享数据契约规范 V2.0》）。

## 1. 唯一归属

| 能力事项 | Headless / Execution | Visualization | Interaction（大脑） | pfc-research-evidence | pfc-calibration-validation |
|---|---|---|---|---|---|
| PFC 进程与命令 | 主责 | 不负责 | 调度 | 不负责 | 不负责 |
| Run 状态与恢复 | 主责 | 不负责 | 协调 | 只读引用 | 只读消费 tool_task_id |
| 原始数据采集 | 主责 | 不负责 | 定义需求 | 登记 Dataset | 消费指标与数据引用 |
| 清洗与派生量 | 提供数据 | 主责 | 调度 | 检查口径 | 参数误差计算 |
| 图表与三维渲染 | 不负责 | 主责 | 调度 | 审查是否误导 | 不负责 |
| 细观参数体系建立 | 提供模型元数据 | 不负责 | 组织 | 判据 | 主责（mapping / calibration） |
| 宏观—细观关系分析 | 不负责 | 不负责 | 协调 | 判据 | 主责（mapping） |
| 可辨识性与耦合分析 | 执行批次 | 提供统计 | 协调 | 判据 | 主责（identifiability / sensitivity） |
| 参数确定与协商 | 不负责 | 不负责 | 用户交互 | 判据建议 | 主责（negotiation） |
| 标定试算与下一步决策 | 执行运行 | 提供指标 | 用户授权 | 判据与裁定 | 主责（calibration） |
| 独立验证与参数冻结建议 | 提供运行数据 | 提供指标 | 组织用户确认 | 证据复核与登记 | 主责（validation，冻结决定归用户） |
| CalibrationRecord | — | — | 组织确认 | **主责**（登记与版本） | **内容生产** |
| 科研对象账本 / Finding / Evidence | 提供来源 | 提供来源 | 交互层组织 | **主责** | 不负责 |
| 研究假设 / 研究反馈 | 不负责 | 不负责 | 组织讨论与确认 | **主责** | 参数域建议（Next-Best Experiment） |
| 通用敏感性与不确定性 | 执行批次 | 描述统计 | 协调 | 主责 | 不负责（仅参数可辨识性范围内敏感性） |

## 2. 已裁定的重叠

- **Headless Manifest**：缺 model-version ID、参数快照、随机种子、环境与哈希。本 Skill 通过 `tool_task_id` + `data_ref` 引用运行，不重做采集；上游元数据缺失时相关声明标 `UNKNOWN` / `NOT_VERIFIED`。
- **Visualization Analysis**：本 Skill 只消费宏观指标（如 UCS、E、ν、峰值应变）与误差，不重建绘图、统计或派生量引擎。
- **Interaction（大脑）**：负责议题、讨论、用户确认与跨 Skill 授权与调度；本 Skill 的 negotiation 模块产出参数决策与卡片内容，但提交≠确认≠授权，最终授权仍由大脑处理。S4 标定引擎主责已迁入本 Skill，Interaction 不再主张 S4 主责。
- **pfc-research-evidence（RE，已恢复）**：正式科研对象账本唯一归属。本 Skill 产出的每轮标定内容（参数变更、试算引用、误差指标、独立验证状态）按 RE 契约登记为 CalibrationRecord；标定结果是否可接受由 RE 裁定，参数冻结由用户经大脑确认，本 Skill 只提出建议。
- **证据追溯语义**：本 Skill 保留参数级快照（frozen_snapshot）与项目历史（history），用于参数调整过程可追溯；不承担全局科研证据账本。

## 3. 禁止行为

- 不启动 PFC、不管理 Run 生命周期；
- 不做通用清洗、绘图、三维渲染或通用统计分析；
- 不做研究假设、Finding/Evidence 裁定、研究反馈等科研管理功能（归 RE）；不登记或改写 CalibrationRecord（只生产内容）；
- 不与其他职能 Skill 直接互调；一切跨 Skill 协作经 pfc-interaction（大脑）派发；
- 不做超出参数可辨识性范围的通用不确定性量化；
- 不以静态映射表替代五层关系分析；
- 不用细观参数补偿错误的结构、边界或模型设置；
- 不把拟合良好宣称为标定完成或独立验证通过；
- 不在无独立验证或用户科研判断的情况下冻结参数。
