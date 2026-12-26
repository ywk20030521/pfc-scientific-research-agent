# CV 宏细观参数智能标定算法升级总方案——第二轮修订说明

> 对应方案：`CV-calibration-upgrade-plan-PR1-PR6.md`（R2）。
> 修订日期：2026-12-16。
> 依据：《CV 宏细观参数智能标定算法升级总方案审核意见》七项必须修改内容与三项工程风险。
> 范围声明：本文件只记录技术方案修订、差异、依据、门禁与残余风险；**不包含 PR1–PR6 新代码实现，不修改任何历史报告数据**。当前状态：`REVISED_PENDING_APPROVAL`。

---

## 1. 修订范围与原则

保留：
- CV Skill 6.0.0 版本锁；
- 既有六模块与 S4 引擎，不新增第七模块；
- 数据体系隔离（PFC300 / Yade DEM / 实测目标 / 真实 PFC 扫描各自独立）；
- 三级证据状态 `SURROGATE_PREDICTED → PFC_VERIFIED → SCIENTIFICALLY_VALIDATED`；
- 代理计算与真实 PFC 执行分离；IT/HL/SV 职责边界；
- 既有模型门禁阈值（E R²≥0.99 且 NRMSE≤0.02；ν R²≥0.5 且 RMSE≤0.08；强度 R²≥0.6 且 NRMSE≤0.15）不被降低。

修订：
- 修正统计定义与实验设计（PR1 Sobol/Shapley/交互/不确定性与 PR2 防泄漏/独立校准）；
- 补齐 PR3 不确定性感知与局部有效秩、PR4 采集函数适用性与效率指标、PR5 超体积可复现与多维可辨识性、PR6 运行质量分类与预注册验证；
- 增加全局工程约束（可选依赖隔离、复杂度门槛、离线/真实效率分离）与文献来源追踪表。

---

## 2. 原方案 vs 修订方案差异表

| 编号 | 主题 | 原方案（R1） | 修订方案（R2） | 影响 PR |
|---|---|---|---|---|
| D1 | 输入分布与敏感性 | 同时在 `uniform_box` 与 `observed_distribution` 下用标准 Sobol；`S_ij ≈ S_Ti − S_i` 作为交互项；验收要求 `0≤S_i≤S_Ti≤1` | 明确三种分析空间：独立输入 Morris+Sobol、相关输入 Shapley/条件敏感性、反演空间 Jacobian/SVD；`S_Ti−S_i` 改称“总高阶份额”，真实二阶用二阶估计量；保留 raw 估计 + CI + 收敛诊断，不得按裁剪值判 PASS | PR1 |
| D2 | 代理模型防泄漏与校准 | 外层 70/30 分组、内层分组 CV 选参、内层 CV 构造 conformal；覆盖率 0.82–0.98 作为门禁区间；GP 后验仅作诊断 | 外层训练再分为内层开发集（选择+超参）与独立校准集（conformal），外层测试只作最终评价；报告覆盖率点估计、样本量、CI、区间宽度、按组覆盖，0.82–0.98 降为监测带；新增 `MODEL_GENERALIZATION_STATUS`（`IN_DOMAIN`/`GROUP_GENERALIZATION`/`OUT_OF_DOMAIN`/`DISTRIBUTION_SHIFT`） | PR2 |
| D3 | 逆向反演 | 单层目标 `J`；多起点/投影 LM；结构自由度主要报 `n−m`；多模型比较主要为范围对比 | 新增第二层 `J₂=J₁+λU(θ)`，区分经验证不确定性/集成分歧/conformal 保守惩罚；参数尺度归一化；多起点聚类与稳定性分析；每候选输出局部 Jacobian 奇异值/可行范围/模型分歧；局部自由度改为 `d_local=n−rank_eff(J)`，`n−m` 仅作计数下界 | PR3 |
| D4 | 主动学习与效率 | EI/UCB/PI 使用 conformal 区间或模型间分歧作为 σ；只定义 η=N_method/N_baseline；离线基准字段较简 | 增加采集函数适用性表：仅校准后的 GP 概率预测可用 EI/PI/UCB；conformal-only 走区间保守策略并标标签；同时报告 η 与 Speedup；明确公平基准五要素与截尾规则；分离 `OFFLINE_PSEUDO_ORACLE_EFFICIENCY` 与 `REAL_PFC_CALL_EFFICIENCY` | PR4 |
| D5 | 多目标 Pareto | 对象向量 + 超体积收敛曲线；可辨识性评分作为候选附带项 | 统一归一化尺度；预注册固定超体积参考点；外部非支配档案；报告多样性/收敛；硬约束与软目标彻底分离；可辨识性改为 5 个分量分别报告，不压成单一评分 | PR5 |
| D6 | 真实闭环 | 三级状态、授权、HL/SV 职责已明确；失败运行“保留并排除出物理响应标签” | 增加五类运行质量分类（正常收敛/指标提取失败/数值崩溃/配置不一致/破坏模式异常）与回流审核规则；`SCIENTIFICALLY_VALIDATED` 需预注册独立验证协议（工况、容限、破坏模式判据、重复性、适用范围）且锁定后方可升级 | PR6 |
| D7 | 文献与复现 | 文中零散引用文献思路，DOI 未核实，出版状态不清，BP-RIP-Opt 无附件 | 新增 `references/algorithm_sources.md`，逐项记录文献字段、DOI 核验状态、出版状态、原始算法、数据类型、可迁移/不可迁移、CV 对应实现与复现证据；未核实项标 `UNVERIFIED`，不得当已验证依据 | 全局 |
| D8 | 可选依赖与序列化 | 核心标准库/numpy 可运行，sklearn/xgboost 仅训练脚本可选导入 | 强化为：核心导入不得失败；训练端/运行端分离；跨环境只用带 schema 版本号的 JSON/npz 数值载荷，不依赖 pickle；缺失显式 `MODEL_UNAVAILABLE`；序列化兼容测试纳入验收 | 全局/PR2 |
| D9 | 模型复杂度 | 模型库列到 MLP/Stacking，但缺少硬性复杂度限制 | 新增复杂度门槛：报告有效秩、参数量/有效自由度与 n_eff 比例；高复杂度模型必须在外层分组验证稳定改进并通过校准；随机划分高 R² 不替代分组证据 | PR2 |
| D10 | 效率指标口径 | `η` 仅以调用比给出；未区分离线与真实效率标签 | 明确 η 越小越好，同时报 Speedup；新增标签分离，离线结果不得描述为真实 PFC 调用节省 | PR4/PR6 |
| D11 | 开发顺序 | PR1→PR2 先并行做基础设施 | 保留顺序，明确 PR1/PR2 可并行基础设施、不可并行冻结算法结论；增加 G0 规范冻结与每阶段审批门禁；PR6 另行授权 | 全局 |

