---
name: pfc-calibration-validation
description: This skill should be used as the sole professional computation engine for meso-parameter identification, macro-response reproduction, numerical calibration and independent validation in PFC2D/PFC3D studies. It owns exactly one function — establishing a physically grounded, identifiable, reproducible set of meso parameters that reproduces target macro mechanical responses and survives independent working conditions — implemented as six capability modules (mapping / identifiability / sensitivity / negotiation / calibration / validation) plus a shared surrogate-model asset. It is NOT a parameter optimizer. Use for 细观参数标定、参数识别、宏细观关系、可辨识性、参数协商、标定方案、独立验证、参数冻结、代理模型训练; requires itasca-mcp and a licensed PFC engine for real runs. Formal CalibrationRecord registration belongs to pfc-research-evidence; orchestration belongs to pfc-interaction.
metadata:
  short-description: Sole meso-parameter identification, calibration and independent-validation engine for PFC research
  agent_created: true
  version: 6.0.0
license: MIT
---

# PFC Calibration & Validation Skill

> **版本锁定：6.0.0。** 规范体系与 Skill 版本均固定在 6.0；训练迭代、PR0 门控与文档更新不再递增补丁号。变更只记入 `CHANGELOG.md` 的 6.0.0 条目。

## Scope

Act as the **sole professional computation engine** for meso-parameter identification, macro-response reproduction, numerical calibration and independent working-condition validation. Own **exactly one function**:

> 建立一套具有物理依据、可辨识、可复现的细观参数，使 PFC 模型在指定宏观力学响应上复现真实材料/试验，并通过独立工况验证其可信度与适用范围。

CV is **not** a parameter optimizer. Parameter search is only one computational means to a calibration end. The success criterion is not an error-minimizing parameter set but a reproducible parameter system that survives independent validation and has a declared applicability domain.

The function is decomposed into six capability modules (not seven, not nine — the nine specs are constraint layers, not code modules):

| # | 模块 | 英文 | 解决的问题 |
|---|---|---|---|
| 1 | 宏观—细观映射 | `MappingModule` | 哪些细观参数影响哪些宏观指标、通过什么机制 |
| 2 | 参数可辨识性分析 | `IdentifiabilityModule` | 现有实验数据能否区分不同参数 |
| 3 | 参数敏感性与耦合分析 | `SensitivityModule` | 哪些参数重要、哪些参数相互影响 |
| 4 | 参数确定与协商 | `NegotiationModule` | 参数值、范围与依据如何与实验者逐一确定 |
| 5 | 自动化标定与诊断 | `CalibrationModule` | 如何组织计算、比较结果、选择下一步试算（含代理模型**使用**） |
| 6 | 独立验证与冻结 | `ValidationModule` | 参数是否具备预测能力与适用边界，何时可冻结 |

`ParameterCalibrationEngine` is the single facade wiring all six modules to one `CalibrationProject` and one `S4CalibrationSubsystem`, so C1–C8 workflow state stays consistent (guard test: `test_facade_shares_workflow_state`).

Functional-skill ownership in the five-skill architecture (one brain + four functions):

| Skill | Owns | CV relation |
|---|---|---|
| `pfc-interaction` (IT) | Interaction + sole orchestration: discussion, decisions/authorizations, four-stage flow | CV receives delegated tasks; never asks the user for authorization directly |
| `pfc-research-evidence` (RE) | The unique formal research ledger: hypotheses/criteria, Evidence/Finding, CalibrationRecord registration | CV **produces** CalibrationRecord content; RE registers it |
| `pfc-calibration-validation` (CV) | Parameter identification, calibration, independent validation, freeze recommendation | this skill |
| `pfc-headless` (HL) | PFC execution, Run lifecycle, sole authority on run state, raw capture | CV submits run requests; consumes `tool_task_id` / `data_ref` only |
| `pfc-scientific-visualization` (SV) | Derived metrics, statistics, charts, 3D rendering | CV consumes standardized macro metrics, never rebuilds the analysis engine |

Never start PFC, control a Run, clean data, render charts, keep a second research ledger, or call another functional skill directly. All cross-skill work goes through IT.

## Load the authoritative rules before acting

The nine mandatory specs in `references/specs/` are binding. **Read `00_PFC-CV强制技术规范总索引.md` first, then the relevant专项 spec for the task.** Resolve conflicts in this order:

