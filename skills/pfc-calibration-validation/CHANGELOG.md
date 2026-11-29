# CHANGELOG

> **版本锁定 6.0.0**：按用户要求，规范体系与 Skill 版本固定在 6.0；后续训练与审查变更不递增补丁号，全部记入本节。

## 6.0.0 — 2026-11-28

- **版本口径统一为 6.0**（与 PFC 生态「一个大脑 + 四职能」6.0 对齐；结构承袭 V1.0）。SKILL 版本 2.4.0 → **6.0.0**；`references/specs/` 11 份文件版本标签统一升 6.0，编号 00–09 与全部交叉引用不变。
- **按标准 Skill 架构重写 `SKILL.md`**：采用 pfc-interaction 6.0 的六段式结构（Scope / Load the authoritative rules before acting / Working procedure / Runtime code and training data / Current capability baseline / Non-negotiable truth rules），新增英文 description 与 `metadata.short-description`；九份规范作为 references 按需加载；明确 CV 不是参数优化器、`CALIBRATED` ≠ `INDEPENDENTLY_VALIDATED` ≠ frozen。
- **新增 Python 契约层 `scripts/pfc_calibration/spec_contracts.py`**（协议层，非真实标定）：把 6.0 规范的关键不可降级区分写成可执行守卫——`EvidenceLabel`（6 类不可互换的证据标签）+ `promote_evidence`（合成/非真实证据无真实运行引用不得升级）；`ValidationStatus` + `assert_status_transition`（标定收敛不得跳独立验证、验证态为终态）；`TargetUse` + `assert_target_isolation`（标定/验证目标泄漏检测）；`SplitStrategy`（CV-09 五种分组）+ `grouped_split` / `assert_no_group_leakage`（拒绝同材料/同参数组随机拆分冒充泛化）；`check_trust_boundary`（跨材料/接触模型/2D-3D 升级 `OUT_OF_DOMAIN`，永不声称标定/验证结果）。`__init__.py` 已导出。
- **测试 78 → 102 全过**：新增 `tests/test_spec_contracts.py` 24 项（证据提升 6 / 状态转换 5 / 目标隔离 3 / 分组防泄漏 6 / 可信边界 5）。原 78 项不变。
- **工作区根目录**：`05_参数识别与标定核心子系统技术规范.md` 由旧 S4 全文换为指向 CV 6.0 新体系的迁移说明；11 份新规范同步到 `docs/规范/CV强制技术规范体系/`；README、CHANGELOG、目录说明同步更新。
- 诚实边界不变：契约层为 `TESTED`（协议层）；真实 PFC 多轮标定 + 独立工况验证仍 `NOT_VERIFIED`；非线性代理/贝叶斯优化/主动学习/多保真/Pareto 为 PLANNED。
- **第二次训练（真实 PFC300）**：`training/PFC300.csv`（300 条，Zenodo 21868039、`REAL_PFC` / `NUMERICAL_PFC_SCAN`）+ `training/split_membership_5runs.csv` + `training/README.md` 使 Skill 自包含；脚本 `scripts/train_pfc300_surrogate.py` 做 5 折 CV + 官方 180/60/60 留出。E R²=0.9992，ν=0.4655，强度=0.5759；报告直接覆盖旧版。
- **PR0 深度审查 + 门控重训**（按评审建议，版本仍锁 6.0.0）：新增 `scripts/pfc_calibration/pr0_audit.py`（数据画像/相关性/残差与误差分布/Jacobian+SVD 可辨识性/EI 数学核验/泄漏门禁）与 `tests/test_pr0_audit.py` 20 项。关键结论：core5 有 2 个近零奇异方向（条件数 7.5e12）、full10 有 8 个，9/10 参数弱可辨识；官方划分存在跨 split 近重复组（core5 的 s23 落入 train/test 两侧），已加分组清洁留出；EI 闭式 vs 蒙特卡洛相对差 0.12%，且 Top1 误差明确为运行前预测量；core5/full10 为先验集，嵌套特征选择 5/5 折选 core5，无留出集调参泄漏；补种子 5 折（seed=42）。
- 测试 102 → **122/122 通过**；`references/PFC-CV代理模型训练结果检验报告.md` 覆盖为 PR0 门控重训报告；两目录 quick_validate valid。仍非参数反演、非真实材料标定，主动学习效率 η 为 `PLANNED`（需真实 PFC oracle）。
- **Level 2 参数反演**（版本仍锁 6.0.0）：新增 `scripts/pfc_calibration/inverse.py`——解析梯度（与数值差分最大差 1.1e-7）、多起点投影 Gauss-Newton/Levenberg-Marquardt、域内投影、等效解检测、解集实用可辨识性（STABLE/MODERATE/NOT_CONSTRAINED）、PR0 一致性交叉核验、单通道消融、结构性自由度分析；新增 `scripts/run_level2_inversion.py` 伪 oracle 基准（`assets/reports/level2_inversion.json`）。所有输出标 `inverted_candidate` / `is_calibration_result=false`。
- Level 2 结论：12 个分组清洁留出目标响应命中率 100%，生成参数以平均 85% 落在解集范围内（包含判定）；但 12/12 存在等效解、5/5 参数在三通道下非 STABLE、结构自由度 n−m=2、PR0 局部 SVD 与解集散布一致率仅 0.133。消融显示加 ν/强度观测使 PB_E_GPa 相对散布 0.539→0.345→0.269，但其余 4 参数基本不变。**判定：可反演到候选参数集合，参数不可唯一识别；非标定、非验证。**
- 新增 `references/PFC-CV参数反演能力检验报告.md`（**新文件，不覆盖 PR0 训练报告**）；SKILL/README 能力基线、不可降级规则（反演命中≠唯一真参数）、已知限制已更新。
- 测试 122 → **137/137 通过**（新增 `tests/test_inverse.py` 15 项：梯度 2 / 反演 5 / 等效解与可辨识性 4 / 消融与结构 4）。

## 2.4.0 — 2026-11-28

- **建立 CV 强制技术规范体系 V1.0**：新增 `references/specs/`，含 9 份专项强制规范（01 架构工作流 / 02 数据契约 / 03 关系知识 / 04 可辨识性 / 05 协商试算 / 06 数值标定与代理 / 07 独立验证冻结 / 08 沉淀验收 / 09 训练数据与智能标定模型生命周期）、`00_PFC-CV强制技术规范总索引.md` 与正式边界文件 `CV_BOUNDARIES.md`。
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