---

## 3. 七项修订的技术依据

### 3.1 PR1：相关输入下标准 Sobol 不可直接解释

- 标准 Sobol 方差分解（`S_i = V[E(Y|X_i)]/V(Y)`）的分解成立依赖输入相互独立；PFC300 的设计审计给出 core5 有效秩约 1.46、full10 约 1.55、最大 |r|=0.984、VIF 最高 176.3，独立性假设不成立。因此相关输入下不能把 `S_i`/`S_Ti` 解释为实际相关参数体系中的独立贡献。
- 修正依据：
  - 独立输入空间：Morris + Saltelli/Jansen Sobol，可回答“在独立参数盒内的代理曲面敏感性”；
  - 相关输入空间：Shapley effects（基于 `v(S)=Var(E[Y|X_S])/Var(Y)` 的 Shapley 值）或条件敏感性，回答“按实际相关分布如何分配预测方差”；
  - 反演空间：Jacobian/SVD 与五问，回答“哪些参数方向可辨识”。
- `S_Ti−S_i` 的恒等含义是 `Σ_{j≠i} S_ij + 三阶及以上交互`，不是两参数二阶交互，原式错误；必须改用真实二阶估计量或改名为总高阶份额。
- 有限样本估计出现负值或超界是估计器噪声的常见表现；若先裁剪到 [0,1] 再判不变量通过，会把“估计未收敛”伪装成“公式正确”。因此必须保留 raw 估计、bootstrap CI、半样本收敛诊断，以原始估计与 CI 判读。

### 3.2 PR2：统计信息泄漏与外推泛化

