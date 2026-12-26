# CV 前两次迭代 R2 修正说明（PR1–PR4）

> 修正日期：2026-12-16。
> 依据：`CV-calibration-upgrade-plan-PR1-PR6.md`（R2）与《第二轮修订说明》。
> 范围：对 2026-12-16 第一迭代（CV-PR1 + CV-PR2）与第二迭代（CV-PR3 + CV-PR4）的代码、报告、测试和文档做一致性修正；未实现 PR5/PR6 新能力，未修改历史 2026-12-12 报告与 `level2_inversion.json`。

---

## 1. 修订前后方案对比：受影响目标、范围、流程和关键细节

| 维度 | 修订前（第一/二迭代初版） | 修订后（R2 一致版本） | 受影响对象 |
|---|---|---|---|
| 敏感性分析空间 | Morris/Sobol 同时用于 `uniform_box` 与 `observed_distribution`；`observed_distribution` 是边缘独立重采样 | 独立空间：Morris + Sobol；相关空间：`conditional_sensitivity` + `shapley_effects`（经验联合样本）；标准 Sobol 对 `observed_distribution` 显式抛错 | `sensitivity.py`、`modules/sensitivity.py`、`cv_sensitivity_report.py`、测试、报告 |
| 交互项 | `interaction_matrix` 主要给出 `S_Ti−S_i` 上界代理 | 单列真实二阶 `second_order`；`S_Ti−S_i` 改名 `total_higher_order_share`；上界代理保留并标注非二阶 | `sensitivity.py`、报告、测试 |
| Sobol 有限样本验收 | 点估计裁剪到 [0,1] 后检查不变量；raw 字段存在但验收基于裁剪值 | 验收基于 raw 估计 + bootstrap CI + 半样本收敛；裁剪值仅展示；报告 raw 违规计数与 `CONVERGENCE_INSUFFICIENT`；默认基础样本 128→512 使收敛门禁可通过 | `sensitivity.py`、报告 |
| 代理数据角色 | 外层 70/30 分组；内层分组 CV 选参并用其 OOF 残差构造 conformal | 外层训练组再分内层开发集（选择/超参）+ 独立校准集（仅 conformal）；外层测试只做最终评价；各组角色哈希记录 | `train_surrogate_benchmark.py`、ModelCard、报告、测试 |
| 覆盖评价 | 均值覆盖率落入 0.82–0.98 作为门禁 | 报告覆盖率点估计、样本量、Wilson 90% CI、区间宽度、按组覆盖；0.82–0.98 仅监测带；增加 `LOW_SAMPLE_CALIBRATION`/`COVERAGE_OUT_OF_MONITORING_BAND`/`WIDE_COVERAGE_CI` 状态 | `train_surrogate_benchmark.py`、ModelCard、报告 |
| 泛化与复杂度 | ModelCard 无泛化状态/复杂度字段 | ModelCard 增加 `generalization_status`、`calibration`、`effective_rank`、`complexity`、`card_schema_version`；报告 `GROUP_GENERALIZATION`/`OUT_OF_DOMAIN`；复杂度门槛要求复杂模型改进分组外层 RMSE | `model_registry.py`、`train_surrogate_benchmark.py`、测试 |
| 反演坐标 | 物理单位参数空间 | 归一化参数坐标 `z=(x−l)/(u−l)` 优化；返回物理单位；结果记录 `parameter_scaling` 与 `resolved_bounds` | `inverse.py`、报告、测试 |
| 反演目标函数 | 只有 J1 归一化加权误差 | 支持 `J2=J1+λU(θ)`；区间半宽标 `INTERVAL_BOUND_CONSERVATIVE`，不作为高斯 σ；报告 λ 敏感性；接受仍以 J1 阈值控制 | `inverse.py`、`modules/calibration.py`、报告、测试 |
| 局部自由度 | 主要报告 `n−m` 计数自由度 | 同时报告 `d_local=n−rank_eff(J)`、有效秩、奇异值与正则性条件；`n−m` 明示仅为计数下界 | `inverse.py`、报告、测试 |
| 多起点稳定性 | 仅给出解集散布/聚类 | 候选附带局部 Jacobian 诊断；新增跨 seed `cluster_stability`；报告 UNSTABLE 时如实保留 | `inverse.py`、报告、测试 |
| 采集函数不确定性 | EI/PI/UCB 直接使用代理区间/残差得到 σ 风格分数 | 新增适用性守卫：EI/PI/UCB 仅用于概率预测/经验证集成；conformal/区间型只用 `interval_conservative`/`interval_optimistic`，并记录 `uncertainty_source` | `acquisition.py`、`bo.py`、`modules/calibration.py`、`run_bo_benchmark.py`、测试 |
| 效率指标 | 仅 η（调用比）；离线/真实标签较简 | 同时报告 η 与 Speedup；公平协议字段；`OFFLINE_PSEUDO_ORACLE_EFFICIENCY` 与 `REAL_PFC_CALL_EFFICIENCY` 显式分离 | `run_bo_benchmark.py`、报告、文档 |
| 文档/来源追踪 | 能力表按初版指标描述 | `CHANGELOG.md`、`SKILL.md`、`assets/README.md`、CV-04/05/06/09 状态与 `algorithm_sources.md` 同步为 R2 版本 | 文档 |

