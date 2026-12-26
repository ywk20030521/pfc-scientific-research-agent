# CV 算法文献来源与复现追踪表

> 对应方案：`CV-calibration-upgrade-plan-PR1-PR6.md`（R2）。
> 建立日期：2026-12-16。
> 用途：为 CV-PR1–PR6 的算法来源、复现证据、可迁移性与核验状态建立可追溯记录。
> 核验规则：本表在未联网核实前**不宣称任何 DOI 或出版状态已核实**；未核实来源不得在报告或论文中作为已验证文献引用，也不得据此宣称某算法已实现。

## 0. 状态字段约定

| 状态 | 含义 |
|---|---|
| `RECORDED_IN_REPO` | 仅在本仓库文档/报告中已有记录；本次修订未联网复核 |
| `UNVERIFIED` | 来源存在方向性线索，但作者/题名/期刊/年份/DOI 未核验 |
| `PUBLICATION_STATUS_UNVERIFIED` | 出版状态未核实；若日期晚于方案编写日期，不得按已发表文献引用 |
| `UNVERIFIED_NO_METADATA` | 缺少可核验的题名/作者/DOI，无法建立来源链 |
| `PENDING_REPRO` | 算法可参考，但缺少独立复现附件（公式、参数、实验设置） |
| `PLANNED` / `NOT_IMPLEMENTED` | CV 对应实现尚未提交证据，仅有规划 |

## 1. 算法方法来源

| ID | 文献/方法（作者、题名、期刊、年份） | DOI / 出版状态 | 原始算法 | 数据类型 | 可迁移部分 | 不可迁移/原研究假设 | CV 实现入口（PR） | 复现证据 |
|---|---|---|---|---|---|---|---|---|
| A01 | Morris, *Factorial sampling plans for preliminary computational experiments*, Technometrics, 1991（题名/作者为方法惯用引用，**未联网复核**） | `UNVERIFIED` | Morris 基本效应筛选（μ*、σ） | 通用计算模型（非特定 DEM） | 归一化参数盒上的基本效应与多 seed 稳定性 | 原假设/层级需在 CV 中显式声明 | `sensitivity.morris_screen`（PR1） | `sensitivity_2026-12-16.json` 含多 seed Kendall τ 稳定性（部分响应 WARNING）；`tests/test_sensitivity.py` |
| A02 | Sobol / Saltelli / Jansen 方差分解估计量（具体版本与文献元数据待核验） | `UNVERIFIED` | Saltelli/Jansen 一阶、总效应；直接二阶估计 | 通用计算模型 | 独立输入空间的一阶/总效应/二阶与 CI | 仅独立输入有效；相关输入不得套用（代码对 observed_distribution 显式抛错） | `sensitivity.sobol_indices`（PR1） | `sensitivity_2026-12-16.json` 含 raw 估计、bootstrap CI、收敛诊断与真实二阶项；`tests/test_sensitivity.py` 覆盖 raw 诊断与相关输入拒绝 |
| A03 | Shapley effects for correlated inputs（Song/Nelson/Staum 方向，具体元数据待核验） | `UNVERIFIED` | 以 `v(S)=Var(E[Y|X_S])/Var(Y)` 定义特征函数，计算 Shapley 值 | 通用相关输入模型 | 相关输入方差分配与公平归因 | 需条件分布/条件采样；kNN 近似有偏；高维子集成本高；不构成因果 | `sensitivity.shapley_effects` / `conditional_sensitivity`（PR1） | `sensitivity_2026-12-16.json` 含 kNN 条件期望 Shapley、bootstrap CI、闭合误差与条件敏感性；源码标注 `approximation=True`；`tests/test_sensitivity.py` |
| A04 | Powder Technology 2027-02-28 Morris + RSM 条目（用户材料提及） | `PUBLICATION_STATUS_UNVERIFIED`（编写日期 2026-12-16 时尚未见刊）；作者/题名/DOI 未提供 | 报告称 Morris 筛选 + 响应面降维 | 未核实 | 仅作方法方向参考 | 不得作为已发表文献引用 | 仅对应 PR1 方法思路 | 无复现附件；G0 前需补元数据或移除依赖 |
| A05 | BP-RIP-Opt（用户材料提及） | `UNVERIFIED_NO_METADATA` | 报告称“代理模型 + 反向输入传播/逆向优化”及互信息/Spearman/回归权重敏感性 | 未核实 | 反演思路参考 | 具体损失函数、网络结构、训练设置、实验条件未提供 | `inverse.py` 多起点 LM 为独立实现，不声称复现 BP-RIP-Opt（PR3） | 无独立复现附件；需补公式/参数/对比实验或明确不引用 |
| A06 | GP-LHS（Computers and Geotechnics 2025，用户材料提及） | `UNVERIFIED`（作者/题名/DOI 未提供） | Gaussian Process + Latin Hypercube Sampling | 未核实 | 采样与小样本 GP 代理思路 | 原研究材料/参数空间与 PFC300 不同 | 原型 `model_registry.gaussian_process`；`bo` 离线基准（PR2/PR4） | 原型报告有 GP 后验覆盖不足记录（v2 报告）；不得把 GP 后验当已校准分布 |
| A07 | XGBoost-SVR 集成（Particuology 2026，用户材料提及） | `UNVERIFIED`；DOI 待核实 | 报告称 XGBoost + SVR 集成 | 未核实 | 树模型/核方法集成作为可选代理候选 | 原论文数据体系、样品/参数与 PFC300 不同；不迁移其数值结论 | 可选依赖模型族（PR2，**未实现**） | 无；需补 DOI/元数据与可选依赖隔离测试 |
| A08 | 两阶段代理 + 贝叶斯优化（GBM 多矿物，用户材料提及） | `UNVERIFIED_NO_METADATA` | 报告称两阶段代理 + BO | 未核实 | 代理辅助优化/阶段化流程思路 | 未提供论文元数据与实验协议 | `bo.py` 标准 EI/PI/UCB 为独立实现（PR4） | 无；需补来源与复现对照 |
| A09 | Powder Technology 2026 可解释机器学习（SHAP + PDP + 嵌套交叉验证，用户材料提及） | `UNVERIFIED`（作者/题名/DOI 未提供） | 报告称 SHAP + PDP + 嵌套 CV | 未核实 | 可解释性与嵌套验证思路 | 具体数据集与因果解释不能直接迁移；SHAP 不等于物理因果 | `explain.py`（PR5，**未实现**） | 无；需补元数据与实现/测试 |
| A10 | 标准方法（GBM/随机森林、GP、NSGA-II、EI/PI/UCB、conformal prediction 等） | 标准方法学来源待按需补充到本表 | 通用算法 | 通用 | 由 CV 以纯标准库/numpy 独立实现并测试 | 不引用未经核验的特定论文结论 | `model_registry.py`、`acquisition.py`、`bo.py`、`pareto.py`（规划） | 现有单元测试（`test_model_registry.py`、`test_acquisition_bo.py`）；PR5 待实现 |

