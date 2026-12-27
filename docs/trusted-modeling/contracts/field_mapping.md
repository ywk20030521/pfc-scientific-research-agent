# C0 公共契约 · 字段映射（v0.1 草案）

- 契约 ID：`pfc.trusted-modeling.record`　版本：`0.1.0`（**草案，待三方确认后冻结为 v1.0**）
- 机器可读映射：[field_mapping.json](field_mapping.json)　版本说明：[version.md](version.md)　读取测试：[test_read_contract.py](test_read_contract.py)
- 依据：`output/PFC三方任务书/03_Codex_证据与集成.md`（C0「必需信息」）、`output/可信建模任务_第1-30天逐日计划_20261225.md`（Day 2–5）
- 性质：**Claude 代拟稿**（2026-12-26），不代签；接口冻结（G1）需 A / B / C 三方确认并签发 `interface_freeze_v1.0.md`。

## 1. 原则

1. **只用已有对象引用**：字段映射到现有对象/字段（workflow 状态记录、RE `contracts.py`/`enums.py`、SV `analysis.json`、CC04/CC05 返回结构、ER-01/BH-01/RT-01 模板），不另建正式账本（逐日计划假设 A7）。
2. **运行前允许没有 Run**：`run_and_data_source.run.run_status = NOT_APPLICABLE` 且 `reason` 可读即可；缺失原因必须可读。
3. **三态分离**：缺证据（`NOT_PROVIDED`/`NOT_CAPTURED`/`NOT_VERIFIED`）、未执行（`NOT_RUN`）、明确失败（`verification_status = FAIL` 或 `criterion.verdict = NOT_MET`）分别表达，互不替代。
4. **不得洗白**：缺证/未执行不得升级为 PASS（沿用 RE `spec_contracts.assert_no_pass_laundering`）。
5. **示例一律 `simulated`**：每份示例 `simulated=true`、`evidence_type=SYNTHETIC_DRILL`，不得冒充真实数据。
6. **读取 PASS ≠ 科学验证通过**：`scientific_validation` 恒为 `NOT_VERIFIED`。

## 2. 必需字段（13 项）

| # | 字段 | 含义 | 映射到的既有对象/字段 | 既有枚举 / 备注 |
|---|---|---|---|---|
| 1 | `topic_case` | 课题和案例 | workflow `project_id`/`experiment_id`；SV `analysis.cases[].case_id`；P1 `artifacts/P1/research_question.json` | `project_id`, `experiment_id`, `case_id` 必有 |
| 2 | `data_role` | 数据角色 | ER-01 §4（用途与角色）；BH-01 §1（角色冲突检查）；RT-01 证据类型 | `role` 建议取 RT-01 证据类型（`SYNTHETIC_DRILL`/`REAL_TEST`/`REAL_PFC`/`NOT_APPLICABLE`）；用途布尔：是否标定/调参/选模/代理训练/提前泄露 |
| 3 | `model_version` | 模型版本 | RE `ModelVersion`（`model_script_ref`,`script_hash`,`parameters`,`pfc_version`,`dimension`,`frozen`）；CV `ModelConditionSnapshot`（`pfc_version`,`dimension`,`contact_model`,`particle_generation`,`condition_fingerprint`） | `model_script_ref`, `script_hash`, `pfc_version`, `dimension` 必有 |
| 4 | `parameter_snapshot` | 参数快照 | RE `ModelVersion.parameters` / `Experiment.parameter_snapshot`；CV `RunReceipt.parameter_snapshot` + `parameter_snapshot_hash`；`artifacts/P3/parameter_set.json` | `parameters`, `parameter_snapshot_hash` 必有；hash = canonical JSON（`sort_keys=True, separators=(",",":")`）的 SHA-256 |
| 5 | `condition_fingerprint` | 工况指纹 | CV `ModelConditionSnapshot.condition_fingerprint`；`OperationPermit.condition_fingerprint`；`ModelCard.condition_fingerprint` | `value`（`cf-<12 hex>` 形式，沿用 CV 报告）、`definition` 必有 |
| 6 | `run_and_data_source` | Run 和数据来源 | RE `Run`（`run_id`/`tool_task_id`/`started_at`/`ended_at`/`termination_reason`/`output_files`）、RE `Dataset.file_ref`；HL `deliveries/<run>/metadata.json`、`final_delivery/delivery_manifest.json`；SV `analysis.json data_boundary` | `run`、`data_source` 必有；无 Run 时 `run.run_status = NOT_APPLICABLE` + `reason` |
| 7 | `analysis_version` | 分析版本 | CC04 `rock_mechanics.py METHOD_VERSION`（`cc04-1.1`）；CC05 `physical_diagnostics.py DIAGNOSTIC_VERSION`（`cc05-1.3`）；CC03 `benchmark_protocol_version`（`cc03-r1-1.0`）；SV `analysis.json definitions/requested_metrics` | `method`, `method_version` 必有 |
| 8 | `metrics` | 指标值与单位 | SV `analysis.json requested_metrics.cases[].items[]`（`id`,`status`,`value`,`unit`,`formula`,`inputs`）；CC04 返回结构（`status`,`reasons`,`values`,`records`） | `items` 必有；item `status` ∈ `COMPUTED`/`NOT_COMPUTED`，后者必须带 `reason`（沿用 CC04 原因码，如 `LOAD_UNIT_MISSING`、`MISSING_INITIAL_HEIGHT`） |
| 9 | `criterion` | 判据来源 | RE `Validation`（`criterion`,`method`,`observed`,`result`,`scope`,`limitations`）；RE `Hypothesis.acceptance_criteria`/`falsification_criteria`；RT-01「判据与来源」 | `criterion_id`, `rule`, `verdict` 必有；`verdict` ∈ `MET`/`NOT_MET`/`NOT_EVALUATED`；阈值必须带 `source` |
| 10 | `anomalies` | 异常 | CC05 `run_diagnostics` 输出（`class`,`status`,`code`,`observed`,`criterion`,`supporting_evidence`,`opposing_evidence`,`competing_explanations`,`suggested_action`…）；RE `Finding.counter_evidence`/`limitations` | `items` 必有；未诊断时 `status=NOT_APPLICABLE` + `reason` |
| 11 | `recommendations` | 建议 | CC05 `suggested_action`（`operation`,`single_change`,`expected_change`,`requires_new_run`,`requires_separate_operation_permit`,`auto_tuning`）；RE `Decision`（`action`,`reason`,`required_inputs`,`expected_metrics`,`human_approval_required`） | `items` 必有；建议不得等同许可（`requires_separate_operation_permit` 显式保留） |
| 12 | `parent_version` | 父版本 | RE `BaseObject.version`/`source_refs`；workflow `record_version` 与 `supersedes`；修订历史 | `parent_record_id`, `parent_version` 必有；首版用 `NOT_APPLICABLE` + `reason` |
| 13 | `verification_status` | 验证状态 | RE `VerificationStatus`；RE `Analysis.verification_status`/`Validation.result`；workflow `scientific_status`/`report_scope.scientific_validation` | 取值 ∈ `PASS`/`FAIL`/`WARNING`/`NOT_RUN`/`NOT_APPLICABLE`/`UNKNOWN`；`scientific_validation` 另列，恒 `NOT_VERIFIED` |

