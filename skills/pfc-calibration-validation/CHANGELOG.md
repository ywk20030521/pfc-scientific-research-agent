# CHANGELOG

> **版本锁定已解除（2026-12-17）**：6.0.0 作为已发布基线保留；此后恢复语义化递增——CV Skill 当前版本 **6.1.0**（2026-12-17，CV 算法升级四阶段全部离线落地），后续变更按 semver 记入新条目。

## 6.1.0 — 2026-12-17
- **CV-PR5 + CV-PR6 离线决策与守卫（第三迭代，R2 版 2026-12-17）**：
  - `pareto.py`（新增）：离线多目标 Pareto 搜索——硬约束与软目标彻底分离（违反预注册硬约束的候选标 `INFEASIBLE_HARD_CONSTRAINT`，不进前沿，不被加权总分掩盖）；预注册固定超体积参考点（SHA-256 摘要记录，所有 seed/代次共用）；精确超体积（2D 扫描 + 递归切片，无采样，重算逐位一致）与逐代收敛曲线（单调不降）；外部非支配档案（历史非支配解仅被显式支配时移除）；NSGA-II 式非支配排序/拥挤距离/多样性指标；域外（HIGH_EXTRAPOLATION）候选不入前沿；可辨识性按 5 分量分别报告（最小奇异值/有效秩与局部自由度/解集散布/模型分歧/独立工况稳定性=NOT_RUN），汇总分数仅展示不作决策。
  - `explain.py`（新增）：模型无关可解释性——PDP-1D/2D（仅训练域内，域外网格点显式排除）、置换重要性（固定 seed 可复现、RMSE 增量）、留一特征局部归因（交互残差单列）、可选 SHAP 缺失时显式 `SHAP_UNAVAILABLE` 降级；全部输出带「模型归因非物理因果」声明。
  - `run_pareto_benchmark.py`（新增）→ `assets/reports/pareto_2026-12-17.json` + `explainability_2026-12-17.json`：PFC300 分组 70/30（seeds 42/49/61，18 cases）；预注册归一化为逐通道相对误差（s_E=Y*_E、s_ν=0.5 物理上界、s_强度=Y*_σ），预注册参考点 [1.0,1.0,1.0] 与硬约束 E≤0.5（相对误差）；前沿 5–13 个非支配候选、超体积 0.257–0.946、全部单调不降；每 case 输出可行候选数与可行性诊断（不可满足时如实报告，不放宽阈值）；PDP 与直接模型平均一致、置换重要性可复现（E 通道首要特征 PB_E_GPa）；SHAP 显式降级；真实 PFC 验证 `NOT_RUN`。
  - `closure.py`（新增）：真实 PFC 闭环契约/状态机骨架（离线协议层，不调用 HL、不伪造证据）——三级证据状态 `SURROGATE_PREDICTED → PFC_VERIFIED → SCIENTIFICALLY_VALIDATED` 迁移守卫（无真实回执/tool_task_id+data_ref+指标哈希不得离开起点级；mock/合成引用被 spec_contracts 证据守卫拒绝）；两级授权（批准参数≠批准运行，`OPERATION_PERMIT` 单独签发并校验参数快照/条件指纹哈希）；五类运行质量分类（正常收敛/指标提取失败/数值崩溃/配置不一致/破坏模式异常）与回流策略（仅审核通过的正常收敛允许回流；不确定默认不回流；旧版本快照保留）；预注册独立验证协议（登记并锁定内容哈希后方可升级；登记晚于运行判 `PREREGISTRATION_VIOLATION`；修订新建版本不追溯改判历史；未满足全部条款如实 `VALIDATION_FAILED` 并禁止重复用验证集调参直至通过）；目标隔离在协议创建时经 `assert_target_isolation` 强制；报告字段完整性（缺失项标 NOT_RUN/UNKNOWN 不补造）。
