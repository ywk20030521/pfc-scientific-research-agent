# CV 宏细观参数智能标定算法升级总方案（PR1–PR6）

> 版本基线：CV Skill 6.0.0（版本锁 6.0，变更只记入 `CHANGELOG.md` 的 6.0.0 条目）。
> 适用范围：`pfc-calibration-validation` 既有六模块与 S4 引擎之上的**算法能力升级**，不新增第七模块，不重构工作流与证据体系。
> 初版日期：2026-12-16。
> 技术修订：R2（2026-12-16），依据《CV 宏细观参数智能标定算法升级总方案审核意见》修订；状态：`REVISED_PENDING_APPROVAL`（待审核批准，尚未冻结）。
> 依据：本仓库现有代码、`references/specs/` 00–09、`assets/reports/` 已验证报告、`references/algorithm_sources.md`。

> **修订状态声明**
> 1. 本文件是 R2 技术方案修订稿，不是 PR1–PR6 的开发指令；在审核批准并冻结技术规范前，不得按本文件自行开始 PR1–PR6 新代码开发。
> 2. 仓库中 2026-12-16 已生成的 PR1–PR4 原型报告属于初版方案的工程基线证据，**不自动满足**本修订稿新增的全部统计与工程要求；差异见《第二轮修订说明》第 5 节。
> 3. 本文件不修改任何历史报告数据，不降低既有模型门禁，不把代理预测、离线伪 oracle 或模型归因升级为真实 PFC 验证或物理因果结论。

---

## 0. 核心判断与总路线

1. CV 的现状不是“算法不够复杂”，而是**可辨识性受数据设计限制、反演非唯一、非线性通道代理不足**。升级的首要目标是科学可信度，其次才是优化效率。
2. 不复制单一方法（如 BP-RIP-Opt），而是建成**由问题决定算法的标定系统**：敏感性与可辨识性筛选 → 代理模型基准与注册 → 目标驱动的候选集合反演 → 代理辅助优化/主动学习 → 多目标与可解释性 → 真实 PFC 闭环验证。
3. 必须保留三条不可降级约束（本方案每份 PR 均以其为验收前提）：
   - **数据体系不混合**：每个代理模型绑定数据体系（PFC 版本 / 2D-3D / 接触模型 / 颗粒生成规则 / 参数空间 / 来源 / 数据哈希 / 保真标签），PFC300、Yade DEM、实测目标各自隔离。
   - **三级状态不可跳级**：`SURROGATE_PREDICTED` → `PFC_VERIFIED` → `SCIENTIFICALLY_VALIDATED`。代理预测、反演候选永远不能成为标定或验证结果。
   - **不能只用单轴压缩做全面标定**：逐步纳入 UCS、BTS、三轴、应力—应变曲线、裂纹演化与破坏模式；标定工况与独立验证工况隔离（CV-07）。
4. R2 新增四条跨 PR 的统计诚实性约束：
   - **三类分析空间分开**：独立参数空间（Morris + Sobol）、相关参数空间（条件敏感性 / Shapley effects）、参数反演空间（Jacobian + SVD）。三者不得互相替代或混写结论。
   - **统计信息不泄漏**：模型选择、超参数搜索、区间校准与最终性能评价必须使用互不重叠的数据角色；外层测试集只用于最终评价。
   - **区间不是分布**：conformal 区间只提供有限样本覆盖保证，不是概率预测分布；不得把区间半宽当作高斯标准差计算 EI/PI/UCB。
   - **离线效率不是真实效率**：`OFFLINE_PSEUDO_ORACLE_EFFICIENCY` 与 `REAL_PFC_CALL_EFFICIENCY` 分开定义、分开报告，不得混用。

### 0.1 当前基线（来自仓库报告）

| 项 | 当前事实 | 来源 |
|---|---|---|
| 正向代理 | 纯标准库二次响应面 `surrogate.py` v1.1.0：k 折 CV、残差 σ×杠杆区间、域检测、EI 排名、JSON 持久化 | `scripts/pfc_calibration/surrogate.py` |
| 二次面基线（PFC300，官方 180/60/60） | E R²=0.9992；ν R²=0.4655；峰值强度 R²=0.5759 | `CHANGELOG.md`、`references/PFC-CV-surrogate-training-report.md` |
| 分组感知 v2（5 seed，group-aware 70/30，内层分组 CV + conformal 90%） | 二次岭/RBF：E R²=0.9990（RMSE 0.614 GPa）；ν R²=0.676；峰值强度 R²=0.7145（RMSE 29.76 MPa）；conformal 覆盖率 0.92–0.944；门禁 `PASS`；最佳模型：E=core5 二次岭，ν/强度=full10 RBF 核岭；GP 后验 1.96σ 区间对 ν/强度覆盖仅 0.209 / 0.289（过窄，不作报告区间） | `assets/reports/surrogate_v2_2026-12-12.json` |
| 设计审计 | core5 VIF 14.2–46.4、有效秩 1.46、PC1 80.8%；full10 VIF 最高 176.3、有效秩 1.55；官方 5 组划分全部存在近重复组跨 split；根因判断为 **DATA DESIGN，不是模型容量** | `assets/reports/design_audit_2026-12-12.json` |
| PR0 可辨识性 | core5 Jacobian/SVD 有 2 个近零奇异方向，条件数约 7.5×10¹²；full10 有 8 个 | `references/PFC-CV-surrogate-training-report.md` |
| Level 2 反演 | `inverse.py`：解析梯度 + 多起点投影 Gauss-Newton/LM、等效解检测、解集可辨识性、通道消融、结构自由度；伪 oracle 12/12 响应命中、12/12 存在等效解、5/5 参数非 STABLE、结构自由度 n−m=2、与 PR0 局部 SVD 一致率 0.133 | `assets/reports/level2_inversion.json` |
| 第 4 通道 | `fractal_dimension` 可用，分组留出 R²≈0.68–0.70；可辨识性改善但未解决（m=4 vs n=5+，有效方向仍约 1.5） | `assets/reports/channel_diagnostic_2026-12-12.json` |
| 开放 Yade 数据 | 独立数据体系 `DEM_YADE_LINEAR`，不与 PFC300 合并；分组留出 log10 q_peak GP R²=0.91；0.2 MPa 留出折因失去全部排水数据，覆盖率 0.59–0.64（外推失败案例） | `assets/reports/open_dem_training_2026-12-12.json` |
| 实测目标与域缺口 | 01 砂 / 03 堆石 / 04 砂岩的 E、强度多数低于 PFC300 响应域（E 最小值 2.80 GPa）；PFC300 不能直接标定这些材料，需要新的土尺度 PFC 扫描（约 0.01–1 GPa、0.02–20 MPa） | `assets/reports/experimental_targets_2026-12-12.json` |
| 能力短板 | 非线性代理比较（已有 v2 脚本但未注册化）、全局敏感性、BO/主动学习、多目标 Pareto、可解释性、真实 PFC 闭环均 `NOT_IMPLEMENTED` / `PLANNED` | `SKILL.md` 能力表、CV-06 §9、CV-09 §12 |
| 测试现状 | 发布包不含 CV 开发期 `tests/`；本仓库检出目录 `tests/` 下无 CV 专属测试文件（仅有 `test_cv_inspect_missing_channels.py`）。各 PR 需恢复/新增对应回归测试，并以可执行脚本作为安装版验收 | 仓库检查 |

> 注：用户材料中引用的“ν R²=0.4655、强度 R²=0.5759”对应二次面基线；分组感知 v2 已把 ν/强度分别提到 0.676/0.7145（换用 RBF 核岭 + full10）。同时设计审计指出这两者仍受共线性限制，不能据此宣称 ν/强度可辨识。

### 0.2 2026-12-16 原型基线（只作为工程起点，不代表满足 R2 全部条款）

| 项 | 已产出的原型证据 | 与 R2 的差距（必须显式列出） |
|---|---|---|
| PR1 敏感性原型 | `assets/reports/sensitivity_2026-12-16.json`：Morris 多 seed、Sobol 独立/经验边缘重采样、共线性诊断、PR0 SVD 交叉核验 | 尚无 Shapley effects / 相关输入条件敏感性；交互矩阵只是高阶总份额的上界代理，不是二阶 Sobol 指数；Sobol 点估计仍做了 [0,1] 裁剪（虽有 `raw_*`），R2 验收不得按裁剪值判 PASS |
| PR2 代理基准原型 | `assets/reports/surrogate_benchmark_2026-12-16.json`、`model_registry_2026-12-16.json`：6 张 ModelCard、5 seed 分组 70/30、内层分组 CV、conformal90 | conformal 由内层分组 CV 预测构造，尚未使用与模型选择相互独立的校准分组；尚无 `MODEL_GENERALIZATION_STATUS`；尚无严格复杂度门槛与跨环境序列化兼容测试 |
| PR3 模型无关反演原型 | `assets/reports/pr3_inversion_benchmark_2026-12-16.json`：quadratic 与 RBF 核岭双模型、12/12 命中、等效解、多模型范围对比 | 尚无预测不确定性惩罚项 J₂ 与 λ 规则；无参数尺度归一化专项测试；结构自由度仍主要报 n−m，未把有效秩 `n−rank(J)` 作为主判据；多起点聚类稳定性报告未完整 |
| PR4 离线 BO 原型 | `assets/reports/bo_benchmark_2026-12-16.json`：`OFFLINE_PSEUDO_ORACLE`，EI/PI/UCB vs random/LHS，η=0.618（90% CI 0.469–0.762）；`real_pfc_efficiency_status=NOT_RUN` | 采集函数当前从模型 `predict()` 的 uncertainty 字段取不确定性（原型来自代理区间/残差），尚未按“概率预测分布 vs conformal 区间”分型并设置适用性守卫；报告只有 η，未给出 Speedup；离线/真实效率标签需制度化 |
| PR5/PR6 | 尚未实现 | 按本修订稿设计 |

