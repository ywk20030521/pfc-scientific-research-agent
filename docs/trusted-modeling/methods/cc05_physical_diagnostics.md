# CC05 物理异常诊断方法说明（离线合成对照）

- 模块：`skills/pfc-scientific-visualization/scripts/analysis/physical_diagnostics.py`（`DIAGNOSTIC_VERSION = cc05-1.3`，CC05-R3 定向边界修订单）
- 测试：`tests/test_trusted_physics.py`（CC05-R3 后共 32 项：CC04 10 + CC05 8 + CC04-R1 6 + CC05-R1 3 + CC05-R2 3 + CC05-R3 2）；CC05-R3 输出：`output/claude-code/CC05-R3/<timestamp>/`
- 输出：`output/claude-code/CC05/20261222-223643/`（19 个合成输入、逐例表、诊断输出、可回放输入）
- 性质：**离线诊断建议**；不自动调参、不改变运行许可或证据状态、不平滑/删除原始记录。合成对照只证明相应逻辑，**不能推断真实异常检出率**；T4b 真实对照复测为 `NOT_RUN`。

## 1. 五类诊断与判据

| 类 | 输入/通道 | 判据与来源 | 判定输出 | 受影响指标（示例） |
|---|---|---|---|---|
| `unit_conflict` | `channels`：列名单位/元数据单位/量；`comparisons`：同量两侧值与单位 | 显式单位必须可逆（`analysis.units.conversion_factor`，相对 1e-9）；列名与元数据单位须一致；未知单位报 `UNIT_UNKNOWN`；**显式可逆换算不算异常** | `DATA_ISSUE_SUSPECTED`（`UNIT_SCALE_MISMATCH`/`UNIT_METADATA_CONTRADICTION`/`UNIT_DIMENSION_CONFLICT`/`UNIT_MISSING`/`UNIT_UNKNOWN`）或 `NO_ANOMALY_DETECTED` | 力：`peak_load`、`peak_nominal_stress`、`modulus`；长度：`peak_nominal_stress`、`modulus`；位移：`peak_strain`、`modulus` |
| `reaction_mismatch` | 上/下压板反力、帧/时间戳、采样间隔、方向/符号、声明容差 | **先核单位→帧号与时间戳→采样间隔→方向/符号→逐路符号一致性→容差有限性与来源→幅值**；显式单位必填（缺失 `UNIT_MISSING`），帧或时间戳错开 `TIMESTAMP_MISALIGNED`，非有限/非正采样间隔 `INVALID_SAMPLING_INTERVAL`，两路符号与声明约定冲突 `SIGN_OR_DIRECTION_CONFLICT`，任一通道非有限/None `NON_FINITE_FORCE_VALUES`，无有效配对不得判正常；容差/来源缺失或非有限/负值 → `INSUFFICIENT_CRITERION (NO_DECLARED_TOLERANCE / INVALID_DECLARED_TOLERANCE)`，均 `physical_attribution_allowed=false`；对齐且证据完整后 `max |F_top−F_bottom|/max` 超声明容差 → `PHYSICAL_ANOMALY_SUSPECTED (REACTION_MISMATCH)` | 同 `unit_conflict` 力项；另把测量/标定解释列为竞争 |
| `pre_peak_inertia` | 观测（帧、指标、值、单位）、`peak_frame`、声明阈值与来源 | 核对指标单位/量纲（如无量纲 `kinetic_energy_fraction` 标为 `MPa` → `DATA_ISSUE_SUSPECTED (INERTIA_METRIC_UNIT_CONFLICT)`，缺/未知单位亦为数据问题）；仅 `frame < peak_frame` 纳入；峰后观测单列不归因惯性；缺观测 → `INSUFFICIENT_EVIDENCE (MISSING_OBSERVATION_CHANNEL)`；缺阈值/来源或阈值非有限/负 → `INSUFFICIENT_CRITERION (NO_DECLARED_THRESHOLD / INVALID_DECLARED_THRESHOLD)`；**上述缺证/数据问题均 `physical_attribution_allowed=false`**；证据完整且峰前观测 > 声明阈值 → `PHYSICAL_ANOMALY_SUSPECTED (PRE_PEAK_INERTIAL_SUSPECTED)` | 建议：**同初态降速对照**（仅改加载速率，需新 Run 与单独 `OPERATION_PERMIT`）；预期惯性指标下降而刚度趋势保持；竞争解释含非均质/局部接触 |
| `post_peak_fracture` | 帧、轴向力+单位、峰后相对跌落阈值+来源、裂纹事件是否可得 | 峰后最大相对跌落 `(P_peak−min_after)/P_peak`；缺阈值 → `INSUFFICIENT_CRITERION`；≥声明阈值 → `PHYSICAL_ANOMALY_SUSPECTED (POST_PEAK_SUDDEN_FAILURE_OBSERVED)`，与峰前惯性分开；缺事件 → `location_interpretation_limited=true`，`initiation_location` 仅列受限不列受影响 | 建议：开启带位置与模式的键破坏/裂纹事件采集后再谈位置 |
| `missing_crack_events` | 事件通道可用性/事件、加载端局部观测、接触/几何/事件位置 | 事件通道缺失或为空 → `INSUFFICIENT_EVIDENCE (CRACK_EVENTS_NOT_CAPTURED)`、`data_issue_first=true`、`initiation_location_interpretation="LIMITED"`（空通道≠零破坏）；加载端局部异常仅在**事件位置确实对应加载端（事件自身位置与上下文位置均含加载端标记，如 `top_loading_end`；仅 `mid_height` 不算）+接触+几何**全部支持时升为 `PHYSICAL_ANOMALY_SUSPECTED (LOADING_END_LOCAL_ANOMALY_SUPPORTED)`，否则 `INSUFFICIENT_EVIDENCE (LOADING_END_ANOMALY_UNSUPPORTED)` | `initiation_location`/`crack_event_count` 受限；其余指标不受影响 |