- **CV-PR6 最后阶段：真实闭环就绪门禁与执行准备（2026-12-17）**：  - `run_pr6_readiness.py`（新增）→ `assets/reports/pr6_readiness_2026-12-17.json`：按 R2 风险表 R6/R9 的四项前置条件建立就绪门禁——E1 授权环境与用户 `OPERATION_PERMIT`（`assets/permits/OPERATION_PERMIT_*.json`，按 `closure.OperationPermit` 契约校验）、E2 多工况独立目标数据（`training/multicondition_targets/`）、E3 土尺度 PFC 扫描（`training/soil_scale_pfc_scans/`，闭合 PFC300 域缺口）、E4 预注册协议锁定（`assets/protocols/PREREGISTERED_PROTOCOL_*.json`）。当前四项均缺失，状态 `NOT_READY`，真实 PFC E2E `NOT_RUN`；门禁仅核对清单，绝不以清单存在暗示真实运行已发生，离线结果不得替代。
  - `references/CV-PR6-preregistered-validation-protocol-soil-scale.md`（新增，草案未锁定）：工况/通道容限/破坏模式判据/重复性/适用范围九段式模板与锁定登记操作顺序（registered_at 必须早于 executed_at）。
  - 报告内置授权会话执行手册（execution_runbook）：create_trial_request → approve_parameters → issue_operation_permit → 真实执行回执 record_run → 质量分类/回流审核 → 预注册协议登记锁定 → record_validation_result → promote；冻结由用户最终决定（CV-07 §7 责任链）。
  - 新增测试 `tests/test_pr6_readiness.py`（5 项：默认 NOT_READY/模板草案未锁定/手册步骤顺序守卫/有效工件使门禁翻转但 E2E 仍 NOT_RUN/无效许可与未锁定协议不通过门禁）。
- **PR5–PR6 实现全面复核（2026-12-17，用户授权复核）**：新增 `references/CV-PR5-PR6-implementation-review.md`——五维度（权限校验/状态流转/关键数据/异常处理/结果记录）符合性矩阵 + 21 项动态探针。发现并修复 3 处守卫缺口：F1 溯源不完整回执不得升级 `PFC_VERIFIED`；F2a 无 `registered_at` 的锁定协议不得升 `SCIENTIFICALLY_VALIDATED`；F2b 预注册协议通道未全部测量保持 `NOT_VERIFIED`（禁止部分通过，超出协议的通道仅作附加诊断）；F3 基准 `infeasible_never_in_front` 断言对域外排除记录的脆弱性修正（新增 `domain_excluded_records` 计数）。新增回归测试 3 项，全量 424/424 通过；数值结果无回归（超体积 0.2572–0.9464 不变）。用户授权已记录，但真实 PFC E2E 保持 `NOT_RUN`（E2 多工况数据/E3 土尺度扫描/E4 锁定协议仍缺失）。
  - 新增测试 `tests/test_pareto.py`、`tests/test_explain.py`、`tests/test_calibration_closure.py`（支配/超体积精确复算/档案保留/硬约束分离/参考点固定/可辨识性分量/诚实标签；PDP 一致性/置换可复现/域外排除/SHAP 降级/非因果声明；状态机/授权缺失拒绝/质量五分类/回流策略/协议预注册守卫/验证失败与禁止重试/协议修订/报告完整性）；全量测试通过。
  - 更新 CV-06 状态表、`SKILL.md`、`assets/README.md`；`algorithm_sources.md` 不涉及新增文献。