---

## 1. 总体架构（六层职责与现有模块的映射）

| 层 | 职责 | 接入的现有代码 |
|---|---|---|
| L1 标定任务定义 | 材料 / 模型条件指纹 / 目标宏观指标 / 容差 / 权重 / 参数边界 | `s4_contracts.py`（`ModelCondition`、`MacroTarget`、`MicroParameter`）、`s4_calibration.py` C1–C5、`modules/mapping.py`、`modules/negotiation.py` |
| L2 敏感性与可辨识性 | 独立输入 Morris/Sobol、相关输入 Shapley/条件敏感性、Jacobian/SVD 与五问 | `pr0_audit.py`、`s4_identifiability.py`、`modules/sensitivity.py`、`modules/identifiability.py` |
| L3 代理模型选择与注册 | RSM / RBF / GP / 树集成 / 神经网络 / Stacking，统一接口 + 模型卡 + 泛化状态 | `surrogate.py`、`modules/calibration.py`（`train_surrogate` / `predict_response` / `recommend_candidates`） |
| L4 智能反演与优化 | 约束反演、等效解聚类、BO / 主动学习、多目标 Pareto、可解释性 | `inverse.py`、`s4_next_experiment.py`、`modules/calibration.py` |
| L5 真实 PFC 验证 | 候选 → 授权 → HL 运行 → SV 指标 → CV 误差 | CV 仅生成请求与核验结果；执行归 IT/HL，指标归 SV |
| L6 闭环更新 | 结果入库、模型更新/失效、标定报告 | `spec_contracts.py`、`s4_calibration.py` C6–C8、`cv_calibrate.py`、`workflow/` |

**两个计算过程的硬隔离：** L3/L4 中的代理评估只在本地低成本进行；L5 只对筛选出的少量候选执行正式 PFC 仿真，并按现有授权、运行记录与证据核验机制入账。任何优化迭代都不得自动触发 PFC。

**训练端与运行端隔离：** 训练脚本与 PFC 内置 Python 运行端分离；核心 `pfc_calibration` 不得因可选科学计算依赖缺失而导入失败；跨 Python 环境只传递带 schema 版本号的数值模型文件（JSON/npz），不得依赖 pickle 兼容性（详见 §9）。

**状态与证据契约（本方案新增能力必须使用的标签）：**

```
SURROGATE_PREDICTED   仅代理模型预测 / 反演候选，is_calibration_result=false
PFC_VERIFIED          有真实 tool_task_id + data_ref + 指标哈希的真实运行结果
SCIENTIFICALLY_VALIDATED  在独立工况上按预先登记的验证协议通过验收（CV-07）
```

**分析空间与结论标签（R2 新增）：**

| 分析空间 | 允许方法 | 可以回答的问题 | 不得回答的问题 |
|---|---|---|---|
| 独立参数空间 | Morris、Saltelli/Jansen Sobol、二阶 Sobol | “在声明的独立参数盒内，代理曲面对方差的分解” | 实际相关扫描数据中的独立贡献；物理因果 |
| 相关参数空间 | Shapley effects、条件敏感性（以条件分布/经验联合分布采样） | “在相关输入分布下，各参数对预测方差的公平分配/条件贡献” | 无条件的因果贡献 |
| 参数反演空间 | Jacobian/SVD、有效秩、等效解集合 | “在给定模型与观测通道下，哪些参数方向可被约束” | 真实 DEM 结构可辨识性保证 |

---

## 2. PR 总览与依赖

| PR | 名称 | 主要产出 | 依赖 | 验收重点 |
|---|---|---|---|---|
| CV-PR1 | 敏感性与可辨识性升级 | 独立输入 Morris/Sobol、相关输入 Shapley/条件敏感性、真实二阶交互、与 Jacobian/SVD 一致性 | 现有 `pr0_audit.py`、`s4_identifiability.py`、PFC300 + 分组元数据 | 三空间结论分开；保留 raw 估计与 CI；不把敏感当可辨识 |
| CV-PR2 | 多代理模型基准与注册 | 统一代理接口、模型卡/注册表、嵌套分组验证、独立校准、泛化状态、复杂度门槛 | PR1（特征/可辨识性诊断作为输入，但不等待 PR1 冻结即可搭基础设施） | 外层测试隔离；模型选择/校准/评价不泄漏；四类模型公平比较；`predicted` 标签与域防护 |
| CV-PR3 | 宏观目标驱动的逆向参数反演 | 模型无关约束反演、候选集合、不确定性感知 J₂、尺度归一化、有效秩与多解稳定性 | PR2 | 伪 oracle 复现 Level 2 指标；输出永远是候选集合；`n−rank(J)` 局部自由度 |
| CV-PR4 | 贝叶斯优化与主动学习 | 适用条件明确的 EI/PI/UCB、区间型保守采集、批量选择、停止规则、公平离线效率协议 | PR2/PR3 | 离线效率可复现；η 与 Speedup 双报；离线/真实效率不混用；域外不推荐 |
| CV-PR5 | 多目标 Pareto 与可解释性 | Pareto 候选集、固定参考点超体积、非支配档案、硬约束分离、SHAP/PDP、多维可辨识性报告 | PR3/PR4 | 不掩盖关键指标超差；参考点固定；模型归因不等于物理因果 |
| CV-PR6 | 真实 PFC 闭环验证与数据回流 | 候选→授权→HL→SV→CV 全链路、运行质量分类、预注册独立验证协议、数据回流 | PR3–PR5 + IT/HL/SV 接口 | 真实引擎 E2E；三级状态严格分离；失败运行不回流；独立验证协议预注册 |

---

## 3. CV-PR1 — 敏感性与可辨识性升级

### 3.1 算法来源与要解决的问题

- 对应文献思路：Morris 筛选 + RSM 降维（Powder Technology 2027-02-28 条目，按编写日期尚未正式发表，仅作方法参考，出版状态与元数据见 `algorithm_sources.md` 待核验条目）、BP-RIP-Opt 的互信息/Spearman/回归权重敏感性、经典方差分解与相关输入敏感性方法，以及仓库既有 Jacobian/SVD（`pr0_audit.identify`）。
- 解决的问题：回答“ν 与峰值强度预测能力不足，究竟是数据覆盖、参数耦合、模型形式，还是不可辨识”，并把参数筛选从“简单相关系数”升级为**带输入分布声明、带不确定性的敏感性 + 可辨识性诊断**。

### 3.2 数学模型（R2 修订）

#### 3.2.1 三种分析模式（必须显式选择并报告）

| 模式 | 输入分布 | 方法 | 输出用途 |
|---|---|---|---|
| `independent_box` | 在声明的参数边界 `[l_i,u_i]` 内独立取值（`uniform_box`） | Morris 基本效应 + 标准 Sobol 一阶/总效应 + 真实二阶项 | 参数盒内的理论敏感性（代理曲面） |
| `correlated_observed` | 经验联合分布 / 分组条件分布（`observed_distribution`） | Shapley effects 或条件敏感性；共线性诊断 | 当前扫描设计内的贡献分配；**不得用标准 Sobol 的一阶/总效应冒充** |
| `inverse_identifiability` | 不适用（模型局部/全局 Jacobian） | Jacobian/SVD、有效秩、条件数、等效解 | 哪些参数方向能被给定观测约束；**不得由高敏感直接推出可辨识** |

`uniform_box` 与 `observed_distribution` 是两种显式输入模式；其中 `observed_distribution` 在 R2 中仅作为**相关输入分析模式**的输入，禁止继续用标准 Sobol 指数对其作独立贡献解释。

#### 3.2.2 Morris 基本效应

在归一化参数盒 `[0,1]^d` 上，对第 i 个参数：
- 基本效应 `EE_i = (f(x + Δ e_i) − f(x)) / Δ`；
- 输出 `μ*_i = mean(|EE_i|)`（重要度）与 `σ_i = std(EE_i)`（非线性/交互指标）。
- 必须报告多 seed 排序稳定性（Kendall τ）与轨迹数；τ 低于预注册阈值时标 `MORRIS_UNSTABLE`，不得隐藏。

#### 3.2.3 标准 Sobol（仅适用于独立输入 `independent_box`）

- 一阶 `S_i = V[E(Y|X_i)] / V(Y)`；
- 总效应 `S_Ti = E[V(Y|X_−i)] / V(Y)`；
- 真实二阶 `S_ij = V_ij / V(Y)`，其中 `V_ij = V[E(Y|X_i,X_j)] − V_i − V_j`（独立输入下方差分解有效），用 Saltelli/Jansen 二阶估计量直接估计。
- **不得把 `S_Ti − S_i` 当作一般意义上的两参数交互效应 `S_ij`**：它表示参数 i 的**全部高阶交互份额之和**（`S_Ti − S_i = Σ_{j≠i} S_ij + 三阶及以上项`）。报告中若未估计真实二阶项，只能标为 `total_higher_order_share`，或对两参数给出显式保守上界代理并注明“非二阶估计”。
- 由于输入相关（PFC300 core5 有效秩≈1.46、full10≈1.55，VIF 最高 176），`independent_box` 结果只描述“若参数在盒内独立取值时代理曲面的敏感性”，不能解释为实际扫描数据中的独立贡献。

#### 3.2.4 相关输入：Shapley effects / 条件敏感性（`correlated_observed`）

- 定义特征函数（归一化解释方差）：
  `v(S) = Var(E[Y | X_S]) / Var(Y)`，其中条件期望对 `X_{-S}` 按观测数据的条件分布（或经验联合分布的最近邻/条件采样）计算。
- Shapley effect：
  `Sh_i = Σ_{S ⊆ N\{i}} [|S|! (d−|S|−1)! / d!] · (v(S∪{i}) − v(S))`。