## 2. 统一诊断输出字段

每条诊断包含：`class`、`status`、`code`、`associated_frames`、`channels`、`observed`（channel/value/unit/frame）、`criterion`（rule/threshold/source）、`supporting_evidence`、`opposing_evidence`、`competing_explanations`、`suggested_action`（operation/single_change/expected_change/requires_new_run/requires_separate_operation_permit/auto_tuning=false）、`does_not_change_permit_or_evidence_status=true`、`raw_records_preserved=true`。

顶层 `run_diagnostics(case)` 输出：`primary_status`、`data_issue_first`、`physical_attribution_allowed`、`diagnoses`、`affected_indicators` / `limited_indicators` / `unaffected_indicators`（互斥）、`synthetic_flag`。`physical_attribution_allowed` 仅在全部子诊断为 `NO_ANOMALY_DETECTED` 或 `PHYSICAL_ANOMALY_SUSPECTED` 且无数据问题/缺证/缺判据时为 `true`；`INSUFFICIENT_EVIDENCE`、`INSUFFICIENT_CRITERION`、`DATA_ISSUE_SUSPECTED` 一律为 `false`（同步写入各条诊断）。混合异常（`diagnostic_class="compound"`）：任一子诊断为数据问题时 `primary_status="DATA_ISSUE_FIRST"`、`physical_attribution_allowed=false`，物理发现保留在 `diagnoses` 中但不据此归因（先修数据）。

## 3. 合成对照表（19 个输入；逐例结果见 `per_case_table.csv`）

- 五类各含对照（`NO_ANOMALY_DETECTED`）与异常：unit 5（含缺单位）、reaction 4（幅值/时间戳/缺通道）、inertia 5（异常/缺阈值/缺观测/峰后排除）、post-peak 2、cracks 4（缺失/正常/加载端支持/不支持）+ compound 1。
- 结果：19/19 匹配预期，误报 0、漏报 0；`unknown_cause` 4（缺阈值 2、缺观测通道 1、加载端证据不足 1 等按规则标记）。
- 缺阈值（`inertia_missing_threshold_01`、后峰阈值缺失）：`INSUFFICIENT_CRITERION / NO_DECLARED_THRESHOLD`，模块不自选阈值。
- 缺通道：`reaction_missing_channel_01`（`MISSING_CHANNEL`）、`inertia_missing_channel_01`（`MISSING_OBSERVATION_CHANNEL`）、`cracks_missing_01`（`CRACK_EVENTS_NOT_CAPTURED`）。
- 复合异常（`compound_data_first_01`：单位元数据矛盾 + 峰前惯性超阈值）：`DATA_ISSUE_FIRST`，`physical_attribution_allowed=false`。

## 3A. CC05-R1 边界修订与旧批次对照

- 反例修复：单位缺失不再默认 `N`；帧号相同但时间戳错开仍报 `TIMESTAMP_MISALIGNED`；采样间隔非有限/非正被拒绝；两路符号冲突不再用 `abs()` 抹去；全部为 `None`/非有限值不再判 `REACTION_CONSISTENT`；容差 NaN/负/缺来源不报物理失配；轴向/方向缺失不报物理失配；`kinetic_energy_fraction` 标 `MPa` 报量纲冲突；缺阈值/缺观测顶层 `physical_attribution_allowed=false`；仅 `mid_height` 事件不能支持加载端异常。
- 原 CC05 批次 `output/claude-code/CC05/20261222-223643/` 原样保留。逐例重跑原 19 例：`primary_status`、`data_issue_first`、诊断代码、受影响/受限/不受影响指标全部与原批一致；仅 3 个缺证/证据不足样例（`inertia_missing_threshold_01`、`inertia_missing_channel_01`、`loading_end_unsupported_01`）的 `physical_attribution_allowed` 由 `true` 改为 `false`，这是新版预期修正（缺证不得开放物理归因）。
- 新增反例（11 项 Codex 对照与回归）均落入 `DATA_ISSUE_SUSPECTED` / `INSUFFICIENT_EVIDENCE` / `INSUFFICIENT_CRITERION` 且 `physical_attribution_allowed=false`；正向对照（可逆 kN/N 换算、合法负压约定、有效 `1` 单位动能占比异常、加载端事件支持）仍正常判定，不是全部拒绝。