## 6.0.0 — 2026-11-28
- **CV-PR3 + CV-PR4 离线（第二迭代，R2 修正版 2026-12-16）**：
  - `inverse.py`：反演优化统一在归一化参数坐标 `z=(x-l)/(u-l)` 中进行（返回物理单位参数）；新增 `J2=J1+lambda*U` 不确定性候选评分（区间半宽仅作 `INTERVAL_BOUND_CONSERVATIVE` 惩罚，不当作高斯标准差）；每个候选输出局部 Jacobian 奇异值、`effective_rank`、局部有效自由度 `n-rank_eff(J)` 与可行范围；`structural_underdetermination()` 明确 `n-m` 仅为计数下界并列出正则性条件；新增 `cluster_stability()` 跨 seed 聚类稳定性。
  - `run_level2_inversion.py --pr3` → `assets/reports/pr3_inversion_benchmark_2026-12-16.json`：quadratic 与 RBF 核岭均 12/12 响应命中、12/12 等效解、平均生成参数覆盖率 0.850；局部有效秩均为 1、局部有效自由度 4（与计数下界 n-m=2 并列报告）；PR0 一致率 0.167 / 0.300（归一化坐标后与旧基线 0.133 的差异已并列保留在 `legacy_level2_reference`）；J2 lambda 敏感性与聚类稳定性已报告（当前为 UNSTABLE，中心漂移 0.264/0.335）；多模型示例 CONSISTENT_RANGES。所有候选仍为 `inverted_candidate`/非标定/非验证。
  - `acquisition.py` + `bo.py`：新增采集函数适用性守卫——EI/PI/UCB 仅允许经校准的概率预测或集成预测；conformal/区间型不确定性禁用概率分支，改用 `interval_conservative`/`interval_optimistic` 区间上下界策略并标注 `uncertainty_source`。`modules/calibration.py` 新增 `recommend_next_trial()`（传透 uncertainty_source；补偿/等效解强制 `new_observation`）。
  - `run_bo_benchmark.py` → `assets/reports/bo_benchmark_2026-12-16.json`：PFC300 分组 70/30 离线伪 oracle（3 seeds × 8 targets，budget=10，tolerance=1.0）；代理不确定性标为 `INTERVAL_BOUND`，不使用 EI/PI/UCB；`interval_conservative`/`interval_optimistic` 平均最优误差 1.106（random 3.602、LHS 5.065），η vs random 0.610/0.611，同时报告 Speedup（bootstrap 比值 4.45/4.28，均值比 1.70/1.68）；EI 闭式 vs 蒙特卡洛相对差 0.42% 保留为数学核验；离线效率标 `OFFLINE_PSEUDO_ORACLE_EFFICIENCY`，真实 PFC 效率 `REAL_PFC_CALL_EFFICIENCY=NOT_RUN`。
  - 新增/更新测试 `tests/test_inverse_model_agnostic.py`、`tests/test_acquisition_bo.py`（覆盖归一化、J2、有效秩、聚类稳定性、区间守卫、Speedup 标签）；更新 CV-05/CV-06/CV-09、`SKILL.md`、`assets/README.md`。