- 在相关输入下，`v(S)` 的估计需要条件采样；必须报告条件采样方法、样本量、bootstrap 置信区间与方差分解闭合误差。若条件采样不稳定，必须降级为 `CONDITIONAL_SENSITIVITY_APPROX` 并说明局限，不能静默当作精确 Shapley 值。
- 该模式不得解释为物理因果，只描述代理模型在相关输入分布下的预测方差分配。
- 备用/对照：条件敏感性（固定部分参数时输出条件期望/方差）与分组共线性诊断（相关矩阵、VIF、PCA 有效秩、最大 |r|）；相关结构未建模时不得给出单参数独立排序结论。

#### 3.2.5 有限样本不确定性（R2 修订）

- 保留 Sobol 估计器**原始值** `raw_S_i`、`raw_S_Ti`、原始二阶项；同时报告 bootstrap 90% 置信区间、半样本 vs 全样本收敛差、样本量。
- 裁剪到 `[0,1]` 的值仅可作为展示用派生字段，**不得作为验收通过的唯一依据**；原始估计为负、`S_i > S_Ti` 或超界时，必须报告为估计噪声/收敛不足的诊断项，并说明是否扩大样本量。
- 验收门禁基于：原始估计 + 置信区间 + 收敛诊断 + 不变量违反率；不得用“裁剪后满足 0≤S≤1”宣称通过。

#### 3.2.6 可辨识性交叉核验

- 沿用 `identify()` 的 Jacobian SVD（奇异值、条件数、近零方向数）与 `s4_identifiability.IdentifiabilityEngine` 的五问；
- 输出“敏感性 vs 可辨识性”对照表：高 `μ*`/高 `S_Ti` 但近零奇异方向对应的参数必须判为 `SENSITIVE_BUT_NOT_IDENTIFIABLE`；
- 必须报告共线性诊断与有效秩，注明“敏感 ≠ 可辨识”。

### 3.3 代码集成位置

- 新增/扩展 `skills/pfc-calibration-validation/scripts/pfc_calibration/sensitivity.py`：
  - `morris_screen(...)`（已有原型，补多 seed 稳定性字段）；
  - `sobol_indices(...)`（独立输入；保留 raw + CI + 收敛；新增真实二阶项）；
  - `conditional_sensitivity(...)` / `shapley_effects(...)`（相关输入；条件采样与不确定性；新增）；
  - `interaction_matrix(...)`（区分 `second_order` 与 `total_higher_order_share`，不再把上界代理命名为二阶交互）；
  - `identifiability_cross_check(...)`（调用 `pr0_audit.jacobian_at` / `identify`）。
- 扩展 `scripts/pfc_calibration/modules/sensitivity.py` 与 `identifiability.py`：暴露 `global_sensitivity()`、`conditional_sensitivity()`、`identifiability_report()`；结果写入 `CalibrationProject.record(...)`。
- 新增/更新可执行脚本 `scripts/cv_sensitivity_report.py`，按数据体系分别输出 `assets/reports/sensitivity_<date>.json`（不得合并 PFC300 与 Yade/实测）。
- 更新 `pr0_audit.py` 仅复用已有共线性/Jacobian 诊断函数，不重写。

### 3.4 输入输出契约

**输入：** 数据体系标识 + 数据哈希；参数名/边界/单位；目标宏观响应列表；分析模式（`independent_box` / `correlated_observed` / `inverse_identifiability`）；输入分布模式（`uniform_box` / `observed_distribution`）；分组元数据 `training/PFC300_metadata_v1_0.csv`；代理模型或可调用正向函数；随机种子；预算（轨迹数 / 基础样本数 / 条件采样数）；预注册阈值。

**输出：**
- 每个参数的 `μ*`、`σ`、`S_i`、`S_Ti`、真实 `S_ij`（若估计）、Shapley effect 或条件敏感性、bootstrap CI、收敛诊断、原始估计与裁剪状态；
- 参数交互矩阵（明确标注 `second_order` / `total_higher_order_share` / `pairwise_upper_bound` 之一）；
- 共线性诊断（相关矩阵、VIF、PCA 有效秩、最大 |r|）；
- 筛选后的推荐标定参数集；
- 与 SVD/条件数的对照及 `SENSITIVE_BUT_NOT_IDENTIFIABLE` 标记；
- 输入分布与范围声明、`method_version`、`model_id`（若基于代理）、`data_hash`、诚实标签（`TESTED_NOT_REAL_ENV` 等）。

### 3.5 数据要求

- 先对 PFC300 运行（300 条 + 分组元数据），结论限定在“数值 PFC 扫描域”；不得外推到真实岩石材料。
- `correlated_observed` 必须使用联合分布/条件采样，不得把独立边缘重采样当作相关输入敏感性。
- 若直接对真实 PFC 调用做敏感分析，必须走 L5 授权闭环，成本记入预算，不自动执行。
- 不同数据体系各自产出报告，不合并样本、不共享代理。

### 3.6 验收指标（R2 修订）

- Morris 参数重要性排序在 seed 重复间 Kendall τ ≥ 0.8（或给出预注册阈值下的不稳定性说明与扩大轨迹计划）。
- Sobol（仅 `independent_box`）：
  - 原始估计、90% CI、半样本收敛差全部输出；
  - 不变量检查按原始估计 + CI 诊断报告，裁剪值不得单独作为 PASS 依据；
  - 若原始负值/超界值出现比例超过预注册阈值或 CI 宽度过大，状态为 `CONVERGENCE_INSUFFICIENT`，不得写成 PASS。
- 相关输入模式：
  - 必须输出 Shapley effects/条件敏感性、条件采样方法、样本量与 CI；
  - 与独立输入模式给出的排序差异必须显式呈现；
  - 共线性诊断完整；不得用标准 Sobol 一阶/总效应给出相关数据结论。
- 交互项：必须区分真实二阶 `S_ij` 与 `S_Ti − S_i` 总高阶份额；若仅输出上界代理，字段名与报告文字必须明确标注“非二阶估计”。
- 与 PR0 现有 SVD 结论一致：core5 近零方向仍被检出；不一致处必须显式列为诊断项，不得静默修正。
- 报告明确写出 `input_mode`、分析模式与共线性限制；不得出现“参数 X 对 Y 有因果关系”式表述。
- 输出可作为 PR2 特征筛选与 PR3 参数子集/约束的输入（可追溯引用）。

### 3.7 回归测试

- 新测试（历史命名惯例 `tests/test_sensitivity.py`）：
  - 已知解析函数（`f = x1 + 2*x2`、含真实交互 `f = x1*x2`）的 Morris/Sobol 一阶、总效应、二阶项在容差内复现；
  - 相关输入合成数据（如 `x2 = x1 + ε`）上，Shapley effects 与条件敏感性能给出合理分配并报告不确定性；标准 Sobol 被禁止用于该模式；
  - raw 估计、CI、收敛诊断字段存在；负估计与裁剪状态被正确报告（不得因为裁剪而 PASS）；
  - `interaction_matrix` 明确区分 `second_order` 与 `total_higher_order_share`；
  - 可辨识性交叉核验对已知秩亏模型返回近零方向（复用 `test_pr0_audit` 风格）；
  - 确定性：固定 seed 结果逐字节一致。
- 可执行验收：`python skills/pfc-calibration-validation/scripts/cv_sensitivity_report.py --dataset PFC300` 生成报告并在 JSON 内含上述字段。

---

## 4. CV-PR2 — 多代理模型基准与注册（Surrogate Ensemble）

### 4.1 算法来源与要解决的问题

- 对应文献思路：XGBoost-SVR 集成（Particuology 2026，元数据与 DOI 待核验，见 `algorithm_sources.md`）、GP-LHS（Computers and Geotechnics 2025，待核验）、BP 神经网络代理；仓库已有 `train_surrogate_v2.py`（二次岭 / RBF 核岭 / GP，分组 5 seed + conformal）与 `cv_surrogate_ab.py`。
- 解决的问题：把一次性比较脚本升级为**可注册、可比较、可选择、可失效、带泛化边界声明**的代理模型体系，让不同响应选择不同模型，而不是默认神经网络或单一 RSM。

### 4.2 数学模型与模型库（R2 修订）

#### 4.2.1 统一正向接口

`fit(X, y) -> model`，`predict(x) -> {response: (mean, interval, domain_status, generalization_status)}`，并暴露 `feature_ranges`、`training_data_hash`、`group_split_hash`、`condition_fingerprint`、`model_version`、`schema_version`。

#### 4.2.2 基线模型（由简到繁）与复杂度门槛

1. **二次响应面**（现有 `surrogate.py`）——低维基线与可解释系数；默认基线。
2. **岭回归二次/多项式**（标准化特征）——解决共线性稳定性。
3. **RBF 核岭 / Gaussian Process**——小样本非线性 + 不确定性（GP 后验区间需经校准与适用性检验后才可作报告区间）。
4. **ExtraTrees / RandomForest**（非线性基线 + 置换重要性）。
5. **XGBoost**（可选依赖，仅训练脚本层使用；缺失时 `MODEL_UNAVAILABLE`）。
6. **多输出 MLP / BP 神经网络**（小网络、早停、seed 集成；仅满足复杂度门槛时启用）。
7. **Stacking / 集成**（按内层分组 CV 权重；模型间分歧作为不确定性来源之一，不得伪称概率分布）。

**复杂度门槛（R2 新增，防止把 300 条、有效秩≈1.5 的数据训练成过复杂模型）：**
- 任何高于二次/岭基线的模型族，必须在外层分组验证中相对基线给出预注册的改进幅度（跨 seed 一致），且校准集覆盖率与区间宽度不劣化；
- 必须报告 `effective_rank`、样本数、特征数、模型有效自由度/参数量与 `n_eff` 的比例；复杂度超过预注册上限（按数据体系的样本量与有效秩设定）时必须拒绝注册为最佳模型，即使随机划分 R² 很高；
- 若“随机划分高、分组留出明显下降”，必须标 `GROUP_GENERALIZATION_FAIL`，不得注册为优秀模型；
- 复杂度阈值在基准运行前写入协议文件并锁定，不得看完结果再调。