- 模型选择、超参数优化、区间校准、最终测试若共用同一批 CV 预测/残差，会产生选择偏差：测试误差不再是无偏泛化估计，conformal 覆盖率也会因其残差被选择过程“看过的信息”而失真。
- 修正依据：采用嵌套数据角色——外层训练集内部再分开发集（内层分组 K 折选参）与独立校准集（仅做 conformal），外层测试集只做最终评价；小样本不足时允许嵌套交叉 conformal，但必须证明每折选择不接触该校准残差并标 `SMALL_SAMPLE_CALIBRATION`。
- 覆盖率不能只看是否落在固定 0.82–0.98：覆盖率是二项比例，样本量小则 CI 宽；同时区间宽度决定实用性。必须报覆盖率、样本量、CI、宽度、按组覆盖。
- GP 后验与 conformal 语义不同：GP 后验依赖模型假设，v2 报告已显示其对 ν/强度覆盖仅 0.209/0.289；conformal 提供交换性下的有限样本覆盖，不是分布外不确定性的解决，也不能证明跨材料泛化。
- `MODEL_GENERALIZATION_STATUS` 把域内、分组留出、域外、分布漂移四类情形分开，防止把随机划分高 R² 误读为泛化能力。

### 3.3 PR3：代理误差、欠定性与局部有效秩

- 代理模型 `F(θ)` 存在误差（ν/强度分组 R² 仍只有约 0.68/0.71），仅最小化 `||F(θ)−Y*||` 不等于真实 PFC 响应吻合。设 `J₁` 为归一化稳健误差，`J₂=J₁+λU(θ)` 将经验证的不确定性/模型分歧纳入目标，使候选偏向预测可靠区域；但 conformal 半宽不是概率标准差，只能作保守惩罚并报告 λ 敏感性。
- 不同参数单位差异会主导梯度与距离计算，需在归一化空间 `z=(x−l)/(u−l)` 优化并检验尺度不变性。
- `n−m` 只是参数数大于观测数时的计数下界（且需光滑/通道独立等正则性条件）；局部实际可辨识维度由 Jacobian 有效秩决定 `d_local = n − rank_eff(J)`。必须同时报告 `n−m` 与 `n−rank_eff(J)`。
- 多起点聚类、跨 seed 稳定性、每候选局部奇异值/可行范围/模型分歧，是避免“单次最优解冒充唯一解”的必要输出。

### 3.4 PR4：采集函数与 conformal 的统计关系、效率指标方向

- 经典 EI/PI/UCB 依赖预测分布（均值 + 标准差/累积分布）以计算高斯型闭式；conformal 区间只给出边缘覆盖区间，不定义均值和标准差，直接以其半宽代替 σ 计算 EI 是统计误用。修正为依据不确定性来源分型：校准后的 GP 可用概率采集；集成分歧可用但须标 `ENSEMBLE_PROXY_UNCERTAINTY`；仅有 conformal 时用区间上下界构造保守/探索采集并标 `INTERVAL_BASED_CONSERVATIVE`；无有效不确定性不得编造采集函数。
- `η=N_method/N_baseline` 是调用比，**越小越好**；仅报 η 容易产生方向误读，补 `Speedup=N_baseline/N_method`（越大越好）。
- 公平比较必须同初始样本、同预算、同容差、同终止条件、多 seed；未达容差在预算耗尽处截尾为 `budget+1`，否则“无限失败”无法计入。
- PFC300 伪 oracle 是离线数据模拟，只能证明算法在数据上的相对行为，不能证明真实 PFC 调用次数减少；故分离 `OFFLINE_PSEUDO_ORACLE_EFFICIENCY` 与 `REAL_PFC_CALL_EFFICIENCY`。

### 3.5 PR5：超体积可复现性与可辨识性多维报告

- 超体积依赖参考点；不同算法/seed 若使用不同参考点，超体积不可比、也不可复现。必须在运行前预注册固定参考点并在所有比较中复用。
- 单纯“取最终 Pareto 集”会丢失历史非支配解、无法判断收敛；需要外部非支配档案与超体积迭代曲线、多样性指标。
- 多通道误差量纲不同，若硬约束只并入加权分数，会出现“某通道严重超差被其他通道极低误差抵消”；必须将硬约束与软目标分开，不可行解不进前沿。
- 可辨识性是多维属性（最小奇异值、有效秩、解集散布、模型间分歧、独立工况稳定性），压缩为单一评分会丢失信息并制造“看起来可排序”的假象；故要求逐项报告，汇总分数仅作展示。

### 3.6 PR6：运行质量分类与预注册独立验证