- **CV-PR1 + CV-PR2 核心（第一迭代，R2 修正版 2026-12-16）**：
  - `sensitivity.py`（纯标准库 + 相关输入 Shapley 使用可选 numpy）：区分三种分析空间——独立输入空间（Morris + Saltelli/Jansen Sobol 一阶/总效应/**真实二阶**）、相关输入空间（经验 `conditional_sensitivity` + kNN 条件期望 `shapley_effects`，含 bootstrap CI 与闭合误差）、反演可辨识性空间（PR0 Jacobian/SVD 交叉核验）。标准 Sobol 仅允许 `uniform_box`，对 `observed_distribution` 显式抛错；`S_Ti-S_i` 改称总高阶份额，真实二阶单列；保留 raw 估计、CI、半样本收敛与 raw 违规计数，裁剪值仅展示且不再单独判 PASS。报告默认 `n_base_samples=512`，门禁 `PASS`；Morris 稳定性仍诚实标 `WARNING`；core5/full10 共线性指标不变（有效秩 1.462/1.553，max VIF 46.35/176.30）。
  - `model_registry.py`：`ModelCard` 增加 `card_schema_version`、`generalization_status`、`calibration`、`effective_rank`、`complexity` 字段并向后兼容旧卡；保持 `verification_status=NOT_RUN` / `data_status=predicted` / 非标定 / 非独立验证。
  - `train_surrogate_benchmark.py` → `assets/reports/surrogate_benchmark_2026-12-16.json` 与 `assets/reports/model_registry_2026-12-16.json`：外层分组 70/30 后，外层训练组再分内层开发集（仅模型选择/超参）与独立校准集（仅 conformal），外层测试集只做最终评价；覆盖率同时报告点估计、样本量 n_cal=52、Wilson 90% CI、区间宽度、按组覆盖；`MODEL_GENERALIZATION_STATUS` 与复杂度门槛已报告；6 张 ModelCard；嵌套协议下门禁 `PASS`，最佳模型 E=full10 RBF（R²=0.9987）、ν=full10 GP（R²=0.6550）、强度=full10 GP（R²=0.6952），conformal 覆盖率 0.907/0.944/0.949。
  - 新增/更新测试 `tests/test_sensitivity.py`、`tests/test_model_registry.py`（覆盖真实二阶、raw 诊断、Shapley/条件敏感性、相关输入拒绝标准 Sobol、ModelCard R2 字段与旧卡兼容）；更新 CV-04/CV-06/CV-09、`SKILL.md`、`assets/README.md`。

- **版本口径统一为 6.0**（与 PFC 生态「一个大脑 + 四职能」6.0 对齐；结构承袭 V1.0）。SKILL 版本 2.4.0 → **6.0.0**；`references/specs/` 11 份文件版本标签统一升 6.0，编号 00–09 与全部交叉引用不变。
- **按标准 Skill 架构重写 `SKILL.md`**：采用 pfc-interaction 6.0 的六段式结构（Scope / Load the authoritative rules before acting / Working procedure / Runtime code and training data / Current capability baseline / Non-negotiable truth rules），新增英文 description 与 `metadata.short-description`；九份规范作为 references 按需加载；明确 CV 不是参数优化器、`CALIBRATED` ≠ `INDEPENDENTLY_VALIDATED` ≠ frozen。
- **新增 Python 契约层 `scripts/pfc_calibration/spec_contracts.py`**（协议层，非真实标定）：把 6.0 规范的关键不可降级区分写成可执行守卫——`EvidenceLabel`（6 类不可互换的证据标签）+ `promote_evidence`（合成/非真实证据无真实运行引用不得升级）；`ValidationStatus` + `assert_status_transition`（标定收敛不得跳独立验证、验证态为终态）；`TargetUse` + `assert_target_isolation`（标定/验证目标泄漏检测）；`SplitStrategy`（CV-09 五种分组）+ `grouped_split` / `assert_no_group_leakage`（拒绝同材料/同参数组随机拆分冒充泛化）；`check_trust_boundary`（跨材料/接触模型/2D-3D 升级 `OUT_OF_DOMAIN`，永不声称标定/验证结果）。`__init__.py` 已导出。
- **测试 78 → 102 全过**：新增 `tests/test_spec_contracts.py` 24 项（证据提升 6 / 状态转换 5 / 目标隔离 3 / 分组防泄漏 6 / 可信边界 5）。原 78 项不变。
- **工作区根目录**：`05_参数识别与标定核心子系统技术规范.md` 由旧 S4 全文换为指向 CV 6.0 新体系的迁移说明；11 份新规范同步到 `docs/规范/CV强制技术规范体系/`；README、CHANGELOG、目录说明同步更新。
- 诚实边界不变：契约层为 `TESTED`（协议层）；真实 PFC 多轮标定 + 独立工况验证仍 `NOT_VERIFIED`；非线性代理/贝叶斯优化/主动学习/多保真/Pareto 为 PLANNED。
- **第二次训练（真实 PFC300）**：`training/PFC300.csv`（300 条，Zenodo 21868039、`REAL_PFC` / `NUMERICAL_PFC_SCAN`）+ `training/split_membership_5runs.csv` + `training/README.md` 使 Skill 自包含；脚本 `scripts/train_pfc300_surrogate.py` 做 5 折 CV + 官方 180/60/60 留出。E R²=0.9992，ν=0.4655，强度=0.5759；报告直接覆盖旧版。
- **PR0 深度审查 + 门控重训**（按评审建议，版本仍锁 6.0.0）：新增 `scripts/pfc_calibration/pr0_audit.py`（数据画像/相关性/残差与误差分布/Jacobian+SVD 可辨识性/EI 数学核验/泄漏门禁）与 `tests/test_pr0_audit.py` 20 项。关键结论：core5 有 2 个近零奇异方向（条件数 7.5e12）、full10 有 8 个，9/10 参数弱可辨识；官方划分存在跨 split 近重复组（core5 的 s23 落入 train/test 两侧），已加分组清洁留出；EI 闭式 vs 蒙特卡洛相对差 0.12%，且 Top1 误差明确为运行前预测量；core5/full10 为先验集，嵌套特征选择 5/5 折选 core5，无留出集调参泄漏；补种子 5 折（seed=42）。
- 测试 102 → **122/122 通过**；`references/PFC-CV-surrogate-training-report.md` 覆盖为 PR0 门控重训报告；两目录 quick_validate valid。仍非参数反演、非真实材料标定，主动学习效率 η 为 `PLANNED`（需真实 PFC oracle）。
- **Level 2 参数反演**（版本仍锁 6.0.0）：新增 `scripts/pfc_calibration/inverse.py`——解析梯度（与数值差分最大差 1.1e-7）、多起点投影 Gauss-Newton/Levenberg-Marquardt、域内投影、等效解检测、解集实用可辨识性（STABLE/MODERATE/NOT_CONSTRAINED）、PR0 一致性交叉核验、单通道消融、结构性自由度分析；新增 `scripts/run_level2_inversion.py` 伪 oracle 基准（`assets/reports/level2_inversion.json`）。所有输出标 `inverted_candidate` / `is_calibration_result=false`。
- Level 2 结论：12 个分组清洁留出目标响应命中率 100%，生成参数以平均 85% 落在解集范围内（包含判定）；但 12/12 存在等效解、5/5 参数在三通道下非 STABLE、结构自由度 n−m=2、PR0 局部 SVD 与解集散布一致率仅 0.133。消融显示加 ν/强度观测使 PB_E_GPa 相对散布 0.539→0.345→0.269，但其余 4 参数基本不变。**判定：可反演到候选参数集合，参数不可唯一识别；非标定、非验证。**
- 新增 `references/PFC-CV-inversion-capability-report.md`（**新文件，不覆盖 PR0 训练报告**）；SKILL/README 能力基线、不可降级规则（反演命中≠唯一真参数）、已知限制已更新。
- 测试 122 → **137/137 通过**（新增 `tests/test_inverse.py` 15 项：梯度 2 / 反演 5 / 等效解与可辨识性 4 / 消融与结构 4）。

## 2.4.0 — 2026-11-28

- **建立 CV 强制技术规范体系 V1.0**：新增 `references/specs/`，含 9 份专项强制规范（01 架构工作流 / 02 数据契约 / 03 关系知识 / 04 可辨识性 / 05 协商试算 / 06 数值标定与代理 / 07 独立验证冻结 / 08 沉淀验收 / 09 训练数据与智能标定模型生命周期）、`00_PFC-CV-spec-index.md` 与正式边界文件 `CV_BOUNDARIES.md`。
- 规范升级要点：CV 定位为参数识别/标定/独立验证唯一计算引擎（非参数优化器）；标定完成与独立验证通过分离；纳入物理知识+数据驱动+主动学习+多保真体系；明确「CV-06 使用模型、CV-09 训练模型」边界；新增双向模型架构、五种分组防泄漏、可信边界与持续学习闭环；写死合成数据 R² 与代理预测不得冒充真实标定的现实约束。
- `CV_BOUNDARIES.md` 升级取代 `skill_boundaries.md` 为权威边界裁定；`s4_calibration_spec.md` 标为历史基线（拆分迁移至 specs/01–09）。
- 更新 `SKILL.md`（新增 Mandatory specifications 章节、Operating procedure 与 references 索引）、`README.md`。代码、测试与诚实边界不变（78/78；真实标定 `NOT_VERIFIED`）；本版本为规范/文档变更。

## 2.3.0 — 2026-11-28

- **修复 P1（严重）EI 排名退化**：`recommend_candidates()` 的 incumbent 改为**固定基线**（调用方 `current_best_error`，缺省为中心点预测误差），不再把候选自身 improvement 纳入 `max(...)`；EI 下限截断为 0，并列时按绝对误差打破。修复前 5 个域内候选仅 2 个不同 EI 值、4 处与误差逆序；修复后 4 个不同值、EI 单调不升、Top1 即最小误差。新增回归测试：`test_ei_not_degenerate_and_non_negative`、`test_incumbent_is_fixed_baseline`。
- **修复 P2（中）不确定性过度自信**：残差 σ 增加数值下限（`1e-6 × 响应均值`，不足时标 `FLOOR`）；预测区间改为**杠杆缩放** `σ·sqrt(1+b'(B'B)⁻¹b)`（特征 z-score 后计算，数值稳定），中心与边界区分（本数据 leverage 1.054→1.130）。零噪声时不再输出 0 宽区间。新增测试：`test_zero_residual_sigma_floored_not_zero`、`test_leverage_widens_interval_outward`。
- 模型 schema 升 `model_version=1.1.0`：新增 `feature_center`/`feature_scale`/`xtx_inv`/`response_scale`/`uncertainty_basis`；`from_dict` 对旧模型向后兼容（无 `xtx_inv` 时杠杆因子退回 1.0）；`SurrogatePrediction.uncertainty_basis` 随预测输出。
- 测试：74 → **78 全过**（新增 4 项：EI 单调、固定 baseline、σ 下限、杠杆单调）。
- 检验工具 `scripts/verify_surrogate_training.py`：符号判定改为弹性阈值 1e-6（修复 P3 假阳性，结构零耦合正确报 `0`）；新增 EI 单调性与不确定性模型诊断。
- 未变：所有预测仍 `NOT_RUN` / `is_calibration_result=false`；合成数据模型仍 `TESTED_SYNTHETIC`；真实标定 `NOT_VERIFIED`。

## 2.2.0 — 2026-11-28

- **五大架构边界适配（`pfc-research-evidence` 恢复）**：架构改为"一个大脑（pfc-interaction，最高统筹地位，唯一调度入口）+ 四个职能"（headless / visualization / research-evidence / calibration-validation）。
- 职责表述更新：科研对象账本、Finding/Evidence、假设、研究反馈、模型验证、通用不确定性由**恢复后的 `pfc-research-evidence`** 主责；本 Skill 保持唯一标定计算引擎定位，产出 CalibrationRecord **内容**，登记与版本管理归 RE，标定结果裁定归 RE，参数冻结由用户经大脑确认（本 Skill 只提建议）。
- 更新文件：`SKILL.md`（定位、能力状态表、references 说明、诚实边界）、`references/skill_boundaries.md`（重写为五大架构归属表）。代码无变更，测试基线不变（57 S4 + 17 代理 = 74 项）。
- 上位规范：`PFC_五大Skill职责边界与共享数据契约规范_V2.0.md`；跨 Skill 调度协议沿用 `PFCI-ORCH-5.0` §5（delegate_request / skill_result）。

## 2.1.0 — 2026-11-28

- **训练代理模型能力**：在模块 5（自动化标定与诊断）内部新增代理模型训练/预测/EI 候选推荐能力，对应 05 规范 P5「代理与自适应优化」，不新增第 7 个模块。
- 新增 `scripts/pfc_calibration/surrogate.py`：纯标准库二次响应面引擎——正规方程+高斯消元拟合、k 折交叉验证（RMSE/R²）、残差预测区间、`IN_DOMAIN`/`NEAR_BOUNDARY`/`HIGH_EXTRAPOLATION` 域检测、Expected Improvement 候选推荐、训练数据 SHA-256 哈希与特征范围记录、JSON 持久化/加载。
- 新增 `scripts/pfc_calibration/synthetic_data.py`：确定性合成数据生成器（4 细观参数 → UCS/E/ν/峰值应变，3 水平全因子 81 样本），数据边界 `SYNTHETIC`，仅供训练管线演示。
- `CalibrationModule` 新增 `train_surrogate()` / `predict_response()` / `recommend_candidates()`；预测一律带 `verification_status=NOT_RUN`、`is_calibration_result=False`、`is_independent_validation=False`；超域候选被排除排名并标高风险。
- 新增 `tests/test_surrogate.py` 17 项测试；全量 74/74 通过（原 57 + 新 17）。合成数据训练模型状态为 `TESTED_SYNTHETIC`，CV R²≈1.0，不构成真实材料标定证据。
- 诚实边界：代理预测不得替代真实 PFC 验证；真实标定与独立工况验证仍为 `NOT_VERIFIED`。

## 2.0.0 — 2026-11-28

- **聚焦唯一功能**：Skill 只负责宏观参数与细观参数调整，移除所有非参数调整功能。
- **扩展为 6 个模块**（按 05 规范六项核心能力）：`MappingModule`（宏观—细观映射）、`IdentifiabilityModule`（可辨识性）、`SensitivityModule`（敏感性与耦合）、`NegotiationModule`（参数确定与协商）、`CalibrationModule`（自动化标定与诊断）、`ValidationModule`（独立验证与冻结）。
- 新增 `scripts/pfc_calibration/modules/`：6 个模块门面 + `ParameterCalibrationEngine` 统一入口（共享同一 `CalibrationProject` 与 `S4CalibrationSubsystem`，保证 C1–C8 状态一致）。
- 新增 `tests/test_modules.py`：8 项六模块验收测试（模块结构、门面共享状态、静态映射拒绝、单目标不可辨识、拟合≠验证、补偿强制新增观测）。
- **移除**：`scripts/pfc_re/`（13 类科研对象账本、Finding/Evidence、假设、研究反馈、模型验证、通用不确定性）、`tests/test_contract.py`（29 项）、RE 相关 references（data_contract / pr_roadmap / technical_report_v0.2 / pr_re0_audit / pr_re1_acceptance）。原内容可从 `_backup_pfc-research-evidence_installed` 恢复。
- 重写 `references/skill_boundaries.md` 为 6 模块聚焦版边界；重写 SKILL.md/README.md。
- 版本 1.0.0 → 2.0.0。诚实基线：真实 PFC 多轮标定 + 独立验证为 `NOT_VERIFIED`。

## 1.0.0 — 2026-11-28

- **重命名**：`pfc-research-evidence` → `pfc-calibration-validation`，定位升级为 PFC2D/PFC3D 细观参数标定与独立验证唯一主责 Skill。
- **合并 05 子系统**：完整并入原 PFC Interaction Skill 5.2.0 的 S4 参数识别与标定核心子系统（原「05 子系统」），含三条不可降级原则、C1–C8 流程、五层关系分析、可辨识性、七步协商、规则库与 Next-Best Experiment、独立验证冻结。
- 新增 `scripts/pfc_calibration/`：7 个 S4 实现模块，已解除对 `pfc-interaction` 内部模块的依赖，可独立导入。
- 新增 `references/s4_calibration_spec.md`：原 05 规范 V2.0 全文（662 行）。
- 新增 `tests/test_s4_*.py`：49 项单元测试，与原有 29 项契约测试合计 78 项。
- 更新 `SKILL.md` / `README.md`：名称、定位、能力基线、边界与资源索引。
- 诚实基线：真实 PFC 多轮标定 + 独立工况验证为 `NOT_VERIFIED`；跨会话 S4 持久化与 RE 的 M1–M6 为 `NOT_IMPLEMENTED`。

## 0.1.0 — 2026-11-27

- 按 WorkBuddy skill-creator 框架初始化并重构为独立 Skill `pfc-research-evidence`。
- 内置 `scripts/pfc_re/` 参考实现：13 类科研对象、状态机、错误码、内容哈希、版本历史、幂等账本、审计日志、JSON 持久化、迁移入口。
- 内置 `tests/test_contract.py`：29 项单元测试全部通过。
- 诚实基线：M1–M6 为 `NOT_IMPLEMENTED`，真实 PFC 端到端为 `NOT_VERIFIED`。