#### 4.2.3 数据角色与防泄漏协议（R2 核心修订）

**外层分组验证（按 `group_id`，5 seed，70/30）** 中：

```
外层训练集（70% 组）
├── 内层开发集（组级再分，建议 70% 外层训练组）
│   └── 内层分组 K 折 CV：仅用于模型选择 + 超参数搜索
│   └── 在开发集上重拟合最终候选模型
└── 独立校准集（组级再分，建议 30% 外层训练组）
    └── 仅用于 conformal 区间校准（不参与模型选择/超参）
外层测试集（30% 组）
└── 仅用于最终性能评价（不参与任何模型选择、超参或区间校准）
```

- 模型选择、超参数搜索、区间校准和最终测试必须严格分离；若样本量不足以支持独立校准集，必须使用嵌套分组交叉验证/交叉 conformal 并证明每一折的模型选择不接触该折校准残差，同时标记 `SMALL_SAMPLE_CALIBRATION` 并报告不确定性。
- 外层测试集在最终评价前不得被读取用于任何决策；每次实验记录数据角色哈希与分组哈希。
- 现有官方 180/60/60 非分组划分只作历史基线，不作为 R2 的主评价。

#### 4.2.4 不确定性语义

- **报告区间**：优先使用独立校准集（或经证明无泄漏的嵌套交叉 conformal）构造的分组 conformal 区间，目标名义覆盖率 90%。
- **覆盖评价**：同时报告名义目标、实际覆盖率点估计、样本量、覆盖率置信区间（如 Clopper–Pearson/bootstrap）、平均区间宽度、按组覆盖率、失败组清单。
- **不再把“覆盖率落在一个固定 0.82–0.98 区间”当作唯一验收判据**：该区间仅作监测提示；门禁依据预注册的覆盖率 + 区间宽度 + 分组覆盖综合判定，对样本量小导致 CI 过宽的情况标 `LOW_SAMPLE_CALIBRATION` 而不是静默 PASS。
- **GP 后验不确定性**：仅作内部诊断或经适用性检验后作为“概率预测分布”的来源；其区间偏窄不能说明 conformal 已解决分布外不确定性。
- **conformal 的性质边界**：conformal 只在校准集与测试集可交换（同分布/分组交换）时提供有限样本边际覆盖；不是完整概率分布，不保证 OOD 覆盖，也不提供条件覆盖保证（除非使用分组条件 conformal 并单独验证）。

#### 4.2.5 `MODEL_GENERALIZATION_STATUS`（R2 新增）

在 `ModelCard`、预测输出和报告中必须显式给出：

| 状态 | 判定含义 |
|---|---|
| `IN_DOMAIN` | 预测点位于训练特征范围内，且条件指纹/数据体系匹配 |
| `GROUP_GENERALIZATION` | 留出组（而非仅留出样本）上的评价；用于声明跨组泛化能力 |
| `OUT_OF_DOMAIN` | 预测点超出训练特征范围或触发外推阈值 `HIGH_EXTRAPOLATION` |
| `DISTRIBUTION_SHIFT` | 输入分布/条件指纹相对训练数据发生显著变化（如不同围压/材料体系/统计检验拒绝同分布） |

该状态必须与指标并列输出，避免把随机划分的高 R² 误认为跨材料泛化能力。

#### 4.2.6 模型选择规则

按响应分通道选择；门禁沿用 v2 阈值——E：R²≥0.99 且 NRMSE≤0.02；ν：R²≥0.5 且 RMSE≤0.08；峰值强度：R²≥0.6 且 NRMSE≤0.15；conformal 覆盖率按 §4.2.4 报告与判定（保留原 0.82–0.98 为监测带，不作为唯一判据）。任一不满足则该通道标 `FAIL`，不得用总分掩盖。

**可辨识性前提：** 模型选择结果必须同时附带 PR1 的共线性/有效秩诊断，注明“高精度不等于可反演”。

### 4.3 代码集成位置

- 新增 `scripts/pfc_calibration/model_registry.py`：
  - `ModelCard`（model_id、dataset_id、data_hash、group_split_hash、condition_fingerprint、pfc_version、dimension、contact_model、feature_names、response_names、feature_ranges、hyperparams、metrics、calibration（method/calibration_group_hash/target_coverage/sample_size/coverage_ci/interval_width/per_group_coverage）、effective_rank、complexity（params/effective_dof/n_eff）、generalization_status、status、schema_version、created_at）；
  - `register_model` / `load_model` / `list_models` / `invalidate_model`（触发条件：条件指纹变化、数据哈希变化、跨体系、真实结果显著分歧、覆盖率异常、分布漂移）；
  - 统一预测适配器，保证现有 `SurrogateModel.predict()` 返回的 `SurrogatePrediction` 字段不变（`verification_status=NOT_RUN`、`is_calibration_result=False`）。
- 新增/改造训练脚本：`scripts/train_surrogate_benchmark.py`（统一读取 `training/PFC300_metadata_v1_0.csv` 分组，5 seed 外层分组 70/30；外层训练组再分为内层开发集与独立校准集；开发集内做内层分组 CV 选参；校准集做 conformal；输出 `assets/reports/surrogate_benchmark_<date>.json`）；`train_surrogate_v2.py`、`cv_surrogate_ab.py` 保留为历史基线或被统一入口调用。
- 扩展 `scripts/pfc_calibration/modules/calibration.py`：`train_surrogate()` 支持 `model_family` 参数与注册；新增 `load_registered_model(model_id)`、`compare_surrogates()`。
- 依赖策略：核心 `pfc_calibration` 保持标准库/现有 numpy 可运行；sklearn/xgboost/shap 等仅在训练脚本中按可选依赖导入，缺失时明确报 `MODEL_UNAVAILABLE` 而不是崩溃。训练端与运行端分离；跨环境模型文件使用带 `schema_version` 的 JSON/npz 数值载荷；不依赖跨 Python 版本 pickle。

### 4.4 输入输出契约

**输入：** 数据集文件 + SHA-256 + 保真标签 + 分组元数据；模型条件（PFC 版本/2D-3D/接触模型/颗粒生成规则/参数空间）；特征集与响应集；拆分策略（`SplitStrategy`，必须分组）；seed 列表；超参搜索空间；复杂度门槛；门禁阈值；预注册协议文件。

**输出：** 每模型/特征集/响应在外层测试集的分组指标（R²、RMSE、MAE、bias、NRMSE、p95）；独立校准集上的 conformal 覆盖率（点估计 + CI + 样本量）、区间宽度、按组覆盖；`MODEL_GENERALIZATION_STATUS`；复杂度与有效秩；最佳模型选择与理由；`ModelCard` 注册条目；诊断（特征重要性/系数）；落盘报告。

### 4.5 数据要求

- 只用同一数据体系内部数据训练与评估；PFC300、Yade DEM、未来真实 PFC 扫描各自独立注册。
- 必须使用 `group_id` 分组拆分；`spec_contracts.assert_no_group_leakage` 作为硬守卫；现有官方划分的跨 split 近重复组不得再使用。
- 校准集、开发集、测试集在组级别互不重叠；记录各集合组哈希。
- 真实结果回流前需通过质量审核（PR6），未审核数据不得进入训练集。

### 4.6 验收指标

- 复现 v2 报告的门禁结果（或给出有解释的差异），报告包含每个响应的最佳模型与指标；E 通道保持 R²≥0.99。
- 全部模型在相同外层分组拆分、同一批 seed、同一独立校准协议下比较；测试断言失败即失败。
- 训练/选择/校准/测试四类数据角色哈希互不重叠（测试断言）；外层测试集未被用于选择或校准。
- 报告完整给出 conformal 覆盖率、样本量、覆盖率置信区间、区间宽度、按组覆盖；`LOW_SAMPLE_CALIBRATION` 与覆盖率异常被显式标记。
- 注册表可序列化/反序列化；旧版 `SurrogateModel` JSON 向后兼容加载；带 schema 版本号的数值模型跨环境加载测试通过；可选依赖缺失返回 `MODEL_UNAVAILABLE`。
- 预测输出保持 `verification_status=NOT_RUN`、`is_calibration_result=false`、`is_independent_validation=false`；超域预测被 `HIGH_EXTRAPOLATION` / `OUT_OF_DOMAIN` 排除推荐。
- 复杂度门槛生效：超出数据信息量的复杂模型不得注册为最佳；随机/分组性能差距触发 `GROUP_GENERALIZATION_FAIL`。
- ν/强度通道：若新模型仍未达到门禁，如实保留 `FAIL` 并关联 PR1 的可辨识性根因分析，不得删掉该通道或放宽阈值。

### 4.7 回归测试

- `tests/test_model_registry.py`（或并入现有代理测试）：
  - 注册/加载/失效触发条件；
  - 分组泄漏守卫（与 `test_spec_contracts` 一致）；
  - 数据角色互不重叠断言与外层测试隔离测试；
  - 旧模型 JSON 兼容与 schema 版本检查；
  - 预测诚实标签不变；
  - 独立校准集 conformal 覆盖率在合成已知分布上报点估计 + CI；
  - `MODEL_GENERALIZATION_STATUS` 四状态判定；
  - 复杂度门槛拒绝过复杂模型；
  - 可选依赖缺失时清晰降级 `MODEL_UNAVAILABLE`。
- 可执行验收：`python skills/pfc-calibration-validation/scripts/train_surrogate_benchmark.py`、`python skills/pfc-calibration-validation/scripts/verify_surrogate_training.py`。

---

## 5. CV-PR3 — 宏观目标驱动的逆向参数反演

### 5.1 算法来源与要解决的问题

