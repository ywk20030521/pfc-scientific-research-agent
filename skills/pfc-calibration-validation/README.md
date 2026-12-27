# pfc-calibration-validation · 6.0.0（版本锁定）

PFC Calibration & Validation Skill —— PFC 科研中**唯一**负责细观参数识别、宏观响应复现、数值标定与独立工况验证的专业计算引擎。只负责一个功能：**宏观参数与细观参数调整**。

> 建立一套具有物理依据、可辨识、可复现的细观参数，使 PFC 模型在指定宏观力学响应上复现真实材料/试验，并通过独立工况验证其可信度与适用范围。

该功能拆为 6 个模块。CV 不是参数优化器：拟合误差小只是必要条件，独立验证是核心交付。原 RE-Skill 的账本、Finding/Evidence、假设、研究反馈、模型验证、通用不确定性等非参数调整能力归恢复后的 `pfc-research-evidence`。

## Mandatory specifications

本 Skill 受 **CV 强制技术规范体系 6.0** 约束（与 PFC 生态 6.0 对齐，结构承袭 V1.0）：`references/specs/` 下 9 份专项强制规范（01–09）+ 总索引（00）+ 职责边界文件（`CV_BOUNDARIES.md`）。启动任何任务前先读总索引，再按任务读对应规范。规范涵盖架构工作流、数据契约、宏细观关系、可辨识性、协商试算、数值标定与代理、独立验证冻结、知识沉淀验收、训练数据与智能标定模型生命周期。CV-06 使用模型，CV-09 训练与管理模型。九份规范是九个约束层级，不是九个代码模块；代码仍为 6 模块结构。规范为目标与验收口径，描述的能力不自动等同于已实现。

工作区副本：`docs/规范/CV强制技术规范体系/`；根目录旧 05 规范已换为指向新体系的迁移说明。

## The six modules

| # | 模块 | 类 | 解决的问题 |
|---|---|---|---|
| 1 | 宏观—细观映射 | `MappingModule` | 哪些细观参数影响哪些宏观指标、通过什么机制 |
| 2 | 参数可辨识性分析 | `IdentifiabilityModule` | 现有数据能否区分不同参数 |
| 3 | 参数敏感性与耦合分析 | `SensitivityModule` | 哪些参数重要、哪些相互影响 |
| 4 | 参数确定与协商 | `NegotiationModule` | 参数值/范围如何与实验者逐一确定 |
| 5 | 自动化标定与诊断 | `CalibrationModule` | 如何组织计算、比较结果、选下一步试算 |
| 6 | 独立验证与冻结 | `ValidationModule` | 参数是否有预测能力与适用边界，何时冻结 |

`ParameterCalibrationEngine` 统一门面把 6 个模块接到同一个项目与工作流状态。

模块 5 内置**代理模型**训练能力（不新增模块）：二次响应面 + k 折交叉验证 + Expected Improvement 候选推荐 + 外推守卫。

- 第一次训练：`generate_synthetic_dataset()`（81 样本，SYNTHETIC），仅演示训练管线，`TESTED_SYNTHETIC`；
- 第二次训练：`training/PFC300.csv`（300 条真实 PFC 参数→宏响应记录，REAL_PFC），运行 `scripts/train_pfc300_surrogate.py`。E 通道 CV R²≈0.999，ν≈0.40、强度≈0.58（二次面学不动）；模型状态 `TESTED_NOT_REAL_ENV` / `REAL_DATA_TRAINED`。报告见 `references/PFC-CV-surrogate-training-report.md`。
- PR0 门控重训（Level 1，版本仍锁 6.0.0）：新增 `scripts/pfc_calibration/pr0_audit.py`，完成数据画像、相关性、误差分布、Jacobian+SVD 可辨识性、EI 数学核验与泄漏门禁。结论：core5 有 2 个近零奇异方向、full10 有 8 个；官方划分存在跨 split 近重复组，已补分组清洁留出；EI 闭式与蒙特卡洛一致。
- Level 2 参数反演（版本仍锁 6.0.0）：新增 `scripts/pfc_calibration/inverse.py`（解析梯度 + 多起点投影 Gauss-Newton/LM + 等效解检测 + 解集可辨识性 + 通道消融）与 `scripts/run_level2_inversion.py`。伪 oracle：12/12 目标可复现响应、12/12 存在等效解、5/5 参数非 STABLE、自由度 2、PR0 一致率 0.133。结论：**能反演到候选参数集合，但参数不可唯一识别**。报告见 `references/PFC-CV-inversion-capability-report.md`，结果见 `assets/reports/level2_inversion.json`。

代理预测永远标 `NOT_RUN` / `is_calibration_result=False`；反演输出永远标 `inverted_candidate`，不得替代真实 PFC 验证；真实材料标定仍 `NOT_VERIFIED`。

## Current status