---

## 2. 逐项修改：依据、具体变化、对整体一致性的影响

### 2.1 CV-PR1 敏感性

| 修改 | 依据（R2 条款） | 具体变化 | 对整体一致性的影响 |
|---|---|---|---|
| 标准 Sobol 仅允许独立输入 | §3.2.1/§3.2.4：相关输入不得用标准 Sobol 解释 | `sobol_indices` 对 `input_mode!="uniform_box"` 抛 `ValueError`；`modules/sensitivity.global_sensitivity` 对 `observed_distribution` 改走相关空间接口 | 消除了“把边缘重采样结果冒充相关输入贡献”的统计误用；下游特征筛选只能按空间分别引用 |
| 新增相关输入分析 | §3.2.4 | 新增 `conditional_sensitivity`（分箱条件方差份额）与 `shapley_effects`（kNN 条件期望，bootstrap CI、闭合误差、`approximation=True`） | 报告现在能给出相关观测分布下的贡献分配；`identifiability_cross_check` 支持两种结果；仍保留非因果声明 |
| 真实二阶与总高阶分离 | §3.2.3/§3.6 | Sobol 计算直接二阶估计 `second_order`；`interaction_matrix` 单列 `second_order`、`total_higher_order_share`、`pairwise_upper_bound` | 避免将 `S_Ti−S_i` 误读为两参数交互；报告与 R2 定义一致 |
| raw 诊断替代裁剪判据 | §3.2.5/§3.6 | 保留 raw 值；bootstrap CI 不裁剪；报告 `raw_bounds_violation_count`、`raw_order_violation_count`、`raw_violation_rate`、`convergence_status`；验收 gate 要求收敛状态 `CONVERGED` | 不再用裁剪掩盖估计噪声；默认 `n_base_samples=512` 后 PFC300 两特征集收敛门禁 PASS；Morris 仍 WARNING |
| 报告结构与协议 | §3.6 | 报告按 `independent_parameter_space`、`correlated_parameter_space`、`inverse_identifiability` 组织；推荐子集按空间分别输出 | 与 R2 三空间模型一致；PFC300 报告 gate PASS |

### 2.2 CV-PR2 代理模型