> 说明：A01–A03 为方法学常用名称，仅为追踪占位；在完成题名/作者/DOI 离线或联网核验前，均按 `UNVERIFIED` 处理，不得在方案/报告中写成已核实引用。A04–A09 来自用户审核材料转述，仓库内未保存原文元数据；需补全后才可作为正式参考文献。

## 2. 数据来源（非算法文献，供来源链核对）

以下仅记录仓库已有文档中的信息，本次修订未联网重新核验。

| ID | 数据 | 来源 / DOI（仓库记录） | 许可 | 保真/体系 | 核验状态 |
|---|---|---|---|---|---|
| D01 | PFC300 | Zenodo 21868039（仓库未记录具体 DOI 字符串） | CC BY 4.0（按 `OPEN_DATA_REGISTER.md`） | PFC3D PB+SJ GBM / `NUMERICAL_PFC_SCAN` | `RECORDED_IN_REPO` |
| D02 | 4TU Yade 三轴 | DOI `10.4121/16632559` | CC0 | Yade 线性接触 / `OPEN_DEM_NUMERICAL` | `RECORDED_IN_REPO` |
| D03 | Sand Triaxial Database | DOI `10.4121/086847a6-ba39-4d66-973b-6b93028c7ad8` | CC BY 4.0 | 实测目标（域低于 PFC300） | `RECORDED_IN_REPO` |
| D04 | Rockfill Database | DOI `10.5281/zenodo.14665504` | CC BY 4.0 | 实测目标 | `RECORDED_IN_REPO` |
| D05 | Cullinan/砂岩数据 | DOI `10.5281/zenodo.17584463` | 按 `experimental_targets_2026-12-12.json` 记录 | 实测目标 | `RECORDED_IN_REPO` |

## 3. 待补清单（G0 规范冻结前）

1. 核实 A01–A03 的准确题名、作者、期刊卷期、年份与 DOI（联网或图书馆数据库核验并记录核验日期）。
2. 补全 A04–A09 的作者、题名、期刊、年份、DOI、出版状态；无法核实者不得作为依据引用；2027 条目不得按已发表文献处理。
3. 为 BP-RIP-Opt（A05）补充算法步骤、损失函数、实验设置或明确声明 CV 不以其为复现目标。
4. 为每项真正进入实现的算法补“原文公式 → CV 公式 → 代码入口 → 单元测试/报告证据”四段映射。
5. 在联网核验前，所有 `UNVERIFIED` 不得升级为 `VERIFIED`；任何报告/论文引用前必须已完成核验。