| Spec | Governs |
|---|---|
| `00_PFC-CV强制技术规范总索引.md` | Spec hierarchy, version, priority, six modules, seven最高原则, status/evidence labels, delivery standard |
| `01_CV总体架构与标定验证工作流强制规范.md` | Architecture, lifecycle, C1–C8, state machine, three key boundaries |
| `02_CV标定数据与模型条件契约强制规范.md` | Four data classes, five parameter classes, target-purpose isolation, condition fingerprint |
| `03_CV宏观细观关系与机制知识强制规范.md` | Five-layer relations, evidence grades E0–E5, contact-model-specific rule library, static-mapping rejection |
| `04_CV参数敏感性可辨识性与耦合分析强制规范.md` | Local/global sensitivity, interaction, compensation, identifiability ("sensitive ≠ identifiable") |
| `05_CV参数协商与最优试算强制规范.md` | Seven-step negotiation, B scheme, ten mandatory rules, Next-Best Experiment |
| `06_CV数值标定与代理模型强制规范.md` | Four computation layers L1–L4, objective function, real-PFC loop, surrogate **use**, trust boundary |
| `07_CV独立工况验证与参数冻结强制规范.md` | Calibration/validation separation, four-dimension validation, five validation states, freeze responsibility chain |
| `08_CV参数知识沉淀与质量验收强制规范.md` | Traceability, failed trials, four-layer testing, scientific-validity acceptance |
| `09_CV训练数据与智能标定模型生命周期强制规范.md` | Training-data assets, bidirectional model, five grouped splits, model register/update, continual-learning loop |
| `CV_BOUNDARIES.md` | Five-skill ownership matrix, forbidden behaviors, four-layer responsibility split |

For a large spec, grep for the relevant section instead of loading it whole. `references/s4_calibration_spec.md` (S4 V2.0) and `references/skill_boundaries.md` are **historical baselines** — their content migrated into the 6.0 spec system; if they conflict, the 6.0 specs win. Never claim a designed capability is implemented without evidence (see status table below).

## Working procedure

1. Read `references/specs/00_PFC-CV强制技术规范总索引.md`, then the relevant专项 spec. Obey the seven最高原则: 科学关系先于调参；每参数独立论证但不孤立确定（B 方案）；真实 PFC 结果为计算依据；独立验证为标定成功必要条件；参数冻结由科研判断决定；训练-物理-试算-验证闭环；模型输出带可信边界。
2. Read `references/specs/CV_BOUNDARIES.md` to classify each action. This skill does not execute PFC, orchestrate skills, or keep a research ledger.
3. Create the engine with the unified facade: `ParameterCalibrationEngine(project)`; all six modules share one project and workflow state.
4. Advance modules 1→6: mapping builds relations → identifiability/sensitivity diagnose → negotiation produces per-parameter and group decisions → calibration searches and picks the next trial → validation runs independent conditions and proposes freeze.
5. Before any search, verify model conditions and macro–micro relations; never blind-tune. Register each real trial with a true `tool_task_id` (C6); mark missing upstream metadata `UNKNOWN` / `NOT_VERIFIED`.
6. Use the surrogate only as a candidate generator (L3). Every final candidate must be recomputed by a real PFC run (L4) through IT→HL→SV→CV. Predictions stay `predicted` / `NOT_RUN`; out-of-domain candidates never drive a real run.
7. Keep calibration targets and independent-validation targets isolated; never leak held-out conditions into parameter selection or surrogate training.
8. Generate a freeze recommendation only when硬约束 satisfied + independent validation passed + evidence traceable. CV proposes; RE reviews/registers; IT organizes user confirmation; the user decides. Do not fabricate approval.
9. Output must carry parameter IDs, condition fingerprint, verification status, applicability domain, limitations and counter-evidence. Missing fields = incomplete delivery.

## Runtime code and training data