- 对应文献思路：BP-RIP-Opt 的“代理模型 + 反向输入传播/逆向优化”；仓库已有 `inverse.py` 的多起点投影 LM 与 `s4_identifiability` 的等效解/补偿诊断。
- 解决的问题：让 CV 真正从“正向预测工具”升级为“目标驱动标定候选生成器”，并诚实输出**候选集合**而非唯一解；代理预测误差必须进入目标函数与不确定性报告。

### 5.2 数学模型（R2 修订）

#### 5.2.1 目标函数

- 归一化逐通道误差：`e_i(θ) = (F_i(θ) − Y_i*) / s_i`，`s_i` 为目标容差或独立校准集/分组 CV 的 RMSE（须在报告中固定来源）。
- 第一层残差目标：`J_1(θ) = Σ_i w_i ρ(e_i(θ))`，`ρ` 取平方或 Huber；硬约束通道以约束而非权重处理；参数物理边界 `l ≤ θ ≤ u`；代理域约束；模型条件指纹匹配。
- 第二层不确定性感知目标（R2 新增）：
  `J_2(θ) = J_1(θ) + λ U(θ)`
  - `U(θ)` 必须是**经验证的不确定性度量**或明确标注的保守惩罚项：
    - 多模型集成：归一化模型间预测分歧（如跨模型预测标准差/`s_i` 或极差/`s_i`）；
    - conformal 区间：区间半宽只能作为**保守区间型惩罚**，不得称为“标准差”或具有已知概率分布；
    - GP 后验：仅在经过校准/覆盖检验且适用域内时作为概率性不确定性来源，并记录其校准依据。
  - `λ ≥ 0` 的取值、量纲归一化与对 λ 的敏感性分析必须预注册并报告；不得用 λ 人为制造唯一解或掩盖模型分歧。
- 求解器：可微代理（二次面/RBF/GP 均值）解析或数值梯度 + 投影 Gauss-Newton/LM；非可微/树集成/集成模型采用多起点差分进化或 CMA-ES 类黑盒搜索（PR4 复用）；所有模型经 `ForwardModelAdapter` 统一。

#### 5.2.2 参数尺度归一化（R2 新增）

- 优化变量统一变换到归一化空间：`z_j = (θ_j − l_j) / (u_j − l_j)`（或等价标准化），梯度/步长/聚类距离均在归一化空间计算；报告同时给出物理单位值。
- 反演必须验证不同参数量纲下结果一致（测试项），避免大数值参数主导梯度。

#### 5.2.3 约束、结构自由度与有效秩（R2 修正）

- `n−m` 只作为**结构欠定性的计数下界**：`n` 参数、`m` 观测通道时，光滑映射一般不可能单射，解集至少存在 `n−m` 维自由度；该结论需在正则性条件（映射光滑、通道独立）下陈述。
- 局部有效自由度必须基于 Jacobian 有效秩：
  `d_local = n − rank_eff(J(θ))`
  其中 `rank_eff` 由相对奇异值阈值（相对于最大奇异值，阈值预注册）确定；报告奇异值谱、条件数、近零方向、`d_local` 与 `n−m` 的差异。局部秩亏或非光滑处必须标注正则性限制，不能只用 `n−m` 代替局部分析。
- 参数边界、代理域、模型条件约束均作为硬约束；不可辨识方向输出可行区间/集合，不输出伪唯一值。

#### 5.2.4 多模型与解集输出

- 同一目标分别用注册表中多个合格模型反演，比较候选集合的交集/差异与参数范围；差异大时降低置信度并标 `MODEL_DISAGREEMENT`。
- 多起点反演结果做聚类（归一化参数空间距离，连接阈值预注册）与稳定性分析：报告簇数、各簇大小、簇中心、簇间范围、跨 seed 簇结构与中心漂移；不得只给单次最优解。
- 每个候选输出：参数、预测响应、逐通道误差、域状态、是否收敛、局部 Jacobian 奇异值/有效秩、可行参数范围、模型间分歧、不确定性、诚实标签。

### 5.3 代码集成位置

- 扩展 `scripts/pfc_calibration/inverse.py`：
  - 抽象 `ForwardModelAdapter`，使 `invert()` 接受任意拥有 `predict`/`feature_ranges` 的注册模型；
  - 保留现有 `InversionSpec`、`Solution`、`InversionResult` 字段与诚实标签（`data_status="inverted_candidate"` 等）；
  - 新增 `invert_multi_model(...)`、`cluster_solutions(...)`、`identifiability_from_solutions(...)`、`local_identifiability_report(...)`（含有效秩/局部自由度）、`uncertainty_penalty(...)`（J₂，R2 新增）。
  - `structural_underdetermination(...)` 明确标注“计数下界，需正则性条件”；新增 `local_effective_dof(...)`。
- 扩展 `scripts/run_level2_inversion.py` 为新接口的基准入口（保持旧报告可复现）；新增 `scripts/cv_invert.py` 或接入 `scripts/cv_calibrate.py` 的命令行入口。
- 扩展 `modules/calibration.py`：`invert_targets(targets, weights, bounds, model_id, ...)`，结果写入 `CalibrationProject.record`；与 `s4_identifiability` 诊断联动。

### 5.4 输入输出契约

**输入：** 注册模型 `model_id`（必须含数据哈希与域范围）；目标宏观值 `Y*` 及容差/权重/角色（标定 vs 验证，验证目标隔离）；正规化后的参数边界；`n_starts`、`max_iter`、`accept_error`、`seed`；允许的通道集合；不确定性来源与 `λ`（若启用 J₂）；预注册的聚类与有效秩阈值。

**输出：**
- 候选参数集合（每个候选：参数、预测响应、逐通道误差、域状态、是否收敛、局部 Jacobian 奇异值/有效秩/局部自由度、可行参数范围、模型间分歧）；
- 等效解簇及簇稳定性；
- 每参数可辨识性判定；
- 结构欠定性：`n−m` 计数下界与 `n−rank_eff(J)` 局部估计并列；
- 不确定性/分歧诊断；
- 全部候选带 `inverted_candidate` / `is_calibration_result=false` / `is_independent_validation=false` / `verification_status=NOT_RUN`；
- 若目标超出代理响应域，显式返回 `OUT_OF_DOMAIN`。

### 5.5 数据要求

- 反演必须绑定到注册模型的数据体系与特征范围；不得跨数据体系复用模型。
- 伪 oracle 基准只使用 PFC300 的**分组清洁留出**目标；真实实测目标（`assets/reports/experimental_targets_2026-12-12.json`）在与新 PFC 扫描域匹配前不得直接运行反演并宣称可用；若运行只能作为域外诊断。
- 验证工况目标不得进入反演目标集合（目标隔离守卫）。

### 5.6 验收指标

- 伪 oracle 基准复现或优于现有 Level 2：响应命中率、生成参数覆盖率、等效解率、解集 STABLE 判定、结构自由度、与 PR0 一致率均输出并可对比；旧报告不改写，只做并列引用。
- 新模型适配后结果至少有 2 个代理模型（如二次岭 / RBF）对照；候选排序/集合在 seed 重复间稳定（报告簇数、中心漂移与覆盖变化）。
- 不变量：
  - `n参数 > m观测` 时结构自由度至少 `n−m` 的计数下界不被静默隐藏；
  - 局部自由度按 `n−rank_eff(J)` 报告，并与 `n−m` 并列；
  - 所有输出保留诚实标签。
- J₂ 验收：启用 λ 时报告 λ 敏感性、目标误差与模型分歧变化；不得通过增大 λ 把多解压成伪唯一解；conformal 区间只作为保守惩罚且字段标注清楚。
- 参数尺度归一化测试通过：量纲缩放不改变归一化后的反演结论。
- 域外目标返回 `OUT_OF_DOMAIN`；不得根据 E 单一通道声称整套参数可标定。

### 5.7 回归测试

- 扩展/恢复 `tests/test_inverse.py` 风格：
  - 解析梯度 vs 数值梯度；
  - 多起点与投影边界；
  - 等效解检测；
  - 单通道消融；
  - 诚实标签；
  - 模型适配器接口与多模型分歧测试；
  - 参数尺度归一化不变性；
  - J₂ 惩罚在合成多模型分歧场景中的方向与 λ 敏感性；
  - `n−rank_eff(J)` 与 `n−m` 在秩亏/满秩合成 Jacobian 上的区别；
  - 多起点聚类稳定性（固定 seed 可复现）。
- 可执行验收：`python skills/pfc-calibration-validation/scripts/run_level2_inversion.py [--pr3]` 与 `python scripts/cv_calibrate.py`（若集成 CLI）。

---

## 6. CV-PR4 — 贝叶斯优化与主动学习（降低真实 PFC 调用）

### 6.1 算法来源与要解决的问题

- 对应文献思路：GP-LHS + IDBO 代理辅助群体优化、两阶段代理 + 贝叶斯优化（GBM 多矿物）；仓库已有 `surrogate.recommend_candidates` 的 EI、`s4_next_experiment.NextExperimentEngine` 的信息增益评分与“补偿/等效解强制新增观测”。
- 解决的问题：在真实 PFC 单次计算昂贵的条件下，用采集函数和主动学习决定下一次试算，减少无信息试算；同时保证不可辨识时不去扩大盲目搜索。

### 6.2 数学模型（R2 修订）

#### 6.2.1 采集函数适用条件（R2 核心修订）

