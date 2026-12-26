# CC03 离线选点评测协议：预算、首次达标停止与候选覆盖

- 适用模块：`skills/pfc-calibration-validation/scripts/run_bo_benchmark.py`（`benchmark_protocol_version = cc03-r1-1.0`，CC03-R1 起）
- 性质：**离线 OFFLINE_PSEUDO_ORACLE 协议说明**；真实 PFC 调用效率仍为 NOT_RUN，离线调用数不得换算为真实求解节时。
- 上游基线：CC02 训练集内 group-aware 五折 OOF 通道尺度（`scale_protocol`，本协议原样沿用，未改动尺度定义）。

## 1. 目标、预算与计分

- 每种子目标数由运行时 `--max-targets`（`max_targets`）限制，`_target_list(test, limit)` 将其传入 `benchmark_targets`；默认 24 例（3 种子 × 8 目标）；`--budget 3 --max-targets 2` 为 6 例。
- 每例每方法实际调用数 ≤ 运行时 `--budget`；`BUDGET` 模块常量只作为默认值，不再进入计分。
- 未命中截断分值 = 运行时 `budget + 1`（`censored_miss_score`），默认协议为 11，`--budget 3` 为 4。
- 实际调用数（`mean_calls_used`、`per_case_calls_used`）与计分口径（`mean_calls_to_reach_tolerance_censored`、`per_case_calls_to_reach`）分列；`eta`/`speedup` 全部由同一 `budget + 1` 派生。
- 两种比值统计量分列，不可混用：
  - `eta_vs_random` / `speedup_vs_random`：逐例比值 `calls_i(method) / calls_i(random)` 的均值及 90% bootstrap 区间（`n_cases` 为有效例数）；
  - `eta_ratio_of_means` / `speedup_ratio_of_means`：截断计分总和之比 `sum(calls_i(method)) / sum(calls_i(random))`（反向亦然），由逐例**原始整数**截断计分求和后相除，仅在最终输出保留六位小数；不得先用四位小数的显示均值相除（CC03-R1 修正）。
- 命中数（`hits`）、命中率（`hit_rate`，兼容保留 `reach_rate` 同值）逐方法列出；`stop_reason_counts` 汇总停止原因。

## 2. 统一停止规则

四法（`random`、`lhs`、`interval_conservative`、`interval_optimistic`）统一在**首次**出现加权目标误差 ≤ `TOLERANCE` 的候选时立即停止：

- `target_reached`：首次达标，`calls_to_reach_tolerance == calls_used`；
- `budget_exhausted`：用完运行时预算仍未达标；
- `no_candidates`：候选池先于预算耗尽仍未达标；
- `no_in_domain_candidates`：BO 可选域内候选耗尽。

每例每法记录：`first_selection`（首个候选样本号与特征）、`selected_sample_ids`、`steps`（逐步候选、误差、是否达标）、`calls_to_reach_tolerance`、`calls_used`、`stop_reason`；BO 方法另保留完整 `trials`。

**达标判定使用未舍入误差（CC03-R1）**：最优比较（`<`）、首次命中、停止原因、`target_reached`、`calls_to_reach_tolerance` 与逐步骤 `reached_tolerance` 均以未舍入的加权目标误差 `<= TOLERANCE` 判定；8 位小数（BO trial/steps 的 `true_error`、`error`）仅用于展示，不参与判定。`bo.run_bo` 在 `history[*]`、`best` 中同时保留 `true_error_raw`（未舍入）供审计，`best_error` 为未舍入最优值的 8 位展示舍入。`_exhaustive_pool_audit` 的 `reachable`/`within_tolerance_sample_ids` 一直使用未舍入误差，不受展示舍入影响。

## 3. 候选池、适用域过滤与共同可比池