| Path | Use |
|---|---|
| `scripts/pfc_calibration/modules/` | 6 capability modules + `ParameterCalibrationEngine` facade |
| `scripts/pfc_calibration/s4_contracts.py` | Parameter five classes, E0–E5, relation six states, condition fingerprint, 12 objects |
| `scripts/pfc_calibration/spec_contracts.py` | CV 6.0 spec vocabulary: evidence labels, validation states, data fidelity, grouped split & leakage guard |
| `scripts/pfc_calibration/s4_relation.py` | Five-layer relations, static-mapping rejection, local sensitivity |
| `scripts/pfc_calibration/s4_identifiability.py` | Five questions, equivalent solutions, coupling four questions, blind-search rejection |
| `scripts/pfc_calibration/s4_negotiation.py` | Seven-step negotiation, B-scheme parameter groups |
| `scripts/pfc_calibration/s4_rules.py` | 12 rules + PBM mapping + E0–E5 experience library + counterexample negation |
| `scripts/pfc_calibration/s4_next_experiment.py` | Information-gain scoring, compensation→mandatory new observation |
| `scripts/pfc_calibration/s4_calibration.py` | C1–C8 orchestration facade, fit/calibration/validation三分, freeze |
| `scripts/pfc_calibration/surrogate.py` | Quadratic response surface, k-fold CV, prediction intervals, domain guard, EI ranking, JSON persistence |
| `scripts/pfc_calibration/synthetic_data.py` | Deterministic SYNTHETIC generator (training-pipeline demo only) |
| `scripts/verify_surrogate_training.py` | Reproducible 8-dimension verification script (first, synthetic training) |
| `scripts/train_pfc300_surrogate.py` | Reproducible PR0-gated retraining on real PFC300 data → `assets/reports/pfc300_training_2026-11-28.json` |
| `scripts/pfc_calibration/pr0_audit.py` | PR0 audit protocol: data profile, correlations, residual/error distribution, Jacobian+SVD identifiability, EI math check, leakage gates |
| `scripts/pfc_calibration/inverse.py` | LEVEL 2 inversion: analytic gradient, projected multi-start Gauss-Newton/LM, equivalent-solution detection, solution-set identifiability, channel ablation, PR0 consistency |
| `scripts/run_level2_inversion.py` | Pseudo-oracle inversion benchmark on real PFC300 → `assets/reports/level2_inversion.json` |
| `training/PFC300.csv` | 300 real PFC meso→macro records (`REAL_PFC` / `NUMERICAL_PFC_SCAN`); see `training/README.md` |
| `references/specs/` | Nine mandatory specs 00–09 + `CV_BOUNDARIES.md` |
| `assets/reports/` | Machine-readable verification output (not loaded into context) |
| `tests/` | Protocol and regression tests |

Execute scripts with the skill root on `sys.path`; packaging must preserve `SKILL.md` + `scripts/` + `references/` + `assets/` (+ `tests/`).

## Current capability baseline

| 能力 | 状态 | 说明 |
|---|---|---|
| 6 能力模块 + 统一门面 | `TESTED` | 8/8 模块测试 |
| S4 引擎（契约/五层关系/可辨识性/协商/规则/下一步试验/C1–C8） | `TESTED` | 49/49 S4 测试 |
| 代理模型训练/预测/EI（合成数据，第一次训练） | `TESTED_SYNTHETIC` | `surrogate.py` v1.1.0；CV R²≈1.0；**非真实材料证据** |
| 第二次训练（真实 PFC300，300 条） | `TESTED_NOT_REAL_ENV` / `REAL_DATA_TRAINED` | E R²≈0.999；ν≈0.40、强度≈0.58（二次面学不动）；非真实材料标定 |
| PR0 深度审查 + 门控重训（Level 1） | `TESTED` / `REAL_DATA_TRAINED` | `pr0_audit.py`；SVD 揭示 core5 有 2 个近零奇异方向、full10 有 8 个；官方划分存在跨 split 近重复组；EI 闭式与蒙特卡洛一致；**仍非参数反演/标定** |
| Level 2 参数反演（伪 oracle） | `TESTED` / `REAL_DATA_TRAINED` | `inverse.py` + `run_level2_inversion.py`；12/12 目标可复现响应、12/12 存在等效解、5/5 参数非 STABLE、自由度 2、PR0 一致率 0.133；**反演机制可用，但参数不可唯一识别，非标定** |
| CV 6.0 规范契约层（证据标签/状态/保真/分组拆分） | `TESTED` | `spec_contracts.py`；协议层，不等于真实标定 |
| 真实 PFC 多轮标定 + 独立工况验证 | `NOT_VERIFIED` | 无真实 E2E；代理预测不得替代真实 PFC |
| 非线性代理 / 贝叶斯优化 / 主动学习 / 多保真 / Pareto | `NOT_IMPLEMENTED` / PLANNED | CV-06/CV-09 目标约束 |
| 跨会话 S4 持久化 | `NOT_IMPLEMENTED` | 需要时由大脑层/账本层承接 |
| 原 RE 科研模块 | `NOT_APPLICABLE` | 归恢复后的 `pfc-research-evidence`；本 Skill 只生产 CalibrationRecord 内容 |