| 不确定性来源 | 允许的采集策略 | 禁止的做法 |
|---|---|---|
| 经过校准与适用性检验的 GP 预测分布（概率性预测，`PROBABILISTIC_PREDICTIVE`） | EI / PI / UCB，使用校准后的预测均值与标准差；在适用域内并记录校准证据 | 用未经校准的 GP 后验 σ 直接做 EI；超域仍使用 |
| 集成模型分歧（`ENSEMBLE_DISAGREEMENT`） | 集成均值为中心、集成分歧经尺度缩放作为探索项；标 `ENSEMBLE_PROXY_UNCERTAINTY`；需验证其不确定性质量 | 把分歧直接冒充高斯 σ 或概率分布 |
| 仅有 conformal 区间（`CONFORMAL_INTERVAL`） | **基于区间的保守采集策略**：如区间误差上界 `e_ucb = |μ−Y*| + h`（保守）或误差下界 `e_lcb = max(0, |μ−Y*| − h)`（探索），按预注册策略选择；标 `INTERVAL_BASED_CONSERVATIVE` | 把 conformal 半宽 `h` 当作高斯标准差计算 EI/PI/UCB；声称概率保证 |
| 无有效不确定性 | 仅按预测误差/可行性打分或补采样，标 `NO_VALID_UNCERTAINTY` | 编造 EI/UCB |

- EI 定义沿用数值核验（闭式 vs 蒙特卡洛相对差 ≤1% 的测试要求）；PI、UCB 边界（σ→0）行为明确；UCB 在最小化目标下采用 LCB/排序方向处理并写清符号约定。
- 批量选择：Kriging Believer / 贪心去相关（同一批候选避免参数空间过近）；每批上限由预算与授权决定；域外/硬约束候选先过滤。
- 成本感知：不同工况/维度的试算成本可不同；成本不改变采集函数的概率语义，只在预算分配层处理。

#### 6.2.2 效率指标（R2 修正）

- 定义调用比（越小越好）：
  `η = N_method / N_baseline`
- 同时报告加速比（越大越好）：
  `Speedup = N_baseline / N_method`
- 未达容差而预算耗尽的 case 按 `N = budget + 1` 截尾，并在报告中列出截尾比例；用 bootstrap 给出 90% 置信区间。
- **公平离线基准协议（必须全部满足）：**
  - 相同初始样本集合与相同初始模型/拟合协议；
  - 相同 PFC 仿真预算（或伪 oracle 调用预算）；
  - 相同目标容差与权重；
  - 相同终止条件；
  - 多随机种子重复（报告每 seed 与汇总）；
  - 相同候选池生成规则、相同域外过滤、相同目标分组清洁协议。
- **效率标签分离（R2 新增）：**
  - `OFFLINE_PSEUDO_ORACLE_EFFICIENCY`：仅用 PFC300 等留出数据模拟 oracle 的离线效率，不得描述为真实 PFC 调用节省；
  - `REAL_PFC_CALL_EFFICIENCY`：必须由 PR6 真实闭环、真实 `PFC_VERIFIED` 调用记录计算；未执行时字段值为 `NOT_RUN`。
  - 两者任何情况下不得混写为单一“效率提升”。

#### 6.2.3 停止规则

- 达到容差且独立验证待做 / 预算耗尽 / 域外无候选 / 参数不可辨识 → 输出“需新增观测”而非继续搜索（接入 `NextExperimentEngine` 的强制分支）。
- 不可辨识由 PR1/PR3 诊断触发时，不得通过继续优化搜索来制造唯一解。

### 6.3 代码集成位置

- 新增 `scripts/pfc_calibration/acquisition.py`（EI/PI/UCB、区间型保守采集、EI 蒙特卡洛核验、加权误差/不确定性、批量去相关）、`scripts/pfc_calibration/bo.py`（优化循环：候选生成 → 打分 → 选点 → 记录请求，不执行 PFC；为每个候选记录 `uncertainty_source` 与采集策略标签）。
- 扩展 `modules/calibration.py`：`recommend_next_trial()` 返回结构化试算请求（候选参数、理由、预测误差、不确定性来源、域状态、`verification_status=NOT_RUN`），交 IT 审批授权。
- 扩展 `s4_next_experiment.py`：把 `information_gain`/`parameter_uncertainty`/采集函数结果对接；保留 `compensation_detected / equivalent_solutions` 强制 `new_observation` 逻辑。
- 新增离线基准脚本 `scripts/run_bo_benchmark.py`：以 PFC300 分组清洁留出样作为离线 oracle（标注 `OFFLINE_PSEUDO_ORACLE`），比较 LHS/随机/EI/PI/UCB 的调用次数与误差，输出 `eta`、`speedup` 与 90% CI；真实 PFC 效率列为 `NOT_RUN`。

### 6.4 输入输出契约

**输入：** 注册模型 `model_id`；当前已观察真实运行记录（含 `tool_task_id`/`data_ref`，用于计算 incumbent 与更新训练集）；参数边界；目标与容差；预算（剩余 PFC 调用次数或离线 oracle 预算）；批量大小；停止规则参数；不确定性来源类型与采集函数适用性声明；预注册协议。

**输出：** 下一批候选及每候选的采集函数值、采集策略标签、不确定性来源、预测响应、域状态、选择理由；被排除候选及原因（域外/约束/不可辨识）；试算请求（交 IT，不是执行）。所有代理侧结果 `SURROGATE_PREDICTED`。

### 6.5 数据要求

- 只把 `PFC_VERIFIED`（带真实运行引用）的结果作为已观察数据更新代理；失败运行不作为物理标签；代理预测不能计入 incumbent 的真实误差（除非明确标注为离线模拟）。
- 数据必须保持分组元数据以支持分组 retrain/CV；跨数据体系不混合。
- 离线基准必须使用与训练/测试隔离的协议，不得用同一数据既训练又当 oracle 来声称泛化效率。

### 6.6 验收指标

- 采集函数数学正确性：EI 闭式 vs 蒙特卡洛相对差 ≤1%；EI 非负；排序方向正确（最小化问题按 LCB/改进方向约定并测试）；UCB/PI 的 σ→0 边界正确。
- 适用性守卫：仅有 conformal 区间时不得调用 EI/PI/UCB 的概率分支（测试断言），必须走区间保守策略并带标签；未经校准的 GP 后验不得作概率分支。
- 离线基准（`OFFLINE_PSEUDO_ORACLE_EFFICIENCY`）：在相同预算下，EI/UCB 的平均目标误差不差于随机/LHS 基线，报告 η、Speedup、90% CI、截尾比例；如无显著优势，如实报告并分析原因。
- 域外候选不进入推荐；真实 PFC 调用效率只能在 PR6 后用真实闭环实测，离线结果明确标注。
- 停止规则在不可辨识/预算耗尽时返回“新增观测/暂停协商”，不继续搜索。
- 报告同时列出 `OFFLINE_PSEUDO_ORACLE_EFFICIENCY` 与 `REAL_PFC_CALL_EFFICIENCY`（后者未运行时为 `NOT_RUN`）。

### 6.7 回归测试

- 新增 `tests/test_acquisition.py` / `tests/test_bo.py`：
  - EI/PI/UCB 数值正确性、固定 incumbent、非负与方向、σ→0 边界；
  - conformal-only 路径禁止概率采集（测试断言）及区间保守策略正确性；
  - 域外过滤、批量去重；
  - 停止规则、不可辨识强制分支；
  - 效率指标 η 与 Speedup 互逆关系及截尾处理；
  - 离线基准固定 seed 可复现；离线/真实效率标签不得混用。
- 可执行验收：`python skills/pfc-calibration-validation/scripts/run_bo_benchmark.py`。

---

## 7. CV-PR5 — 多目标 Pareto 与可解释性

### 7.1 算法来源与要解决的问题

- 对应文献思路：Powder Technology 2026 可解释机器学习（SHAP + PDP + 嵌套交叉验证，元数据待核验）、多目标标定与等效解问题。
- 解决的问题：宏观指标相互制约，不能把多个误差加权成唯一分数；参数调整必须能解释“为什么推荐这个参数”、同时报告解的非唯一性与物理合理性。

### 7.2 数学模型（R2 修订）

#### 7.2.1 多目标与统一尺度

- 目标向量：`[e_E, e_ν, e_UCS, e_BTS, ...]`，每个通道先按预注册的容差或交叉验证尺度归一化：`ẽ_r = |F_r(x) − Y_r*| / s_r`；不同通道使用**同一套预注册归一化定义**，不得某通道用 kPa、某通道用小数导致量级掩盖。
- **硬约束与软目标彻底分开：**
  - 硬约束：参数边界、代理域、条件指纹、以及预注册为必须满足的通道容差约束 `g_j(x) ≤ 0`；不可行候选不得进入 Pareto 前沿，不得用加权总分掩盖超差。
  - 软目标：可行域内的多通道归一化误差向量。
- 求 Pareto 前沿（NSGA-II 或代理辅助多目标 BO/EHVI）；输出非支配候选集、超体积（hypervolume）收敛曲线、各候选逐通道误差与容差满足情况。禁止只报加权总分。

#### 7.2.2 超体积可复现性（R2 新增）

- **固定参考点**：在运行前预注册归一化后的参考点 `r_ref`（例如基于预注册误差上限/上界向量，须在协议文件与报告中记录），所有算法、所有 seed、所有代数使用**同一参考点**；不得看结果后调整参考点。
- **非支配解档案**：使用外部非支配档案（archive），历史非支配解不得被新一代算法无故丢弃；报告档案大小与更新规则。
- **收敛与多样性**：报告超体积随迭代曲线（非仅终值）、Pareto 解集多样性指标（如均匀性/散布/拥挤距离统计）、档案规模；超体积计算与参考点在测试中固定复现。

#### 7.2.3 可解释性

- 全局：PDP（单/双参数）、置换重要性、树模型 SHAP（可选依赖；缺省用模型无关置换/PDP 替代）；
- 局部：某候选参数相对参考点的归因；声明“解释的是代理模型预测贡献，不直接等于物理因果关系”，需要物理关系（CV-03 / `s4_relation`）交叉验证；解释只在代理训练域内有效，超域点排除或标 `HIGH_EXTRAPOLATION`。

#### 7.2.4 可辨识性评价（R2 新增）