- 主视图（`results.cases[*].methods`）：四法使用同一去重候选池（按特征键去重）、同一目标、预算、容差与种子。`interval_*` 的采集评分把 `HIGH_EXTRAPOLATION` 标为 `ranking_allowed=false`，`acq.batch_select` 不选择这些候选；`random`/`lhs` 不做域过滤。逐例 `domain_audit` 披露：
  - `domain_status_counts`（`IN_DOMAIN` / `NEAR_BOUNDARY` / `HIGH_EXTRAPOLATION`）；
  - `method_pool_filters`：BO 的 `excluded_count` 与 `excluded_sample_ids`；random/lhs 无过滤（排除 0）；
  - `common_comparable_pool`：排除 `HIGH_EXTRAPOLATION` 后的池大小与排除样本号。
- 共同可比池视图（`results.cases[*].common_pool`、`results.common_pool`）：四法在**完全相同**的 domain-eligible 去重池上按相同规则重跑（同预算/容差/种子公式），用于去除方法特有适用域过滤后的可比汇总（`per_method`、`reachability_summary`）。
- `fair_protocol.same_pool_primary_view=false`、`same_pool_common_view=true`，如实反映两视图差异。

## 4. 可达性事后审计（冻结后穷举）

- 先完成全部方法的选点历史（主视图与共同可比池视图），随后才用**同一去重池**与 CC02 固定尺度对每个候选穷举计算加权目标误差（`_exhaustive_pool_audit`）。审计结果附 `post_hoc_audit_only=true`、`used_for_selection=false`，**不作为选点输入**。
- 逐例记录：`n_candidates`、`min_error`、`n_within_tolerance`、`reachable`、`within_tolerance_sample_ids`（主池），共同可比池同结构记录于 `common_pool.reachability`。
- 汇总 `results.reachability_summary`（以及 `results.common_pool.reachability_summary`）：
  - `reach_rate = reachable_targets / evaluated_targets`；
  - `reachable_target_hit_rate = hits_on_reachable_targets / reachable_targets`；
  - 分母为零时值为 `null`：`evaluated_targets=0` → `reach_rate_denominator_zero_reason="no_evaluated_targets"`；`reachable_targets=0` → `reachable_target_hit_rate_denominator_zero_reason="no_reachable_targets"`；
  - 另列 `hits_on_unreachable_targets`（应为 0）用于一致性检查。

## 5. 版本标识与复跑保护

- 报告区分 `benchmark_protocol_version`（CC03 为 `cc03-1.0`，CC03-R1 起为 `cc03-r1-1.0`）、`benchmark_script_sha256` 与 `method_version`（CC03 为 `bo-2.0.0`，CC03-R1 为 `bo-2.0.1`，`bo.py` 仅修正舍入判定）；CC02、CC03 与 CC03-R1 不再共用同一协议标识。
- `protocol` 记录实际生效的 `budget`、`max_targets_per_seed`、`targets_per_seed`、`max_calls_per_case_observed`、`censored_miss_score`、`tolerance_judgement`（未舍入判定说明），由验收字段校验与逐例数据一致。
- 参数校验：`max_targets < 1`（如 `--max-targets 0`）在进入目标选择前抛出 `ParameterError`，CLI 打印 `PARAMETER_ERROR` 并返回 2，输出文件不创建；正整数参数行为不变。
- 输出表 `per_case_scores.csv` 的步数列为 `n_steps`（等于 `calls_used` 与 `len(steps)`），不再使用语义错误的 `n_first_step_candidates`。
- `run()` 在未显式提供 `out_path` 且默认历史报告已存在时抛出 `FileExistsError`；CLI 输出 `OUTPUT_EXISTS_ERROR` 并返回 2。所有复跑必须显式给定新 `--out`。

## 6. C0 公共契约缺口

任务卡要求在 C0 `normal` / `missing` / `failed` 三份示例可用时同步交付 B 侧三类模拟输出。本机仓库中 C0 公共契约目录 `docs/trusted-modeling/contracts/` 不存在（见 CC03 输出目录 `c0_gap.md`），故本轮**未生成**三类模拟输出，也未自拟公共接口；待 Codex 交付 C0 契约与示例后补齐。
