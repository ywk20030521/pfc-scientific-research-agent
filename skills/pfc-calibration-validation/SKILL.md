---
name: pfc-calibration-validation
description: Identifies, calibrates, and independently validates PFC2D/PFC3D meso-parameters using physical mapping, sensitivity, identifiability, negotiation, calibration, and validation diagnostics. Use for calibration plans, parameter tradeoffs, surrogate-assisted trials, freeze recommendations, or independent-condition validation. Do not use for unrelated questions outside PFC research.
metadata:
  short-description: Sole meso-parameter identification, calibration and independent-validation engine for PFC research
  agent_created: true
  version: 6.1.0
license: MIT
---

# PFC Calibration & Validation Skill

> **版本 6.1.0（版本锁定已于 2026-12-17 解除）。** 6.0.0 为已发布基线；当前版本 6.1.0 覆盖 CV 算法升级四阶段（PR1–PR2 / PR3–PR4 / PR5+PR6 离线 / 复核与就绪门禁），此后按 semver 递增，变更记入 `CHANGELOG.md` 对应条目。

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

When this Skill truly needs structured user input, use the shared `ask_user`
tool. It uses the host's native MCP elicitation panel when supported, otherwise
it returns a structured host-Agent handoff for the host's own question UI. Do
not create a separate web panel or infer an answer from a handoff; IT records
decisions and execution permits.

## Load the authoritative rules before acting

The nine mandatory specs in `references/specs/` are binding. Read the one
specialist reference needed for the current task. Read the `00` index first only
when changing architecture or resolving a conflict.

| Current task | Read |
|---|---|
| Lifecycle, C1–C8 or module boundaries | [01_CV-architecture-calibration-workflow.md](references/specs/01_CV-architecture-calibration-workflow.md) |
| Data classes, parameter classes or condition fingerprints | [02_CV-data-model-condition-contract.md](references/specs/02_CV-data-model-condition-contract.md) |
| Macro–micro relations or contact-model knowledge | [03_CV-macro-micro-knowledge.md](references/specs/03_CV-macro-micro-knowledge.md) |
| Sensitivity, coupling or identifiability | [04_CV-sensitivity-identifiability-coupling.md](references/specs/04_CV-sensitivity-identifiability-coupling.md) |
| Parameter negotiation or next-best experiment | [05_CV-parameter-negotiation-trial.md](references/specs/05_CV-parameter-negotiation-trial.md) |
| Calibration search or surrogate-model use | [06_CV-numerical-calibration-surrogate.md](references/specs/06_CV-numerical-calibration-surrogate.md) |
| Independent validation or freeze recommendation | [07_CV-independent-validation-freeze.md](references/specs/07_CV-independent-validation-freeze.md) |
| Traceability, failed trials or acceptance | [08_CV-knowledge-acceptance.md](references/specs/08_CV-knowledge-acceptance.md) |
| Training data, grouped splits or model lifecycle | [09_CV-training-data-model-lifecycle.md](references/specs/09_CV-training-data-model-lifecycle.md) |
| Responsibility boundary or full hierarchy | [CV_BOUNDARIES.md](references/specs/CV_BOUNDARIES.md) or [00_PFC-CV-spec-index.md](references/specs/00_PFC-CV-spec-index.md) |

For a large spec, grep for the relevant section instead of loading it whole. `references/s4_calibration_spec.md` (S4 V2.0) and `references/skill_boundaries.md` are **historical baselines** — their content migrated into the 6.0 spec system; if they conflict, the 6.0 specs win. Never claim a designed capability is implemented without evidence (see status table below).

## Working procedure