- 真实 PFC 运行并非都产生可用物理响应：数值崩溃、配置不一致、指标提取失败的运行若进入训练会污染代理；破坏模式异常可能是物理上需要保留但需人工判断的特殊情形。因此设置五类质量分类与回流规则。
- 单次独立工况结果不足以支撑 `SCIENTIFICALLY_VALIDATED`，且看到结果后再定阈值会引入事后偏差。预注册协议（工况、容限、破坏模式判据、重复性、适用范围）并锁定哈希，是保证验证可信与可复现的关键。

### 3.7 全局：文献来源与复现追踪

- 方案引用中 Particuology 2026 的 DOI 未核实、2027-02-28 的 Powder Technology 条目在编写日期尚未发表、BP-RIP-Opt 缺少算法步骤/损失函数/实验设置附件。若继续以“文献思路”混写，会导致后续实现与论文写作无法追溯。
- 新增 `references/algorithm_sources.md`，以字段表记录并在核验状态列区分 `RECORDED_IN_REPO`（仓库已有记录，本次未联网复核）、`UNVERIFIED`、`PUBLICATION_STATUS_UNVERIFIED`、`UNVERIFIED_NO_METADATA`。核验前不得在报告/论文中作为已核实参考文献引用。

---

## 4. 依赖关系与验收门禁（汇总）

### 4.1 依赖关系

```
G0 规范冻结
   │
   ├──────────────┬──────────────┐
   ▼              ▼              │
 PR1 敏感性/可辨识性   PR2 基础设施（注册结构/分组/角色工具）
   │              │              │
   └──── 结论输入 ─┴─► PR2 代理基准（防泄漏/独立校准/复杂度）
                      │
                      ▼
                   PR3 反演（J2/尺度/有效秩/多解稳定性）
                      │
            ┌─────────┴─────────┐
            ▼                   ▼
        PR4 离线 BO        PR5 多目标/解释
            └─────────┬─────────┘
                      ▼
              PR6 真实闭环（需独立授权；真实效率）
```

- PR1 与 PR2 基础设施可并行，但 PR2 的模型选择/特征筛选结论需等待 PR1 诊断；不得并行冻结结论。
- PR4 的离线基准可用 PR2/PR3 产物提前验证；真实 PFC 效率只能在 PR6 后计算。
- PR6 不因前面门禁通过而自动批准真实执行，仍需 IT/HL/SV 条件与用户 `OPERATION_PERMIT`。

### 4.2 验收门禁摘要

| PR | 必过门禁（摘要） | 失败/降级标签 |
|---|---|---|
| PR1 | 三空间分开；Morris 多 seed 稳定；Sobol raw+CI+收敛；真实二阶与总高阶区分；Shapley/条件敏感性可复现；共线性与 SVD 交叉核验 | `MORRIS_UNSTABLE`、`CONVERGENCE_INSUFFICIENT`、`SENSITIVE_BUT_NOT_IDENTIFIABLE`、`CONDITIONAL_SENSITIVITY_APPROX` |
| PR2 | 四数据角色哈希互不重叠；外层测试隔离；覆盖率+CI+样本量+宽度+分组覆盖；泛化状态；复杂度门槛；序列化/可选依赖兼容 | `LOW_SAMPLE_CALIBRATION`、`GROUP_GENERALIZATION_FAIL`、`OUT_OF_DOMAIN`、`DISTRIBUTION_SHIFT`、`MODEL_UNAVAILABLE` |
| PR3 | 伪 oracle 指标复现；至少 2 模型；J₂ λ 敏感性；尺度归一化；`n−m` 与 `n−rank_eff(J)` 并列；多起点聚类稳定性；诚实标签 | `OUT_OF_DOMAIN`、`MODEL_DISAGREEMENT`、`CANDIDATE_SET`、`NO_ACCEPTED_SOLUTION` |
| PR4 | 采集函数数学正确性；适用性守卫；η+Speedup+CI；公平协议；停止规则；离线/真实效率分离 | `OFFLINE_PSEUDO_ORACLE_EFFICIENCY`、`REAL_PFC_CALL_EFFICIENCY=NOT_RUN`、`INTERVAL_BASED_CONSERVATIVE`、`NO_VALID_UNCERTAINTY` |
| PR5 | 固定参考点/非支配档案/超体积单调；硬约束不可行拦截；多维可辨识性分量；非因果声明 | `INFEASIBLE_HARD_CONSTRAINT`、`HIGH_EXTRAPOLATION` |
| PR6 | 状态机/授权/预注册协议/质量分类/真实 E2E；失败运行不回流 | `VALIDATION_FAILED`、`NOT_VERIFIED`、`NOT_RUN`、质量分类标签 |