- 不把可辨识性过早压缩为单一“评分”；按维度分别报告，至少包括：
  1. 局部 Jacobian 最小（或前几个）奇异值及其相对阈值；
  2. 有效秩 / 局部自由度 `n−rank_eff(J)`；
  3. 反演解集参数散布/范围（等效解聚类）；
  4. 多模型间分歧（预测/参数范围）；
  5. 独立工况稳定性（若有）。
- 如展示汇总分数，只能作为界面辅助展示，必须同时给出上述全部分量；不得用总分替代分量判断，也不得把不可辨识方向压成单点值。
- 在反演/优化中用奇异方向或参数组约束限制在可辨识子空间内搜索；对不可辨识方向给出可行区间/集合。

#### 7.2.5 多工况

- 多工况联合（UCS + BTS + 不同围压 + 曲线特征）随数据可用性逐步纳入，至少不是只用 UCS。

### 7.3 代码集成位置

- 新增 `scripts/pfc_calibration/pareto.py`（NSGA-II 或代理辅助多目标 + 超体积 + 非支配档案 + 固定参考点协议）、`scripts/pfc_calibration/explain.py`（PDP/置换重要性/可选 SHAP）。
- 扩展 `inverse.py` / `bo.py` 接受多目标权重与硬约束；扩展 `modules/calibration.py` 输出 Pareto 候选与解释结果；与 `modules/negotiation.py` 衔接——把 Pareto 候选及权衡交给用户协商，不自动替用户选点。
- 新增脚本 `scripts/run_pareto_benchmark.py` 与报告 `assets/reports/pareto_<date>.json`；可解释性报告 `assets/reports/explainability_<date>.json`。

### 7.4 输入输出契约

**输入：** 注册模型；目标向量与逐通道容差（标定/验证隔离）；参数边界与物理约束；硬约束集合与软目标定义；归一化尺度；预注册参考点；Pareto 算法参数（种群、代数、seed）；解释对象（全局/局部）与采样范围；PR1 可辨识性诊断引用。

**输出：** Pareto 候选集（参数、逐通道归一化误差、满足/超差标记、可行/不可行、域状态、多维可辨识性分量、诚实标签）；参考点与超体积、收敛曲线、多样性指标、非支配档案；参数贡献/交互/方向解释，附“模型归因非因果”声明与物理对照；可行性诊断（若某通道无法满足，明确指出而不是降低权重）。

### 7.5 数据要求

- 与 PR2/PR3 相同的数据体系绑定与分组要求；训练/验证目标严格隔离。
- SHAP/PDP 只在代理模型训练域内解释，超域点排除或标 `HIGH_EXTRAPOLATION`。
- 解释性结论不替代真实 PFC 验证；若要声明物理机制，需要破坏模式/裂纹/曲线证据（PR6、SV 派生指标）。

### 7.6 验收指标

- 支配关系正确性（单元测试）；超体积随迭代单调不降；输出候选全部非支配或标注层级。
- 参考点在协议中预注册且所有 seed/算法一致（测试断言）；相同结果重算超体积一致。
- 非支配档案不丢失历史非支配解（测试断言）；多样性/收敛指标有报告。
- 至少一个硬约束超差场景被正确标为不可行，不被加权总分掩盖；硬约束与软目标分离（测试断言）。
- 解释性：PDP 与模型预测一致；置换重要性排序可重复；SHAP（如启用）满足局部加性与基值校验；所有解释输出带“非因果”声明。
- 可辨识性分量完整输出（5 项中可行的全部报告），与 PR1 的 SVD 结论、PR3 的等效解结论一致或显式解释分歧；不得只给单一总评分。

### 7.7 回归测试

- 新增 `tests/test_pareto.py`、`tests/test_explain.py`：
  - 支配关系、超体积单调与参考点固定、非支配档案保留；
  - 硬约束可行性、软/硬分离；
  - PDP/置换重要性数值一致性、可选依赖缺失降级；
  - 可辨识性多维分量输出；
  - 诚实标签。

---

## 8. CV-PR6 — 真实 PFC 闭环验证与数据回流

### 8.1 算法来源与要解决的问题

- 对应文献思路：两阶段代理 + 贝叶斯优化的最终完整 PFC 验证流程；仓库既有 `cv_calibrate.py`、`spec_contracts.py`、`s4_calibration.py` C6–C8、`workflow/` 与 IT/HL/SV 边界。
- 解决的问题：把 PR3–PR5 的候选真正送入授权、执行、指标提取、复核与入库闭环，区分 `SURROGATE_PREDICTED → PFC_VERIFIED → SCIENTIFICALLY_VALIDATED`，并让结果回流触发模型更新。

### 8.2 数学模型/流程（R2 修订）

- 闭环步骤：
  1. CV 生成候选与试算请求（参数快照、模型条件、预期预测与区间、域状态、理由）；
  2. IT 记录用户决策并签发执行授权（批准参数 ≠ 批准运行，必须单独 `OPERATION_PERMIT`）；
  3. HL 执行真实 PFC（维度/引擎唯一，任务 ID、运行配置、原始数据落盘）；
  4. SV 派生标准化宏观指标并给 provenance；
  5. CV 计算真实误差（逐通道、加权、容差满足），对比代理预测（含 conformal 区间覆盖），更新 `PFC_VERIFIED` 记录；
  6. 独立工况验证（CV-07 隔离目标）按**预先登记的验证协议**通过后标记 `SCIENTIFICALLY_VALIDATED`；冻结仍由用户科研判断决定，CV 只提建议；
  7. 经质量审核且分类允许的真实结果回流训练集 → 重新训练/注册或失效旧模型 → 记录 A/B 对比。
- 数据回归/失效触发：条件指纹变化、跨材料/接触模型/2D-3D、代理与真实显著分歧、覆盖率异常、数据版本变化。
- 多工况：第一阶段至少支持 UCS + BTS 或三轴条件（取决于可用真实 PFC 能力），反对仅单轴压缩；曲线与破坏模式逐步纳入。

#### 8.2.1 真实 PFC 运行质量分类与回流审核（R2 新增）

| 结果类型 | 判定要点 | 是否允许回流训练 |
|---|---|---|
| 正常收敛且指标完整 | 求解收敛、provenance 完整、SV 指标提取成功 | 质量审核后允许 |
| 正常运行但指标提取失败 | 运行完成但 SV 无法给出完整/可信指标 | 暂不允许（保留记录，待修复提取或人工审核） |
| 数值不稳定或计算崩溃 | 无稳定收敛、数值发散、异常终止 | 不允许作为物理响应；仅保留故障记录 |
| 运行配置不一致 | 与模型条件指纹/参数快照/维度/接触模型不一致 | 不允许进入该体系训练 |
| 运行成功但破坏模式异常 | 指标可提取但破坏模式与协议/物理预期异常 | 保留记录，人工审核后决定是否排除 |

- 每条真实运行记录必须带质量分类、审核状态与 provenance；质量分类不确定时默认不回流。
- 训练集更新必须保留旧版本数据/模型快照，不覆盖历史报告。

#### 8.2.2 预注册独立验证协议（R2 新增）

- `SCIENTIFICALLY_VALIDATED` 不得只依赖一次独立工况验证，也不得在看到结果后修改判据。验证前必须登记并锁定（记录哈希、时间、操作者）：
  1. 独立工况定义（材料条件/加载工况/几何；与标定工况隔离）；
  2. 逐通道误差容限与验收统计量（包括聚合方式、是否要求全部满足）；
  3. 破坏模式判据（如裂纹/剪切带/破坏形态的 SV 派生判据）；
  4. 重复试验或数值重复性要求（重复次数、种子/采样扰动、可接受离散范围）；
  5. 适用范围声明（仅在该条件指纹与域内有效）。
- 只有满足预注册协议全部条款，才允许证据等级由 `PFC_VERIFIED` 升为 `SCIENTIFICALLY_VALIDATED`；否则保留原等级并输出 `VALIDATION_FAILED` 或 `NOT_VERIFIED`。
- 验证协议登记后不得篡改；后续修订版本必须新建协议版本并说明原因，不得追溯性改判历史结果。

### 8.3 代码集成位置

- 新增 `scripts/pfc_calibration/closure.py`（候选→请求→验证→回流状态机适配；不直接调用 HL，只生成请求/消费回执；内置运行质量分类与协议登记校验）；
- 扩展 `scripts/cv_calibrate.py` 与 `scripts/cv_inspect.py`：读取真实交付、真实指标、模型预测对照、证据核验；
- 复用 `spec_contracts.py`：`EvidenceLabel` / `promote_evidence`（无真实运行引用不得升级）、`assert_target_isolation`、`assert_no_group_leakage`、`check_trust_boundary`；
- 复用 `modules/validation.py` 与 `s4_calibration.c8_validate` / `freeze`；
- 数据入库字段按 CV-09 §6 九类对象（`ParameterSet`、`ModelCondition`、`ExperimentCondition`、`MacroResponse`、`StructuralResponse`、`RunMetadata`、`DataProvenance`、`Fidelity`、`DatasetSplit`）；
- 报告模板：参数 + 条件指纹 + 证据等级 + 适用域 + 局限 + 反证 + 预测/真实对比 + 验证状态 + 质量分类 + 预注册协议引用。

### 8.4 输入输出契约

**输入：** 候选集合（含代理预测与区间）；模型条件与参数快照；执行授权与真实运行回执（`tool_task_id`、`data_ref`、数据哈希）；SV 标准化指标与 provenance；独立验证集定义与预注册协议（预先声明、隔离、锁定）；既有训练数据与模型注册表；运行质量审核记录。

**输出：** `PFC_VERIFIED` 记录（真实误差、预测区间覆盖、运行引用、质量分类）；`SCIENTIFICALLY_VALIDATED` 或 `VALIDATION_FAILED` 判定（按预注册准则）；模型更新/失效记录与 A/B 结果；标定报告；未完成项明确标 `NOT_RUN` / `UNKNOWN` / `NOT_VERIFIED`。无授权或回执不完整时只能停留在请求/挂起状态，不得伪造结果。

