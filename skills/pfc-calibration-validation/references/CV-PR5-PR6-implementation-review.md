# CV PR5–PR6 实现全面复核报告（权限/状态流转/数据/异常/记录）

> 复核日期：2026-12-17。
> 复核依据：`CV-calibration-upgrade-plan-PR1-PR6.md`（R2）§7/§8/§9 门禁、《第二轮修订说明》、CV-06/CV-07/CV-09 状态表。
> 复核范围：第三迭代（`pareto.py`、`explain.py`、`closure.py`、`run_pareto_benchmark.py`）与最后阶段（`run_pr6_readiness.py`、预注册协议模板）的全部阶段实现。
> 复核方法：静态走查（逐条 R2 条款 ↔ 实现映射）+ 动态探针（21 项针对性取证）+ 全量回归测试。
> 结论先行：**发现 3 处守卫缺口（F1/F2a/F2b），当日修复并加入回归测试；其余 5 维度符合既定需求**。真实 PFC E2E 保持 `NOT_RUN`（用户授权已记录，但 E2 多工况数据 / E3 土尺度扫描 / E4 锁定协议仍缺失，离线结果不得替代）。

---

## 1. 五维度符合性矩阵

### 1.1 权限校验

| 复核项 | 要求（R2 §8） | 实现 | 动态取证 |
|---|---|---|---|
| 两级授权 | 批准参数 ≠ 批准运行 | `approve_parameters` 后仍不能 `record_run`；必须单独签发 `OPERATION_PERMIT` | 探针 1.5 OK；单测 `test_record_run_requires_authorization` |
| 许可内容校验 | 快照/条件指纹必须匹配 | `parameter_snapshot_hash` 与 `condition_fingerprint` 不匹配即拒绝 | 探针 1.3/1.4 OK |
| 许可合法性 | decision=APPROVED、scope=REAL_PFC_EXECUTION | `OperationPermit.__post_init__` 强制 | 探针 1.1/1.2 OK；`test_two_step_authorization_and_snapshot_hash_guard` |
| 重复签发 | 不得重复许可 | `issue_operation_permit` 拒绝已有许可 | 既有测试覆盖 |
| 真实证据引用 | 合成/mock 引用不得作为真实证据 | `promote_evidence` 拒绝 synthetic/fake/mock/demo/dryrun 前缀 | `test_promote_requires_real_receipt_and_rejects_mock_refs` |
| 就绪门禁工件 | 许可工件按契约校验 | `run_pr6_readiness._load_permit` 用同一契约构造校验 | `test_invalid_permit_...do_not_pass_gates` |

### 1.2 流程状态流转

| 复核项 | 要求 | 实现 | 取证 |
|---|---|---|---|
| 三级状态不可跨级 | 无真实回执不得离开 `SURROGATE_PREDICTED` | `promote` 前置检查 | 探针 2.1 OK |
| 质量门禁 | 非 NORMAL_CONVERGED 不得 `PFC_VERIFIED` | `_promote_to_pfc_verified` | 五分类测试 |
| 验证失败终局性 | `VALIDATION_FAILED` 禁止重复用验证集调参 | `_promote_to_validated` 阻断重试 | `test_failed_validation_..._blocks_retry` |
| 预注册时序 | 协议登记必须早于运行 | `registered_at > executed_at` → `PREREGISTRATION_VIOLATION` | `test_preregistration_violation_refused` |
| 协议修订 | 新建版本、不追溯改判 | `revise()` 历史对象不可变 | `test_protocol_revision_...` |
| 运行质量五分类 | 正常收敛/指标提取失败/数值崩溃/配置不一致/破坏模式异常 | `classify_run_quality`（配置一致性最先判） | `test_five_class_classification` |
| 回流策略 | 仅审核通过的正常收敛回流；异常待人工审核；不确定默认拒绝 | `BACKFLOW_POLICY` + `backflow_decision` | `test_backflow_policy` |

### 1.3 关键数据处理