## 3B. CC05-R2 定向边界修订

- **反应配对全序列**：`frames_*` 与 `timestamps_*` 全序列逐项校验有限数值、严格递增、等间隔采样；NaN/Inf/空键/类型错误分别报 `INVALID_FRAME_SEQUENCE`、`INVALID_TIMESTAMP_SEQUENCE`、`FRAME_ORDER_INVALID`、`TIMESTAMP_ORDER_INVALID`、`IRREGULAR_SAMPLING_INTERVAL`，均保持数据问题且关闭物理归因；仅有效帧号的正例仍可正常判定。轴向与符号声明去空白后必须非空且一致；`_finite` 拒绝布尔值与 NaN/Inf。
- **惯性指标与帧**：缺判据指标、未知/缺失观测指标不再跳过量纲校验；按每条观测自身指标校验单位/量纲（已知指标单位不符仍报 `INERTIA_METRIC_UNIT_CONFLICT`），未知指标报 `DATA_ISSUE_SUSPECTED (INERTIA_METRIC_UNKNOWN)`，缺判据指标且有合法观测时保持 `INSUFFICIENT_CRITERION (NO_DECLARED_METRIC)`；观测帧非有限/不可转换报 `INVALID_OBSERVATION_FRAME`，峰帧非有限报 `INSUFFICIENT_EVIDENCE (INVALID_PEAK_FRAME)`，均不抛未解释异常、不开放物理归因。
- **峰后阈值与加载端证据**：`drop_criterion.fraction` 必须有限且落在 `(0, 1]` 并有非空白来源；NaN/Inf/布尔/负值/越界报 `INVALID_DECLARED_THRESHOLD`，缺失来源报 `NO_DECLARED_THRESHOLD`。加载端位置只接受明确标签（`top_loading_end`、`bottom_loading_end`、`upper/lower_*`、`top/bottom_platen`、`loading_end` 等），取消子串匹配，`not_loading_end` 不被认可；事件位置与上下文位置必须映射到同一端（top/bottom 不一致不支持）；`local_deformation_observed`、`contact_force_concentration`、`geometry_support`、`crack_event_channel_available` 须为严格布尔 `True`，字符串 `"false"` 不算肯定证据；任何数据问题或缺证时逐条与顶层 `physical_attribution_allowed=false`。
- 原 CC05 19 例与 CC05-R1 15 例在新目录重跑；原批次及 R1 交付原样保留，状态/代码保持预期，仅缺证物理归因按 R1 规则继续为 `false`。

## 3C. CC05-R3 定向边界修订

- **局部变形观测严格三态**：`local_deformation_observed` 区分严格 `True`、严格 `False`、缺证或类型错误。缺失/`None` 报 `INSUFFICIENT_EVIDENCE (MISSING_LOCAL_DEFORMATION_OBSERVATION)`，字符串 `"true"`/`"false"` 及其他非布尔值报 `DATA_ISSUE_SUSPECTED (INVALID_LOCAL_DEFORMATION_OBSERVATION)`；逐条与顶层 `physical_attribution_allowed=false`，`initiation_location` 列为受限，不再判正常。严格布尔 `False` 的 `cracks_control_01` 仍为 `NO_ANOMALY_DETECTED`，同端肯定与异端拒绝行为保持不变。
- **峰后事件标志严格化**：`post_peak_fracture` 仅当 `crack_events_available is True` 且 `crack_events` 为非空映射列表时才解除位置解释限制；字符串 `"false"`/`"true"`、数字、`None`、空列表或无效事件均保持 `location_interpretation_limited=true`，`limited_indicators` 含 `initiation_location`。峰后跌落判定仍独立由有效载荷计算，结果代码保留。
- 版本：`DIAGNOSTIC_VERSION="cc05-1.3"`。

## 4. 交 Codex 的一例数据缺口与一例物理异常

见 `codex_examples.md`：
1. 数据缺口：`cracks_missing_01` —— 事件通道未采集/为空，限制起裂位置解释；建议变更：采集配置启用带位置与模式的 `bond.break_event`/`fracture.event`（采集配置变更交 Codex，不自行改网关/采集器）。
2. 物理异常：`inertia_anomaly_01` —— 峰前惯性指标 0.12 超声明阈值 0.05；建议单因素变更：同初态仅降低加载速率做一次对照（需单独许可）。

## 5. 边界与未执行项

- 真实 Run 选择与 T4b 修订复测：**NOT_RUN**（WorkBuddy 暂停、无许可）；未读取真实实测目录，未启动 PFC/Console/新 Run。
- 合成对照只证明逻辑；不得据此宣称真实异常检出率或改变许可/证据状态。
- 诊断引用可供 Codex 串接；不修改工作流指针、项目绑定、决策账本或 WorkBuddy 配置。
- C0 公共契约缺口保留：`docs/trusted-modeling/contracts/` 不存在，未自拟公共契约。