| 修改 | 依据（R2 条款） | 具体变化 | 对整体一致性的影响 |
|---|---|---|---|
| 数据角色隔离 | §4.2.3/§4.6 | `train_surrogate_benchmark.py` 改为外层 70/30 分组后，外层训练组再分开发集与独立校准集；内层分组 CV 只在开发集选参；校准集只做 conformal；外层测试只做最终评价；测试断言三集合样本与组均不相交 | 消除了“选择/校准/测试共用预测”的泄漏；原 v2 报告保留为历史基线，新报告使用嵌套协议 |
| 覆盖率完整报告 | §4.2.4/§4.6 | 每次 seed 记录 n_cal、n_test、coverage、Wilson 90% CI、halfwidth、按组覆盖；ModelCard.calibration 汇总；gate 用状态而非单一 0.82–0.98 判据 | 与 R2 统计诚实性一致；新报告覆盖率：E 0.907、ν 0.944、强度 0.949（n_cal=52），监测状态均 OK |
| 泛化状态 | §4.2.5 | ModelCard 增加 `generalization_status`；报告按开发域判定 `GROUP_GENERALIZATION`/`OUT_OF_DOMAIN`；旧卡默认 `IN_DOMAIN` 兼容 | 明确区分组留出泛化与随机划分，不再把高 R² 直接当跨材料泛化 |
| 复杂度门槛 | §4.2.2/§9.6 | ModelCard 记录 `effective_rank` 与 `complexity`（有效自由度、比值、层级）；报告 `complexity_gate` 要求复杂模型改进分组外层 RMSE | 防止 300 条/有效秩 1.5 数据上注册过复杂模型；当前 gate PASS |
| 门禁与最佳模型 | §4.6 | 嵌套协议下门禁 PASS；最佳模型 E=full10 RBF（R²=0.9987）、ν=full10 GP（R²=0.6550）、强度=full10 GP（R²=0.6952）；保留 E≥0.99、ν≥0.5、强度≥0.6 门禁 | 与 R2 保持阈值不降低；指标与 v2 的差异来自更严格的独立校准划分，已在协议/报告中可见 |

### 2.3 CV-PR3 反演

| 修改 | 依据（R2 条款） | 具体变化 | 对整体一致性的影响 |
|---|---|---|---|
| 参数尺度归一化 | §5.2.2 | `invert` 在 z∈[0,1] 空间优化并按 span 变换梯度；返回物理参数；结果记录 `parameter_scaling` 和 `resolved_bounds` | 消除不同量纲参数对梯度的支配；原有 Level 2 报告不改，PR3 报告注明坐标变化导致 PR0 一致率轻微变化（0.167/0.300 vs 旧 0.133，旧值并列保留） |
| J2 不确定性感知 | §5.2.1 | `InversionSpec` 增加 `uncertainty_weight`/`uncertainty_label`；候选计算区间半宽保守惩罚或 callable 不确定性；报告 λ=0/0.1/1.0 敏感性；排序用 J2、接受仍用 J1 阈值 | 与 R2 两层目标一致；明确区间半宽不是高斯 σ；RBF 未注册校准区间时 U=0 已如实体现 |
| 局部有效秩/自由度 | §5.2.3 | 每候选输出局部奇异值、`effective_rank`、`local_effective_dof=n−rank_eff(J)`；`local_identifiability` 汇总；`structural_underdetermination` 增加正则性条件与计数下界说明 | 不再只以 `n−m=2` 代替局部分析；报告 local dof=4，与计数下界 2 并列 |
| 多起点聚类稳定性 | §5.2.4/§5.6 | 新增 `cluster_stability()`；PR3 对首目标用 seed 42/49 比较；报告 cluster 数、最大簇占比、中心漂移与 STABLE/UNSTABLE | 暴露当前 16/15 或 12/15 簇、中心漂移 0.264/0.335（UNSTABLE），避免把单次聚类当稳定结论 |
| 验收字段 | §5.6 | 增加 `local_effective_rank_reported`、`j2_lambda_sensitivity_reported`、`cluster_stability_reported`；原有伪 oracle 指标仍输出 | 与 R2 验收项一一对应；候选仍全部带 `inverted_candidate`/非标定/非验证标签 |

### 2.4 CV-PR4 离线采集/BO

| 修改 | 依据（R2 条款） | 具体变化 | 对整体一致性的影响 |
|---|---|---|---|
| 不确定性来源分型与守卫 | §6.2.1/§6.6 | `acquisition.validate_acquisition_applicability` 强制：conformal/区间源不得用 EI/PI/UCB；新增 `interval_conservative`/`interval_optimistic` 与 `weighted_interval_error`；`bo.score_candidates`/`run_bo` 记录 `uncertainty_source` | 纠正了把区间半宽当高斯 σ 的统计错误；EI/PI/UCB 闭式数学核验保留但仅作数学检查；测试覆盖拒绝分支 |
| 基准方法切换 | §6.2.1 | `run_bo_benchmark.py` 将代理不确定性标 `INTERVAL_BOUND`，方法改为 `interval_conservative`/`interval_optimistic`（random/LHS 基线不变），并记录排除 EI/PI/UCB 的理由 | 报告不再宣称使用不适用采集函数；离线指标仍显示相对 random 的优势：平均误差 1.106 vs 3.602/5.065 |
| 效率指标与标签 | §6.2.2/§6.6 | 同时输出 `eta_vs_random`、`speedup_vs_random`、`eta_ratio_of_means`、`speedup_ratio_of_means`；η=0.610/0.611；离线/真实标签分离（`OFFLINE_PSEUDO_ORACLE_EFFICIENCY` 与 `REAL_PFC_CALL_EFFICIENCY=NOT_RUN`） | 与 R2 效率方向和标签规则一致；不再把离线结果混写为真实 PFC 调用下降 |
| 公平协议 | §6.2.2 | 报告记录同初始样本、同预算、同容差、同停止规则、同 seeds、同候选池 | 满足 R2 公平比较要求；重跑结果保持 24 cases、budget=10 |