| 复核项 | 要求 | 实现 | 取证 |
|---|---|---|---|
| 参数快照完整性 | 运行回执必须与请求快照一致 | canonical JSON SHA-256，键序无关 | 探针 3.3 OK |
| 硬约束分离 | 超差候选不进前沿、不被加权总分掩盖 | `evaluate_feasibility` → `INFEASIBLE_HARD_CONSTRAINT` | 基准 18 cases 全部通过 + 单测 |
| 预注册参考点 | 运行前固定、全代次共用、可复算一致 | `REF_POINT` 常量 + `reference_point_digest`（SHA-256） | 探针 3.2 + `test_fixed_reference_point_reproducible` |
| 精确超体积 | 无采样、逐位可复现 | 2D 扫描 + 递归切片；基准重跑逐字节一致 | `test_2d/3d_exact`、`hypervolume_recomputation_identical` |
| 非支配档案 | 历史非支配解不被无故丢弃 | 仅被显式支配时移除 | 探针 3.1 + `test_archive_keeps_historical_nondominated` |
| 归一化预注册 | 通道归一化先于搜索固定 | `_relative_scales`（s_E=Y*_E、s_ν=0.5、s_σ=Y*_σ） | 报告 preregistration 节 |
| 回流快照保留 | 旧版本数据/模型快照不覆盖 | `request_backflow` 返回 `snapshot_preserved` | 探针 3.4 OK |
| 可辨识性多维 | 5 分量分别报告、单分仅展示 | `identifiability_components` | `test_identifiability_components_not_a_single_score` |

### 1.4 异常处理

| 复核项 | 实现 | 取证 |
|---|---|---|
| 未知请求 | `report`/`promote` 等对未知 id 抛 KeyError | 探针 4.1 OK |
| 非法输入 | 边界为空/参考点维度或正性非法/候选为空 → ValueError | 探针 4.2 OK |
| 非正归一化尺度 | 拒绝并报错，不静默用 1 | 探针 4.3 OK |
| 目标隔离 | 协议创建时标定/验证目标重叠即拒绝 | 探针 4.4 OK |
| 域外候选 | `HIGH_EXTRAPOLATION` 不入前沿（与 PR4 守卫一致）；归因点域外显式 `EXCLUDED_HIGH_EXTRAPOLATION` | `test_out_of_domain_point_excluded` 等 |
| 指标缺失 | 分类 `METRIC_EXTRACTION_FAILED`，不冒充正常 | 五分类测试 |
| SHAP 可选依赖缺失 | 显式 `SHAP_UNAVAILABLE` + 回退清单，不静默替代 | `test_explicit_degradation_when_unavailable` |
| PDP 域外网格 | 显式排除并记录 | `test_pdp_excludes_out_of_domain_grid` |
| 回执字段缺失 | 分类拒绝升级；报告标 UNKNOWN 不补造 | `test_incomplete_provenance_blocks_promotion`（本次修复后） |

### 1.5 结果记录

| 复核项 | 实现 | 取证 |
|---|---|---|
| 台账历史 | 每请求 `history` 事件链 + 全局 `events` | 探针 5.2 OK |
| 缺失项诚实标注 | 无回执/无协议 → `NOT_RUN`/`NOT_REGISTERED`，不补造 | 探针 5.1 OK；`test_report_fields_and_not_run_markers` |
| 预测 vs 真实对比 | 有真实指标才输出，区间覆盖显式标注 | `test_report_after_full_loop` |
| 诚实标签 | 全部候选/报告带 `SURROGATE_PREDICTED`、非标定、非独立验证、归因非因果 | 探针 5.3 OK；基准报告 honesty 节 |
| 回流记录 | 无运行记录默认 `NO_RUN_RECORD` 拒绝 | 探针 5.4 OK |
| 机器可读报告 | `pareto/explainability/pr6_readiness` 三份 JSON，含 acceptance 与预注册摘要 | `assets/reports/`；基准逐字节可复现 |

## 2. 发现与修复（本次复核产出）