| 能力 | 状态 |
|---|---|
| 6 个能力模块 + 统一门面 | `TESTED`（8/8 模块测试） |
| S4 引擎（契约/关系/可辨识性/协商/规则/下一步试验/C1–C8） | `TESTED`（49/49 测试） |
| 代理模型训练/预测/EI推荐（合成数据演示） | `TESTED_SYNTHETIC`（21/21 测试，CV R²≈1.0；EI 排名单调性已修复） |
| 第二次训练（真实 PFC300，300 条） | `TESTED_NOT_REAL_ENV` / `REAL_DATA_TRAINED`（E R²≈0.999，ν≈0.40，强度≈0.58） |
| PR0 深度审查 + 门控重训（Level 1） | `TESTED` / `REAL_DATA_TRAINED`（可辨识性证据为负；EI 数学正确；分组清洁留出已补；η 仍 `PLANNED`） |
| Level 2 参数反演（伪 oracle） | `TESTED` / `REAL_DATA_TRAINED`（15/15 反演测试；响应命中 100%，但 12/12 等效解、5/5 参数非 STABLE；参数不可唯一识别，非标定） |
| CV 6.0 规范契约层（证据标签/状态/目标隔离/分组防泄漏/可信边界） | `TESTED`（24/24 契约测试，协议层） |
| 真实 PFC 多轮标定 + 独立工况验证 | `NOT_VERIFIED` |
| 非线性代理 / 贝叶斯优化 / 主动学习 / 多保真 / Pareto | `NOT_IMPLEMENTED` / PLANNED |
| 跨会话持久化 | `NOT_IMPLEMENTED` |
| 原 RE 科研模块（账本/Finding/Evidence/假设/反馈） | `NOT_APPLICABLE`（归恢复后的 `pfc-research-evidence`） |

设计层测试通过不代表材料参数定量标定成功或科学验证成立；合成数据训练的代理模型不是真实材料证据。

> 发布包不包含开发期 `tests/` 目录。上表的测试数字是源仓库历史验证记录；
> 安装版应通过 `verify_surrogate_training.py`、`run_level2_inversion.py`
> 等可执行脚本复核，不得仅凭 README 数字声明当前安装版 TESTED。

## Layout (standard Skill structure)

```text
pfc-calibration-validation/
|-- SKILL.md                    # required: metadata + instructions
|-- README.md
|-- LICENSE                     # MIT
|-- CHANGELOG.md
|-- scripts/                    # executable code
|   |-- pfc_calibration/
|   |   |-- modules/            # 6 个能力模块 + ParameterCalibrationEngine 门面
|   |   |-- surrogate.py        # 代理模型引擎（响应面/CV/EI/外推守卫）
|   |   |-- pr0_audit.py        # PR0 审查协议（画像/相关性/残差/可辨识性/EI/泄漏）
|   |   |-- inverse.py          # Level 2 反演（梯度/多起点 GN-LM/等效解/解集可辨识性/消融）
|   |   |-- synthetic_data.py   # 确定性合成数据生成器（SYNTHETIC）
|   |   |-- spec_contracts.py   # CV 6.0 规范契约层（证据标签/状态/分组防泄漏/可信边界）
|   |   `-- s4_*.py             # S4 契约/关系/可辨识性/协商/规则/下一步/编排
|   |-- verify_surrogate_training.py
|   `-- run_level2_inversion.py     # Level 2 伪 oracle 反演基准
|-- references/
|   |-- specs/                  # 强制技术规范体系 6.0（00-09 + CV_BOUNDARIES.md）
|   |-- s4_calibration_spec.md  # 历史基线（已拆分至 specs/）
|   |-- skill_boundaries.md     # 历史版边界（权威版见 specs/CV_BOUNDARIES.md）
|   |-- PFC-CV功能框架与性能综合评价.md
|   |-- PFC-CV-surrogate-training-report.md
|   |-- PFC-CV-inversion-capability-report.md
|   `-- PFC标定外部数据核验与下载报告.md
|-- training/                   # 训练数据（PFC300.csv + README，REAL_PFC）
|-- assets/                     # generated artifacts, not loaded into context
|   `-- reports/
|       |-- surrogate_verification_2026-11-28.json
|       |-- pfc300_training_2026-11-28.json
|       `-- level2_inversion.json
`-- tests/                      # verification suite (137 tests)
    |-- test_modules.py         # 8 项
    |-- test_s4_*.py            # 49 项
    |-- test_surrogate.py       # 21 项
    |-- test_spec_contracts.py  # 24 项（CV 6.0 契约层）
    |-- test_pr0_audit.py       # 20 项（PR0 审查协议）
    `-- test_inverse.py         # 15 项（Level 2 反演）
```

## Run tests

```bash
python -m unittest discover -s tests -v
```

## Install

将整个目录复制到用户级 Skill 目录：

```text
<你的用户目录>/.workbuddy/skills/pfc-calibration-validation/
```

安装后需重启会话或按宿主提示使新 Skill 生效。

## License

MIT