### 8.5 数据要求

- 真实 PFC 运行必须具备完整 provenance（文件哈希、参数快照、seed、PFC 版本/维度/接触模型、环境）；缺失字段标 `UNKNOWN`，不得补造。
- 训练/独立验证目标隔离；不得反复用验证集调参直到通过。
- 失败/崩溃/配置不一致运行保留并排除出物理响应标签（不得把数值崩坏当强度标签）；异常破坏模式需人工审核。
- 数据体系隔离：PFC300、Yade、用户实测、真实 PFC 新扫描各有独立 dataset_id 与保真标签。

### 8.6 验收指标

- E2E 真实引擎链路（PFC2D/PFC3D 唯一确认）在测试夹具或用户真实环境中跑通：候选 → 授权 → HL → SV → CV → 报告；任一环节不得绕过授权。
- 状态迁移测试：`SURROGATE_PREDICTED` 无真实引用不能升 `PFC_VERIFIED`；`PFC_VERIFIED` 无预注册独立验证协议通过记录不能升 `SCIENTIFICALLY_VALIDATED`；优化收敛/拟合良好不能触发 `frozen`。
- 运行质量分类测试：五类结果按表判定；指标提取失败/崩溃/配置不一致不回流；异常破坏模式挂起人工审核。
- 预注册协议测试：无协议或协议未锁定不能升级；协议登记后被修改需新版本且不追溯历史。
- 真实结果与代理预测显著分歧时触发模型复核并记录；回流后重训的 A/B 结果可追溯。
- 验证失败时如实输出 `VALIDATION_FAILED`，不自动放宽阈值。

### 8.7 回归测试与验收

- 新增 `tests/test_calibration_closure.py`（或按现有 `test_p_stage_continuity_e2e.py` 风格）：状态机、授权缺失拒绝、目标隔离、分组防泄漏、证据提升守卫、运行质量分类、失败运行不入训练、预注册协议守卫、报告字段完整性。
- 可执行验收：现有 `python scripts/cv_calibrate.py` / `cv_inspect.py` 冒烟 + 真实环境按用户授权另行执行；无真实环境时明确标 `NOT_RUN`，不得用离线结果替代。

---

## 9. 工程约束与文档/版本同步

1. **版本锁定：** CV Skill 与规范版本固定在 6.0.0；每份 PR 的能力状态更新写进 `CHANGELOG.md` 6.0.0 条目与 `SKILL.md` 能力基线表，不递增补丁号。
2. **规范更新：** PR1 在 CV-04、PR2/PR3 在 CV-06/CV-09 的实现状态表中同步更新状态与依据；规范为目标约束，不因写进规范就宣称已实现。
3. **测试目录：** 历史开发期 CV 测试（`test_surrogate.py`、`test_inverse.py`、`test_pr0_audit.py`、`test_modules.py`、`test_spec_contracts.py`）在发布包被排除，且本仓库检出中缺失；每个 PR 需在源仓库 `tests/`（或 skill 开发测试目录）恢复对应测试并运行；安装版同时以可执行脚本报告作为验收证据。
4. **依赖与可复现：** 核心 `pfc_calibration` 保持标准库/numpy 可运行；sklearn/xgboost/shap 等为可选依赖并在缺失时显式降级 `MODEL_UNAVAILABLE`；所有随机过程固定 seed，报告含数据哈希、分组哈希、模型版本、协议哈希。
5. **可选依赖隔离（R2 强化）：**
   - 可选依赖只在训练/分析脚本层按需导入，核心 Skill 导入路径不得失败；
   - 训练端（可选科学计算环境）与 PFC 内置 Python 运行端分离；
   - 模型序列化使用带 `schema_version` 的标准化数值文件（JSON/npz），不得依赖跨 Python 版本的 pickle；
   - 不支持的模型显式返回 `MODEL_UNAVAILABLE`，不得静默回退为错误结果；
   - 序列化加载兼容性纳入回归测试。
6. **复杂度门槛（R2 新增）：** 代理模型复杂度受数据信息量（样本量、有效秩、分组数）约束；高复杂度模型必须在外层分组验证中证明相对简单基线的稳定改进，并通过独立校准；随机划分高 R² 不能替代分组泛化证据。
7. **离线效率与真实效率分离（R2 新增）：** `OFFLINE_PSEUDO_ORACLE_EFFICIENCY` 仅用于离线算法验证；`REAL_PFC_CALL_EFFICIENCY` 只能由真实 `PFC_VERIFIED` 闭环数据计算；两者不得互相替代或混写。
8. **文献来源与算法复现追踪（R2 新增）：**
   - 新增 `references/algorithm_sources.md`，对每项算法/文献记录：文献作者/题目/期刊/年份、可核验 DOI、出版状态、原始算法、数据类型、可迁移/不可迁移部分、CV 对应 PR 与代码入口、复现证据（公式/参数/对比实验）。
   - 未核实 DOI、未正式发表或仅有二次引用的来源必须标 `UNVERIFIED` / `PUBLICATION_STATUS_UNVERIFIED` / `UNVERILABLE`，不得当作已验证文献写入方案或报告；
   - 不得未经证据核实宣称某算法已实现；规划项与已实现项分列。
9. **不做的事：** 不重构六模块与 S4 状态机；不自动执行 PFC；不把代理预测写成标定结果；不合并不同数据体系；不用单一 UCS 宣称标定完成；不把 SHAP 解释说成物理因果；不修改历史报告数据以满足新验收；不降低原有模型门禁。

---

## 10. 依赖关系、落地顺序与审批门禁

### 10.1 开发顺序原则（R2 微调）

- 保留 PR1 → PR2 → PR3 → PR4 → PR5 → PR6 主线。
- PR1 与 PR2 可并行开发**基础设施**（共线性诊断、数据角色/分组工具、模型注册结构），但**不得并行冻结算法结论**：PR1 的敏感性与可辨识性诊断影响 PR2 的特征选择与报告解释，PR2 的代理比较结果又影响 PR3 的反演效果。
- 每一 PR 完成后先提交审核与验收报告，再进入下一 PR；PR6 的真实执行仍需独立授权，不因 PR1–PR5 通过而自动批准。

### 10.2 分阶段门禁

| 阶段 | 进入条件 | 退出/验收门禁 | 不通过时的处理 |
|---|---|---|---|
| G0 技术规范冻结 | 本 R2 方案经审核批准；`algorithm_sources.md` 待核验条目有处理计划 | 方案版本、协议、阈值锁定并有哈希记录 | 维持 `REVISED_PENDING_APPROVAL`，不开始代码开发 |
| G1 PR1 | G0；PFC300 数据哈希/分组元数据可用 | 三空间分开输出；raw+CI+收敛；二阶/总高阶区分；Shapley/条件敏感性可复现；SVD 交叉核验；≤k 项回归测试通过 | 标 `CONVERGENCE_INSUFFICIENT` / `MORRIS_UNSTABLE` 并扩大采样或说明 |
| G2 PR2 | G1 结论可供特征/可辨识性引用（基础设施可提前） | 四数据角色隔离断言；外层测试未见泄漏；conformal 覆盖率含样本量/CI/宽度/分组；泛化状态；复杂度门槛；注册表/序列化/可选依赖测试通过 | 通道保留 `FAIL`；复杂模型不得注册最佳 |
| G3 PR3 | G2 合格模型注册 | 伪 oracle 指标可复现；至少 2 模型对照；候选集合/等效解/稳定性；J₂ λ 敏感性；`n−rank_eff(J)` 与 `n−m` 并列；诚实标签 | 目标超域返回 `OUT_OF_DOMAIN`；不得宣称标定 |
| G4 PR4 | G2/G3 | 采集函数适用性守卫；η+Speedup+CI；公平协议；离线/真实效率分离；停止规则 | 如实报告无优势；真实效率 `NOT_RUN` |
| G5 PR5 | G3/G4 | 固定参考点/非支配档案/硬约束分离；多维可辨识性分量；非因果声明；测试通过 | 不可行候选拦截，不降低权重 |
| G6 PR6 | G3–G5 + IT/HL/SV 接口 + 用户执行授权 | 状态机/授权/质量分类/预注册验证协议/真实 E2E；三级状态严格分离 | 维持请求/挂起；验证失败输出 `VALIDATION_FAILED` |

### 10.3 首个迭代（修订后）

1. 先完成方案审核与规范冻结；不按未修订方案直接进入 PR1。
2. 冻结后先做 **CV-PR1 相关输入修正 + CV-PR2 防泄漏/独立校准基础设施**，解决“ν/强度为什么学不好、哪些参数可标定”的可信度问题。
3. 再做 **CV-PR3**，接入注册模型、补齐不确定性感知与有效秩约束；以现有伪 oracle 指标为回归基线。
4. **CV-PR4 + CV-PR5** 在离线伪 oracle 协议下证明优化效率与多目标能力后，才进入 **CV-PR6** 真实 PFC 闭环（受用户授权与环境可用性约束；当前实验目标报告显示需先补土尺度 PFC 扫描以消除域缺口）。
5. 所有“测试通过”只代表工程能力 `TESTED`；真实材料标定与独立验证保持 `NOT_VERIFIED`，直到有真实 PFC 结果与预注册独立工况证据。

---

## 11. 修订输出与配套文件

- 本文件：修订后的完整 PR1–PR6 总方案（R2）。
- `references/CV-calibration-upgrade-plan-revision2.md`：原方案与修订方案差异表、七项修订的技术依据、依赖关系与验收门禁汇总、仍存在的技术风险及未解决问题、现有原型与 R2 的差距。
- `references/algorithm_sources.md`：算法文献来源与复现追踪表（含核验状态）。