| 编号 | 缺口 | 风险 | 修复 | 回归测试 |
|---|---|---|---|---|
| F1 | 回执 `provenance_complete=False` 但其余字段正常时，质量分类为 NORMAL_CONVERGED 且可通过审核升级 | 溯源不完整的"真实运行"冒充完整证据 | `_promote_to_pfc_verified` 新增溯源完整性强制检查 | `test_incomplete_provenance_blocks_promotion` |
| F2a | 协议 `registered_at` 为空时绕过预注册时序证明即可升级 | "看到结果后补协议"无法被拦截 | `_promote_to_validated` 要求 `registered_at` 非空 | `test_protocol_without_registered_at_blocks_promotion` |
| F2b | 协议通道未全部测量（部分覆盖）即可升级 | 部分通过被伪装成全部通过 | 要求实测通道 ⊇ 协议通道；未全测保持 `NOT_VERIFIED`（非 `VALIDATION_FAILED`），超出协议的通道仅作附加诊断 | `test_partial_channel_coverage_keeps_not_verified` |
| F3 | 基准 `infeasible_never_in_front` 检查对域外排除记录（无 violations）会误报 | 守卫断言脆弱 | 仅对带 violations 的记录要求标签，域外排除单独计数 `domain_excluded_records` | 基准重跑 acceptance 全 True |

修复后探针复验：F1/F2a/F2b 全部被正确拒绝（证据见第 3 节）。数值结果无回归（超体积 min=0.2572 / max=0.9464 不变）。

## 3. 动态探针清单（21 项，全部通过）

- 权限校验：1.1 scope / 1.2 decision / 1.3 快照哈希 / 1.4 条件指纹 / 1.5 未授权拒记运行
- 状态流转：2.1 无回执禁跨级 / 2.2 验证失败禁重试 / F1 / F2a / F2b 修复复验
- 数据处理：3.1 档案保留 / 3.2 精确超体积 / 3.3 快照哈希键序无关 / 3.4 回流快照保留
- 异常处理：4.1 未知请求 / 4.2 非法边界 / 4.3 非正尺度 / 4.4 目标隔离
- 结果记录：5.1 缺失项 NOT_RUN / 5.2 台账事件链 / 5.3 诚实标签 / 5.4 无记录回流拒绝

全量回归：**421 → 424 项测试全部通过**（新增 3 项 F1/F2a/F2b 回归测试）。

## 4. 与既定需求的符合性结论

1. **权限校验**：符合。两级授权、许可内容/指纹校验、真实证据引用守卫、工件契约校验全部落地并有测试与探针取证。
2. **流程状态流转**：符合。三级状态迁移守卫、五类质量分类、回流策略、预注册时序、失败终局性均与 R2 §8 一致；F1/F2a/F2b 修复后无已知绕行路径。
3. **关键数据处理**：符合。预注册（参考点/归一化/硬约束/协议哈希）、精确超体积、非支配档案、快照哈希、回流快照保留均满足；PR5 数值结果逐字节可复现。
4. **异常处理**：符合。非法输入显式报错、域外显式排除、可选依赖显式降级、缺失字段显式标注，无静默兜底。
5. **结果记录**：符合。台账/事件链/三份机器可读报告/诚实标签完整；所有缺失证据标 `NOT_RUN`/`NOT_REGISTERED`/`UNKNOWN`，不补造。

## 5. 边界声明（重要）

- 用户授权已于 2026-12-17 记录；**但真实 PFC 闭环仍为 `NOT_RUN`**：E2 多工况独立目标数据、E3 土尺度 PFC 扫描、E4 锁定预注册协议尚未提供（`run_pr6_readiness.py` 四门禁中三项缺失）。任何授权不能替代这三项前置条件。
- 授权不能使离线结果升级：`promote_evidence` 与 `closure` 状态机在无真实回执（tool_task_id + data_ref + 指标哈希 + 完整溯源）时保持 `SURROGATE_PREDICTED`。
- 真实会话执行路径：按 `pr6_readiness_2026-12-17.json` 中 `execution_runbook` 逐条执行；协议按 `CV-PR6-preregistered-validation-protocol-soil-scale.md` 填写并锁定。