---

## 5. 现有原型（2026-12-16）与 R2 的差距及修正状态

2026-12-16 后续已完成前两次迭代的 R2 一致性修正（详见 `CV-R2-revision-notes.md`）。当前状态：

| 项 | R2 要求 | 当前状态 |
|---|---|---|
| PR1 相关输入敏感性 | Shapley effects 或条件敏感性，使用联合/条件分布 | 已实现 `conditional_sensitivity` 与 kNN 条件期望 `shapley_effects`（近似、CI、闭合误差）；`sobol_indices` 拒绝 `observed_distribution` |
| PR1 交互 | 真实二阶或明确总高阶份额 | 已增加直接二阶估计 `second_order`；`S_Ti−S_i` 改名总高阶份额；上界代理保留并标注 |
| PR1 Sobol 验收 | raw+CI+收敛，裁剪仅展示 | 已实现 raw 违规计数与收敛状态；验收基于 raw/CI；默认基础样本 512 后门禁 PASS |
| PR2 校准隔离 | 独立校准分组或证明无泄漏的嵌套交叉 | 已实现外层训练组再分开发集/校准集、外层测试隔离与角色哈希断言 |
| PR2 泛化状态 | 四状态显式输出 | 已写入 ModelCard 与报告（当前 `GROUP_GENERALIZATION`） |
| PR2 复杂度门槛 | 显式复杂度字段与拒绝规则 | 已写入 ModelCard 与报告 `complexity_gate` |
| PR3 J₂ | 不确定性感知 J₂ 与 λ 规则 | 已实现候选评分与 λ 敏感性报告；区间半宽标保守惩罚；RBF 未注册校准区间时 U=0 已披露 |
| PR3 尺度归一化 | z 空间优化并验证 | 已实现并测试 |
| PR3 有效秩 | `d_local=n−rank_eff(J)` 与 `n−m` 并列 | 已实现局部有效秩/自由度字段并写入候选与模型报告 |
| PR3 多起点稳定性 | 聚类+跨 seed 稳定性 | 已实现 `cluster_stability`（当前报告 UNSTABLE 并如实保留） |
| PR4 采集函数分型 | 概率/集成/区间分型，区间禁用 EI/PI/UCB | 已实现适用性守卫、区间保守/乐观采集及 `uncertainty_source` 字段；基准改用区间策略 |
| PR4 效率标签 | η+Speedup、离线/真实分离 | 已实现并写入报告 |
| PR1/PR2 报告与文档 | 与 R2 定义和验收一致 | 已重新生成报告并同步 CHANGELOG/SKILL/assets/CV-04/05/06/09 状态表 |
| PR5 离线 Pareto 与可解释性 | 按 R2 §7 设计 | 已实现（2026-12-17）：`pareto.py`（硬约束/软目标分离 + `INFEASIBLE_HARD_CONSTRAINT`、预注册参考点 [1.0,1.0,1.0] 摘要锁定、精确超体积逐代单调、非支配档案、5 分量可辨识性）+ `explain.py`（PDP/置换重要性/局部归因，SHAP 显式降级，非因果声明）；基准报告 `pareto_2026-12-17.json`（18 cases，前沿 5–13 候选，超体积 0.257–0.946）与 `explainability_2026-12-17.json`；真实 PFC 验证 `NOT_RUN` |
| PR6 闭环契约/状态机骨架 | 按 R2 §8 设计 | 已实现离线骨架（2026-12-17）：`closure.py` 三级状态迁移守卫、两级授权（批准参数≠批准运行）、五类运行质量分类与回流策略、预注册独立验证协议（锁定哈希、修订不追溯、`VALIDATION_FAILED` 禁止重复用验证集调参）；测试 `tests/test_calibration_closure.py`；真实 E2E 执行仍需用户 `OPERATION_PERMIT` 授权，保持 `NOT_RUN` |
| PR6 真实闭环最后阶段 | 授权环境 + 多工况数据 + 土尺度扫描齐备后执行 | 就绪门禁已就位（2026-12-17）：`run_pr6_readiness.py` → `pr6_readiness_2026-12-17.json`（E1 许可 / E2 多工况数据 / E3 土尺度扫描 / E4 锁定协议当前全部缺失 → `NOT_READY`）+ `references/CV-PR6-preregistered-validation-protocol-soil-scale.md`（草案未锁定）+ 报告内置授权会话执行手册；四项满足后按手册逐条执行 `closure.py` 状态机，门禁翻转不等于已发生真实运行，E2E 保持 `NOT_RUN` 直至真实回执入账 |