### 2.5 测试与文档同步

- `tests/test_sensitivity.py`：更新 observed 模式断言为拒绝标准 Sobol + Shapley/条件敏感性；补真实二阶、raw 诊断测试。
- `tests/test_model_registry.py`：补 ModelCard R2 字段与旧卡默认兼容、嵌套角色互斥与 Wilson CI 测试。
- `tests/test_inverse_model_agnostic.py`：补参数归一化/J2 字段、局部有效秩与聚类稳定性测试。
- `tests/test_acquisition_bo.py`：补不确定源守卫、区间采集、Speedup/eta 方向和运行标签测试。
- `CHANGELOG.md`、`SKILL.md`、`assets/README.md`、CV-04/05/06/09 状态表与 `algorithm_sources.md` 同步为 R2 修正后的实现事实；`CV-calibration-upgrade-plan-revision2.md` 的“原型差距”状态已更新。

---

## 3. 修正后指标摘要

| 报告 | 关键结果 |
|---|---|
| `sensitivity_2026-12-16.json` | 独立空间 Sobol 收敛门禁 PASS（512 base）；core5/full10 共线性有效秩 1.462/1.553、max-VIF 46.35/176.30；相关空间 Shapley 闭合误差 ≤1e-6；Morris 稳定性 WARNING；门禁 PASS |
| `surrogate_benchmark_2026-12-16.json` | 嵌套分组门禁 PASS；6 张 ModelCard；E R²=0.9987（full10 RBF）、ν R²=0.6550（full10 GP）、强度 R²=0.6952（full10 GP）；覆盖率 0.907/0.944/0.949，n_cal=52；角色互斥与复杂度门槛 PASS |
| `pr3_inversion_benchmark_2026-12-16.json` | 两模型 12/12 响应命中、12/12 等效解、平均覆盖率 0.850；局部有效秩 1、局部自由度 4（n−m=2 并列）；PR0 一致率 0.167/0.300；J2 λ 敏感性与聚类稳定性（UNSTABLE）已报告；多模型 CONSISTENT_RANGES |
| `bo_benchmark_2026-12-16.json` | 24 cases、budget=10、tolerance=1.0；区间保守/乐观平均误差 1.106，random 3.602、LHS 5.065；η 0.610/0.611，Speedup bootstrap 4.45/4.28（均值比 1.70/1.68）；区间守卫、公平协议、双标签均通过；真实 PFC 效率 NOT_RUN |

---

## 4. 仍存在的限制（如实保留）

1. `shapley_effects` 使用 kNN 条件期望近似（`approximation=True`），不是精确条件分布积分；高维完整 10 特征枚举成本高，但当前 PFC300 可复现；报告保留 CI 与闭合误差。
2. 独立校准集使外层训练量下降（n_cal=52），分组覆盖率最小值为 0（存在单样本测试组）；报告已给出按组覆盖与 CI，未据此宣称条件覆盖保证。
3. PR3 聚类稳定性为 UNSTABLE（中心漂移 0.264/0.335），说明 PFC300 伪 oracle 的多起点解集对 seed 敏感；这是应报告的不确定性，不是待掩盖问题。
4. RBF 注册模型在 PR3 报告中没有独立校准区间，因此 J2 中 U=0；报告中 λ 敏感性为空效应，需在后续 PR2/PR3 联动中接入独立校准半宽后才有非零惩罚。
5. 所有结果仍为 PFC300 数值扫描的伪 oracle/离线证据：非真实材料标定、非独立验证、非真实 PFC 调用效率。