1. Read the direct specialist route for the current task; use
   `references/specs/00_PFC-CV-spec-index.md` only for architecture
   changes or conflict resolution. Obey the seven最高原则: 科学关系先于调参；每参数独立论证但不孤立确定（B 方案）；真实 PFC 结果为计算依据；独立验证为标定成功必要条件；参数冻结由科研判断决定；训练-物理-试算-验证闭环；模型输出带可信边界。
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
| `scripts/pfc_calibration/sensitivity.py` | PR1 sensitivity by analysis space: independent-input Morris + Saltelli/Jansen Sobol (first/total/true second-order, raw + CI + convergence); correlated-input conditional sensitivity + Shapley effects; collinearity diagnostics; PR0 SVD cross-check (Shapley uses optional numpy) |
| `scripts/pfc_calibration/model_registry.py` | PR2 model lifecycle: `ModelCard`, JSON `ModelRegistry` (register/list/load/invalidate), unified prediction adapter; optional numpy families (quadratic ridge / RBF kernel ridge / Gaussian-process mean) |
| `scripts/cv_sensitivity_report.py` | PR1 executable acceptance on PFC300 (independent space: Morris/Sobol; correlated space: conditional + Shapley; inverse space: SVD cross-check) → `assets/reports/sensitivity_2026-12-16.json` |
| `scripts/train_surrogate_benchmark.py` | PR2 nested grouped 5-seed benchmark (dev selection / independent calibration / outer test) + ModelCard registration → `assets/reports/surrogate_benchmark_2026-12-16.json` and `model_registry_2026-12-16.json` |
| `scripts/pfc_calibration/inverse.py` | Model-agnostic inversion (`ForwardModelAdapter`) in normalised parameter coordinates: J1 + J2 uncertainty-aware candidate scoring, local Jacobian effective rank / local dof `n-rank_eff(J)`, equivalent-solution clustering + seed stability, multi-model disagreement, target roles / OUT_OF_DOMAIN guards, PR0-consistent local SVD |
| `scripts/pfc_calibration/acquisition.py` | PR4 acquisition functions with applicability guard: EI/PI/UCB only for probabilistic/validated-ensemble predictions; interval_conservative/interval_optimistic for conformal/interval uncertainty; batch selection with domain exclusion and de-correlation |
| `scripts/pfc_calibration/bo.py` | PR4 budgeted BO loop over injected oracle / trial requests; never starts PFC; offline pseudo-oracle labels |
| `scripts/cv_invert.py` | PR3 CLI target-driven inversion over a registered ModelCard |
| `scripts/run_level2_inversion.py` | Pseudo-oracle inversion benchmark (legacy report preserved) and `--pr3` model-agnostic multi-model benchmark → `assets/reports/pr3_inversion_benchmark_2026-12-16.json` |
| `scripts/run_bo_benchmark.py` | PR4 offline BO benchmark (random/LHS/interval_conservative/interval_optimistic; eta + speedup) → `assets/reports/bo_benchmark_2026-12-16.json`; offline vs real PFC efficiency labels separated |
| `scripts/pfc_calibration/pareto.py` | PR5 multi-objective offline search: hard constraints strictly separated from soft objectives (`INFEASIBLE_HARD_CONSTRAINT`), exact hypervolume (2-D sweep + recursive slicing, no sampling), preregistered fixed reference point + digest, external nondominated archive, NSGA-II-style fronts/crowding, multi-dimensional identifiability components (never a single score) |
| `scripts/pfc_calibration/explain.py` | PR5 model-agnostic explainability: PDP-1D/2D (domain-restricted), permutation importance (seeded, reproducible), leave-one-feature-out local attribution with interaction residual, optional SHAP with explicit `SHAP_UNAVAILABLE` degradation; all outputs carry the non-causal disclaimer |
| `scripts/pfc_calibration/closure.py` | PR6 offline closed-loop contract skeleton: `SURROGATE_PREDICTED → PFC_VERIFIED → SCIENTIFICALLY_VALIDATED` guarded state machine, two-step authorization (params approval ≠ `OPERATION_PERMIT`), run receipts, five-class run-quality classification + backflow policy, preregistered immutable validation protocols (locked hash, no retroactive re-judgement); never starts PFC, never fabricates evidence |
| `scripts/run_pareto_benchmark.py` | PR5 offline Pareto + explainability benchmark on PFC300 (preregistered ref point [1.0,1.0,1.0] + hard E cap 0.5; relative-error normalization) → `assets/reports/pareto_2026-12-17.json` and `explainability_2026-12-17.json`; real PFC status `NOT_RUN` |
| `scripts/run_pr6_readiness.py` | PR6 final-stage readiness gate: inventories data assets, validates OPERATION_PERMIT / locked preregistered-protocol artifacts against `closure` contracts, emits gap report + authorized-session runbook → `assets/reports/pr6_readiness_2026-12-17.json`; gates E1-E4, real E2E `NOT_RUN` until the authorized session |
| `references/CV-PR6-preregistered-validation-protocol-soil-scale.md` | PR6 preregistered independent-validation protocol TEMPLATE (DRAFT, not locked): conditions, channel tolerances, failure-mode criteria, repeatability, applicability scope, lock/registration order |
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
| Level 2 / CV-PR3 模型无关参数反演（伪 oracle） | `TESTED` / `REAL_DATA_TRAINED` | `inverse.py` + `run_level2_inversion.py` + `cv_invert.py`；二次基线与 RBF 核岭均 12/12 响应命中、12/12 存在等效解、平均覆盖 0.850、自由度 2；模型无关适配器/多模型分歧/目标域守卫/等效解聚类已实现；**候选集合，非唯一真参数、非标定** |
| CV-PR4 离线采集函数 / BO 基准 | `TESTED`（`OFFLINE_PSEUDO_ORACLE`） | `acquisition.py` + `bo.py` + `run_bo_benchmark.py`；区间不确定性下禁用 EI/PI/UCB（采纳 `interval_conservative`/`interval_optimistic`），平均目标误差 1.106 优于 random 3.602 / LHS 5.065；离线 η=0.610/0.611 并报告 Speedup（bootstrap 比值 4.45/4.28，均值比 1.70/1.68）；离线/真实效率标签分离，**真实 PFC 调用效率 `NOT_RUN`** |
| CV 6.0 规范契约层（证据标签/状态/保真/分组拆分） | `TESTED` | `spec_contracts.py`；协议层，不等于真实标定 |
| 全局敏感性（独立 Sobol/真实二阶、相关 Shapley/条件敏感性）、共线性诊断、与 PR0 SVD 交叉核验 | `TESTED` / `REAL_DATA_TRAINED`（数值扫描代理） | `sensitivity.py` + `cv_sensitivity_report.py`；PFC300 core5/full10（300 条 / 288 组）；标准 Sobol 仅 `uniform_box`，相关观测使用 Shapley/条件敏感性；raw 估计 + CI + 收敛诊断验收通过；Morris 排序对部分响应不稳定（WARNING）；结果非因果、非可辨识性证明 |
| 分组代理基准与 ModelCard 注册（二次岭/RBF 核岭/GP 均值） | `TESTED` / `REAL_DATA_TRAINED`（数值扫描） | `model_registry.py` + `train_surrogate_benchmark.py`；5-seed 外层分组 70/30 + 外层训练组再分开发集/独立校准集 + 外层测试隔离；6 张 ModelCard；门禁 PASS（E R²=0.9987、ν=0.6550、强度=0.6952，conformal 覆盖率含 CI/宽度/分组覆盖）；泛化状态与复杂度门槛已报告；仍非真实材料标定或独立验证 |
| 真实 PFC 多轮标定 + 独立工况验证 | `NOT_VERIFIED` | 无真实 E2E；代理预测不得替代真实 PFC |
| CV-PR5 离线多目标 Pareto + 可解释性 | `TESTED`（离线代理，非标定） | `pareto.py` + `explain.py` + `run_pareto_benchmark.py`；PFC300 分组 70/30、预注册参考点 [1.0,1.0,1.0]（100% 相对误差）+ 硬约束 E≤0.5，18 cases；硬约束与软目标分离（超差候选标 `INFEASIBLE_HARD_CONSTRAINT` 不进前沿）、精确超体积逐代单调不降、非支配档案保留历史解；可辨识性按 5 分量分别报告（独立工况稳定性 `NOT_RUN`）；PDP 与直接平均一致、置换重要性 seed 可复现、SHAP 显式降级；归因非因果；**真实 PFC 验证 `NOT_RUN`** |
| CV-PR6 真实 PFC 闭环契约/状态机骨架 | `TESTED`（协议骨架，真实 E2E 未执行） | `closure.py`：三级证据状态迁移守卫（无真实回执不得离开 `SURROGATE_PREDICTED`）、两级授权（批准参数≠批准运行）、五类运行质量分类与回流策略（失败/崩溃/配置不一致/指标提取失败不回流；破坏模式异常待人工审核）、预注册独立验证协议（先登记锁定哈希、修订新版本不追溯改判、验证失败如实 `VALIDATION_FAILED` 且禁止重复用验证集调参）；真实 PFC 执行仍需 `OPERATION_PERMIT` 与用户授权，**E2E `NOT_RUN`** |
| CV-PR6 最后阶段：真实闭环就绪门禁 + 预注册协议模板 | `TESTED`（就绪核对层；当前 `NOT_READY`，真实 E2E `NOT_RUN`） | `run_pr6_readiness.py` + 协议模板（草案未锁定）；四项前置门禁 E1 授权许可 / E2 多工况数据 / E3 土尺度 PFC 扫描 / E4 锁定协议当前全部缺失，报告逐项给出缺口与授权会话执行手册；获得条件后按手册执行，门禁翻转也不代表已发生真实运行 |
| 多目标在线 BO/EHVI、XGBoost/MLP 模型、多保真 | `NOT_IMPLEMENTED` / PLANNED | CV-05/CV-06/CV-09 目标约束（在线闭环与扩模型族尚未实现） |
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