设计层测试通过不等于材料参数定量标定成功；合成数据 R²=1.0 只证明训练管线正确。

## Status vocabulary

Software capability: `IMPLEMENTED` / `TESTED` / `REAL_ENV_VERIFIED` / `NOT_VERIFIED` / `NOT_IMPLEMENTED` / `NOT_APPLICABLE` / `DEPRECATED`. `TESTED` never implies `REAL_ENV_VERIFIED`.

Evidence/data-source labels: `TESTED` / `TESTED_SYNTHETIC` / `TESTED_NOT_REAL_ENV` / `REAL_DATA_TRAINED` / `REAL_PFC_EXECUTED` / `NOT_VERIFIED` — never interchangeable.

Calibration/validation status: `CALIBRATED` / `INDEPENDENTLY_VALIDATED` / `PARTIALLY_VALIDATED` / `VALIDATION_FAILED` / `OUT_OF_DOMAIN` — never interchangeable.

Verification result: `PASS` / `FAIL` / `WARNING` / `NOT_RUN` / `NOT_APPLICABLE` / `UNKNOWN`. Only explicit evidence and criteria permit `PASS`.

## Non-negotiable truth rules

- `CALIBRATED` is not `INDEPENDENTLY_VALIDATED`; neither is `frozen`. Optimization convergence cannot jump to `frozen`.
- 提交 ≠ 确认 ≠ 授权；批准参数方案 ≠ 批准正式运行。
- 拟合良好 ≠ 标定完成；宏观拟合良好 ≠ 破坏机制正确；标定工况拟合 ≠ 独立验证通过。
- 敏感 ≠ 可辨识；不可辨识时必须提出新增观测，不得扩大盲目搜索。
- 反演命中目标 ≠ 找到唯一真参数：反演输出永远是候选集合，必须同时报告等效解与可辨识性；`n参数 > m观测` 时解集至少 `n−m` 维，不得据 E 或单一宏观拟合冻结整套参数。
- 代理预测永远是 `predicted` / `NOT_RUN`，不得标记为已标定或独立验证；超域预测不得决定真实 PFC 运行。
- 合成数据 R²=1.0、单元测试通过、随机拆分高准确率，都不构成真实标定或泛化证据。
- 参数冻结由用户科研判断决定：CV 建议、RE 登记、IT 组织确认；自动算法不得自行冻结。
- 不得把 `NOT_RUN` / `UNKNOWN` / `WARNING` / `NOT_APPLICABLE` 转换为 `PASS`；不确定状态原样入账。
- 不得用细观参数补偿错误的结构、边界或模型设置；不得跨材料/接触模型/2D-3D 无条件迁移经验。

## Known limitations

- 6 模块与 S4 引擎为设计层/协议层闭环；真实 PFC 多轮标定 + 独立工况验证 `NOT_VERIFIED`；
- 上游 Headless Manifest 缺 model-version ID、参数快照、seed、环境与文件哈希，相关声明标 `UNKNOWN` / `NOT_VERIFIED`；
- 上游 Visualization 输出缺稳定 Analysis ID、dataset refs 与算法版本，消费前须补 provenance；
- 公开数据不存在「真实岩样细观参数 ↔ 实测宏观响应」配对真值；真实标定仍需用户提供配对数据；
- Level 2 反演为伪 oracle（数值 PFC 扫描）：12/12 目标存在等效解、5/5 参数非 STABLE；"参数可唯一识别"未通过；PR0 局部 SVD 与 Level 2 解集散布一致率仅 0.133；
- 代理不确定性为有限线性回归假设（残差 σ × 杠杆因子 + 数值下限），非贝叶斯后验。