## 6. 仍存在的技术风险与未解决问题

| 编号 | 风险/未解决问题 | 影响 | 当前处置 |
|---|---|---|---|
| R1 | PFC300 有效秩仅约 1.5、共线性严重（max |r|≈0.984） | 任何代理/反演/BO 结论都受数据设计限制；模型选择与特征筛选可能不稳定 | 在 PR1/PR2/PR3 全部报告中固定披露；优先建议新增多工况扫描/新观测，不以算法弥补数据信息不足 |
| R2 | Shapley effects 需要条件分布估计，PFC300 仅 300 条、288 组 | 条件采样高方差，可能无法稳定估计高阶子集 | 预注册条件采样方法、子集预算；不稳定时降级 `CONDITIONAL_SENSITIVITY_APPROX` 并报告 CI；必要时仅报告 1–2 阶近似并声明 |
| R3 | 独立校准集样本有限（外层训练 70% 再分 30% 校准） | conformal 覆盖率 CI 较宽；按组覆盖可能不足 | 报告样本量与 CI；小样本标 `LOW_SAMPLE_CALIBRATION`；如需增大校准样本，使用经证明无泄漏的交叉 conformal 并单列协议 |
| R4 | 真实数据中 ν/强度预测能力仍弱（R² 约 0.68/0.71） | 反演候选对这些通道敏感度与不确定性大 | 保留通道 `FAIL`/弱可辨识标签；PR3 用 J₂ 与模型分歧显式呈现；不得降低门禁 |
| R5 | 文献 DOI/出版状态多数未核实（尤其 Particuology 2026、Powder Technology 2027 条目、BP-RIP-Opt 复现材料） | 方案与后续论文可能引用不实/不可追溯来源 | `algorithm_sources.md` 标 `UNVERIFIED`/`PUBLICATION_STATUS_UNVERIFIED`；在 G0 前完成人工核验或移除该来源依赖；不以未核实文献宣称已实现 |
| R6 | 真实 PFC 独立验证协议需要用户预注册，且当前实验目标与 PFC300 存在域缺口 | PR6 不能直接对实测材料宣称验证；需补土尺度 PFC 扫描 | 保持 `NOT_VERIFIED`/`NOT_RUN`；先补数据域，再按预注册协议验证；PR6 独立授权。**2026-12-17：就绪门禁与草案协议模板已就位（`run_pr6_readiness.py` + 模板），E1–E4 逐项核对，缺口以机器可读报告输出** |
| R7 | 可选依赖环境差异（不同 PFC 内置 Python / 训练环境版本） | 跨环境模型加载失败或数值差异 | 只用带 schema 版本号的 JSON/npz 载荷；加载兼容测试；缺失 `MODEL_UNAVAILABLE`；训练/运行端分离 |
| R8 | 跨数据体系/材料泛化不可由 PFC300 证明 | 误把数值扫描模型用于真实岩石标定 | 所有模型卡绑定数据体系；`DISTRIBUTION_SHIFT`/`OUT_OF_DOMAIN` 显式；真实目标域外只能诊断 |
| R9 | 工程边界上真实 PFC 闭环需要 IT/HL/SV 协作与授权 | 无真实执行环境时无法验收 G6 | 无环境时测试夹具验证状态机；真实环境另行授权；禁止用离线结果替代真实效率。**2026-12-17：授权会话执行手册写入就绪报告（execution_runbook），`OPERATION_PERMIT`/锁定协议工件投放约定（assets/permits、assets/protocols）与契约校验已实现** |

---

## 7. 结论与审批请求

- 本 R2 修订已逐项处理审核意见中的七项必须修改内容与三项工程风险。
- 当前不建议直接按本方案开始 PR1–PR6 新代码开发；建议先完成方案审核批准与 G0 规范冻结（包括 `algorithm_sources.md` 中待核验文献的人工核验），再按 §4 门禁分阶段实施。
- 历史报告（`assets/reports/*_2026-12-12.json`、`level2_inversion.json`、2026-12-16 原型报告）保持原样，不因本修订修改数据。