## 3. 状态词表（与既有文档对齐）

| 词表 | 取值 | 来源 |
|---|---|---|
| 字段状态 `field.status` | `PROVIDED` / `NOT_PROVIDED` / `NOT_CAPTURED` / `NOT_VERIFIED` / `NOT_APPLICABLE` | ER-01 / BH-01 / RT-01「状态词约定」 |
| 顶层 `verification_status` | `PASS` / `FAIL` / `WARNING` / `NOT_RUN` / `NOT_APPLICABLE` / `UNKNOWN` | RE `VerificationStatus`（`pfc_re/enums.py`） |
| `criterion.verdict` | `MET` / `NOT_MET` / `NOT_EVALUATED` | 本草案（示例判据） |
| 指标 `metrics.items[].status` | `COMPUTED` / `NOT_COMPUTED` | CC04 返回 `status` |
| 证据类型 `evidence_type` | `SYNTHETIC_DRILL` / `REAL_TEST` / `REAL_PFC` / `NOT_APPLICABLE` | RT-01「证据类型标注」 |
| 读取判定 `reading_verdict` | `PASS` / `MISSING_EVIDENCE` / `FAILED` | 本草案（读取测试） |

- `field.status` 为 `NOT_PROVIDED`/`NOT_CAPTURED`/`NOT_VERIFIED`/`NOT_APPLICABLE` 时必须带非空 `reason`（缺失原因必须可读）。
- 字段状态与顶层验证状态是两套词表，不混用；详见 [version.md](version.md) 的歧义项 AMB-01/AMB-02。

## 4. 读取判定规则（`reading_verdict`）

1. **FAILED（失败）**：`verification_status == FAIL` 或 `criterion.verdict == NOT_MET`。明确失败保留原判据，不得改阈值追溯判通过。
2. **MISSING_EVIDENCE（缺证）**：非 FAILED 时，任一必需字段缺失或 `field.status ∈ {NOT_PROVIDED, NOT_CAPTURED, NOT_VERIFIED}`（或 `NOT_APPLICABLE` 缺 `reason`），或 `verification_status ∈ {UNKNOWN, NOT_RUN, WARNING}`。
3. **PASS**：其余情况（所有必需字段 `PROVIDED` 或带 `reason` 的 `NOT_APPLICABLE`，且 `verification_status == PASS`）。

> `reading_verdict` 只是契约读取结论；`scientific_validation` 恒为 `NOT_VERIFIED`，不随读取升级。

## 5. 三份离线示例与预期判定

| 示例 | 文件 | 构造依据 | 预期读取判定 |
|---|---|---|---|
| normal | [examples/normal.simulated.json](examples/normal.simulated.json) | WB03 `ucs_a.csv`（单位齐全）的 CC04 离线结果 | `PASS` |
| missing | [examples/missing.simulated.json](examples/missing.simulated.json) | WB03 `ucs_b.csv`（`axial_load` 缺单位，`LOAD_UNIT_MISSING`） | `MISSING_EVIDENCE`（缺证） |
| failed | [examples/failed.simulated.json](examples/failed.simulated.json) | `ucs_a.csv` 观测值 + 示例上限判据 → `NOT_MET` | `FAILED`（失败） |

预期断言在 [examples/expected_verdicts.json](examples/expected_verdicts.json)；读取测试见 [test_read_contract.py](test_read_contract.py)。

## 6. 未决与依赖

- 本契约只定义**读取字段与判定**，不新增账本、不新增对象 ID 前缀、不改变 RE/SV/workflow 的既有 schema。
- 待 A 确认：12 题评分所需字段是否可观察（逐题清单）。
- 待 B 确认：按本契约回读三份示例并交 B 侧三类模拟输出（缺口见 [../integration/readback_20261226.md](../integration/readback_20261226.md)）。
- 待 C 确认：字段映射与已有对象引用无冲突后，汇总歧义决定并签发 `interface_freeze_v1.0.md`。
