# CC06 方法摘要：独立验证协议复核、UCS 开发 / BTS 留出草案与移交

版本：`cc06-1.3`（CC06-R3 定向边界修订单；离线开发，不替代真实求解或科研验证）
范围：`skills/pfc-calibration-validation/scripts/pfc_calibration/`、`tests/test_calibration_closure.py`、`tests/test_pr6_readiness.py` 与本人此前负责的测试；本轮未启动 PFC、未申请许可、未接触封存答案。

## 1. 现有账本与协议接口盘点

| 组件 | 位置 | 已有保护 | 既有测试 | 本次处理 |
| --- | --- | --- | --- | --- |
| `ValidationProtocol` | `scripts/pfc_calibration/closure.py` | 创建时 `assert_target_isolation` 禁止校准/验证目标交叉；未锁定或未登记协议不得用于提升；`revise()` 新建版本，历史判定不追溯；ALL_CHANNELS 聚合（缺任一通道不得部分通过）；`VALIDATION_FAILED` 后同一请求禁止重试 | `ValidationProtocolTests`（7 项）及其余既有闭包测试（合计 20 项） | 保留既有行为；`register_protocol` 现在允许同一 `protocol_id` 的更高版本注册，旧版本归档到 `protocol_history`，不覆盖旧判定 |
| `ClosureLedger` | `closure.py` | 两段式授权；`RunReceipt` 溯源/质量审核检查；`promote` 严格状态机 `SURROGATE_PREDICTED → PFC_VERIFIED → SCIENTIFICALLY_VALIDATED`；拒绝 mock/synthetic 回执；`report()` 汇总协议版本与缺失项 | `StateMachineTests`（5 项）及审计/质量/报告测试 | 新增 `protocol_history`、`convert_validation_to_development`；事件 `CONVERT_VALIDATION_TO_DEVELOPMENT` |
| `ModelConditionSnapshot` / `RunReceipt` | `closure.py` | 快照哈希守卫；回执必须为真实运行且溯源完整、审核通过 | 同上 | 未改动 |
| `run_pr6_readiness.py` | `scripts/run_pr6_readiness.py` | 土尺度 PR6 就绪门禁（E1–E4 清单核对）；输出 `real_pfc_e2e=NOT_RUN`、`scientifically_validated=NOT_VERIFIED`、`honesty.is_independent_validation=false` | `test_pr6_readiness.py`（5 → 6 项） | 未修改脚本体；新增回归断言：PR6 就绪 ≠ 岩样 UCS/BTS 验收 |

既有保护仍存在的缺口（本轮不新增第二套正式账本，沿用 `ClosureLedger`）：

1. `SampleIdentity` / `IndependenceRegistry` 此前不存在，无法区分同批不同试件与换名复用同一试件/原始数据，也无法标记验证真值提前参与筛选。
2. `register_protocol` 此前拒绝同 `protocol_id` 的任何重复登记，协议修订只能换 id；缺少在保留旧版本与旧判定的前提下登记新版本的账本路径。
3. 缺少“验证目标转开发目标”的受控路径：直接改协议会绕过 `assert_target_isolation` 或丢失旧判定，转开发后没有强制新留出组。
4. 缺少 UCS 开发 / BTS 留出协议草案与“研究者数值未给定必须留空”的结构化检查。
5. 真实 UCS/BTS 实测数据、研究者批准阈值、许可与 WB04-B/WB06 移交均未到位；真实求解仍为 `NOT_RUN`，科研验证仍为 `NOT_VERIFIED`。

复现既有测试（仓库根目录，项目解释器）：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_calibration_closure.py -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_pr6_readiness.py -v
```

## 2. 合成标识与独立性判定

`SampleIdentity` 字段：`sample_id`、`material_batch_id`、`physical_specimen_id`、`test_condition_id`、`raw_source_ref`、`raw_data_sha256`、`data_origin`。

`IndependenceRegistry.check_split(development_ids, validation_ids, selection_input_ids=None)` 逐对比较开发组与验证组样本，冲突优先级：

| 冲突码 | 触发条件 | 结论状态 |
| --- | --- | --- |
| `SPECIMEN_REUSED` | 开发与验证样本 `physical_specimen_id` 相同（即换名复用同一物理试件） | `REUSE_OR_LEAKAGE_DETECTED` |
| `RAW_DATA_REUSED` | `raw_data_sha256` 相同（非空）或 `raw_source_ref` 相同（非空） | `REUSE_OR_LEAKAGE_DETECTED` |
| `VALIDATION_TRUTH_USED_IN_SELECTION` | `selection_input_ids` 中出现任一验证组 `sample_id` | `REUSE_OR_LEAKAGE_DETECTED` |
| （无冲突但缺证） | 样本未登记，或 `material_batch_id` / `physical_specimen_id` / `test_condition_id` 缺失，或 `raw_source_ref` 与 `raw_data_sha256` 都为空 | `INDEPENDENCE_UNPROVEN` |
| （无冲突且证据完整） | 同批不同物理试件、不同原始数据来源 | `INDEPENDENT`（`allowed=true`） |

允许同材料批次的不同试件分别作为开发与验证组；此情况记录在 `same_batch_pairs` 中供审查。任何非 `INDEPENDENT` 结果 `allowed=false`，`assert_split_independence` 抛出 `ValueError`。独立性不明不会被静默当作独立。

## 3. 协议修订与验证转开发

- `ClosureLedger.register_protocol(protocol, request_ids=None)`：同一 `protocol_id` 仅允许登记更高版本，且既有版本必须已锁定；旧版本完整对象归档到 `ledger.protocol_history[protocol_id]`，新版本成为 `ledger.protocols[protocol_id]`。未提供 `request_ids` 时沿用旧版本的请求绑定。旧请求的 `stage`、`validation_status` 与验证记录不追溯、不删除。
- `ValidationProtocol.move_validation_to_development(target_ids, new_validation_target_ids, reason, registered_at="")`：要求原协议已锁定；`target_ids` 必须是当前验证目标子集；必须给出非空的新留出目标；新验证目标与原验证目标、合并后的校准目标之间继续通过 `assert_target_isolation` 检查；被移出的目标不得同时作为新留出目标。返回版本号 +1 的未锁定新协议（原对象哈希与字段不变），修订历史记录 `moved_to_development` 与新留出组。调用方须重新 `lock()` 后经账本登记。
- `ClosureLedger.convert_validation_to_development(...)`：归档旧协议、锁定并登记新版本，追加事件 `CONVERT_VALIDATION_TO_DEVELOPMENT`。旧协议上的旧判定保留。

## 4. UCS 开发 / BTS 留出协议草案

模块：`scripts/pfc_calibration/ucs_bts_protocol.py`（`DRAFT_VERSION="cc06-1.3"`，`DRAFT_ID="DRAFT-UCS-DEV-BTS-HOLDOUT"`）。

- 开发工况：UCS（单轴压缩，圆柱）；留出工况：BTS（巴西圆盘直径线加载）；`calibration_target_ids=["UCS"]`，`validation_target_ids=["BTS"]`。
- 候选族、选择理由、代价、失败位置预测方法、适用范围、破坏模式判据、阈值来源、重复性配置、各通道容差、登记时间：研究者未给定时保持空白（`None` / `[]` / `{}`），不填任何默认数值。
- 预测区间依据：沿用 CC03 `INTERVAL_BOUND`（`interval_conservative` / `interval_optimistic` 确定性残差杠杆区间，不是已标定概率分布；锁定前必须声明确定性点+区间依据）。
- 聚合规则：`ALL_CHANNELS`（与 `ValidationProtocol.acceptance_rule` 默认一致，不允许事后删通道）。
- 通道容差键：`UCS_peak_nominal_stress_MPa`、`UCS_modulus_GPa`、`BTS_nominal_strength_MPa`、`BTS_splitting_strength_MPa`。
- 解封：仅研究者或独立保管人；CC 永不解封盲测答案、不代签科学结论（`sealed_answers_access="FORBIDDEN_FOR_CC"`）。
- 失败处理：记录 `VALIDATION_FAILED`；禁止用验证数据再调参；需重新校准或新请求 + 新协议版本；验证数据转开发后必须新留出组，旧判定保留。
- `draft_readiness(draft)` 列出缺失必填字段；`to_validation_protocol(draft)` 在未就绪时抛 `PROTOCOL_DRAFT_INCOMPLETE`，就绪时仅返回**未锁定**的 `ValidationProtocol`（不自动锁定，不推断任何验证状态）。锁定草案本身不等于验证成功。
- `require_valid_observations(records)`：无有效（通道存在且有限数值）观测时抛 `NO_VALID_OBSERVATION`，禁止虚构预测或真值。
- 本模块不是第二套账本：所有证据阶段与判定仍由 `ClosureLedger` 维护。

## 5. 接口与通道表

| 接口 | 输入 | 输出 / 异常 |
| --- | --- | --- |
| `closure.SampleIdentity(...)` | 样本身份与原始数据来源字段 | 身份记录（可缺字段，供缺证检测） |
| `IndependenceRegistry.register(identity)` | `SampleIdentity` | 登记（同 id 重复登记报错） |
| `IndependenceRegistry.check_split(dev, val, selection_input_ids=None)` | 样本 id 列表、可选取参输入 id | `status`、`allowed`、`conflicts`、`same_batch_pairs`、`evidence_gaps`（开发/留出均须有证据；筛选输入按身份/试件/来源/摘要查换名泄漏） |
| `ClosureLedger.check_protocol_independence(protocol_id, registry, dev=None, val=None, sel=None)` | 已锁定协议 id、登记表；三组始终取锁定快照，任何替换/删减/覆盖均被拒绝 | 记录并返回与协议版本/摘要、锁定开发/留出/筛选三组绑定的核查结果（`INDEPENDENT` 且无冲突记录才可用于 UCS/BTS 协议升级）；内部记录与公开返回值互相独立深拷贝 |
| `closure.assert_split_independence(...)` | 同上 | 通过返回结果；非独立抛 `ValueError` |
| `ValidationProtocol.move_validation_to_development(...)` | 移出目标、新留出目标、原因、登记时间 | 版本+1 未锁定协议；新留出组须真正新增、无重复且不含旧验证成员/校准目标 |
| `ClosureLedger.register_protocol(...)` | 协议、可选请求绑定 | 新版本登记；旧版本归档；非法版本抛 `ValueError` |
| `ClosureLedger.convert_validation_to_development(...)` | 协议 id、移出目标、新留出目标、原因、登记时间 | 锁定登记新版本并记事件 |
| `ucs_bts_protocol.build_draft(inputs=None)` | 研究者已提供字段（可空） | 草案 JSON（含 `readiness`） |
| `ucs_bts_protocol.draft_readiness(draft)` | 草案 | `ready_to_lock`、`missing_required_fields` |
| `ucs_bts_protocol.to_validation_protocol(draft)` | 完整有效草案 | 未锁定 `ValidationProtocol`；缺失报 `PROTOCOL_DRAFT_INCOMPLETE`，非法值报 `PROTOCOL_DRAFT_INVALID` |
| `ucs_bts_protocol.require_valid_observations(records)` | 观测/预测记录序列 | 有效记录列表或 `NO_VALID_OBSERVATION` |

| 协议通道 | 单位 | 用途 | 草案容差状态 |
| --- | --- | --- | --- |
| `UCS_peak_nominal_stress_MPa` | MPa | 开发（UCS）峰值名义应力 | 留空待研究者给定 |
| `UCS_modulus_GPa` | GPa | 开发（UCS）弹性模量 | 留空待研究者给定 |
| `BTS_nominal_strength_MPa` | MPa | 留出（BTS）名义强度 | 留空待研究者给定 |
| `BTS_splitting_strength_MPa` | MPa | 留出（BTS）劈裂强度 | 留空待研究者给定 |

## 5A. CC06-R1 边界修订

- **数值判据**：`_promote_to_validated` 对锁定协议的每个通道逐项核对误差与容差（均须有限、误差非负、容差 > 0），根据数值独立计算 `numeric_met = error <= tolerance`；声明的 `met` 与数值不一致、`met` 非布尔或缺失有效数值时不得通过。仅有实际超差/矛盾/重复性或破坏模式失败记为 `VALIDATION_FAILED`；通道缺测、非有限或无效数值记为缺证并保持 `NOT_VERIFIED`；未运行保留 `real_run: NOT_RUN`。超出锁定协议的额外通道只记录为附加诊断，不改变判定。
- **预注册时间**：登记时间与运行时间按 ISO-8601 解析并统一到 UTC 后严格比较（登记必须早于运行）；缺失、无效或无法比较的时间不得升级。判定时核对绑定快照内容摘要与锁定摘要一致（防锁定后篡改）。
- **历史绑定与快照**：`TrialRequest.validation_protocol_binding` 在请求与已锁定协议首次关联（登记或判定）时保存该协议 ID、版本、摘要与完整内容深拷贝；后续协议修订不会改绑已有请求，`report()` 始终返回绑定版本与摘要。`protocol_history` 归档旧版本的独立深拷贝，修改旧对象不会改写历史；`validation_status` 的 `VALIDATION_FAILED` 长期保留，修订阈值不能追溯翻案。
- **独立性判定**：`check_split` 要求开发组与验证组均非空且有登记证据；筛选输入按登记身份、物理试件、原始来源与数据摘要同验证组比对，换名泄漏记 `VALIDATION_TRUTH_USED_IN_SELECTION`，未登记/信息不足记 `INDEPENDENCE_UNPROVEN`；同批不同试件正例保留。`move_validation_to_development` 的新留出组必须非空、无重复、不得包含任何旧验证成员（含剩余成员）或校准目标。
- **UCS/BTS 正式升级路径**：`to_validation_protocol` 生成 `requires_independence_check=True` 的协议并携带 `development_sample_ids` / `validation_sample_ids` / `selection_input_ids`。该类协议在升级为 `SCIENTIFICALLY_VALIDATED` 前，必须通过 `ClosureLedger.check_protocol_independence(protocol_id, registry, ...)` 登记与当前协议版本/摘要匹配且 `status=="INDEPENDENT"` 的核查记录，否则不得升级（保持 `NOT_VERIFIED`）。通用既有协议不强制该字段，保持历史测试兼容。
- **草案冻结与校验**：`to_validation_protocol` 将候选族、选择理由、候选代价写入锁定 `condition_definition`，候选实质变化会改变协议摘要。`draft_readiness`/`ValidationProtocol.create` 校验：`n_repeats` 为正整数、`allowed_dispersion` 有限且非负、通道容差有限且 > 0、`registered_at` 可解析、仅支持 `ALL_CHANNELS` 聚合规则；非法值以 `PROTOCOL_DRAFT_INVALID` / `ValueError` 阻断锁定，未知研究者字段保持空白且不自动补足。

## 5B. CC06-R2 定向边界修订

- **锁定分组不可替换**：`check_protocol_independence` 仅从已登记锁定快照读取 `development_sample_ids`/`validation_sample_ids`/`selection_input_ids`；若调用者传入的覆盖列表与锁定集合不一致（替换、删减、空列表）抛 `INDEPENDENCE_GROUPS_LOCKED` 且不写入核查记录。升级时核查记录必须与绑定协议的版本、摘要及三组列表完全一致；同一协议版本存在任何非 `INDEPENDENT` 冲突记录时，早期成功记录不得掩盖，保持 `NOT_VERIFIED`。草案 `requires_independence_check` 只能是严格 `True`，`to_validation_protocol` 强制其为 `True`，锁定路径再次校验，不能由草案关闭。
- **登记时间与历史忠实**：`registered_at` 进入 `ValidationProtocol.content()` 与绑定内容摘要，锁定后修改登记时间或其他锁定内容会在登记/判定时被 `LOCKED_PROTOCOL_TAMPERED` 拒绝。账本在首次登记时保存独立协议快照；修订登记归档该快照而不是当时可能已被外部修改的旧对象，外部旧对象在修订前被改动也不会改写历史阈值或登记时间。
- **严格证据与空判据**：锁定协议至少需要一个有限正容差通道；`lock()` 在修订重新锁定时复核验收规则（仅 `ALL_CHANNELS`）、容差、重复性离散度/次数、登记时间及草案强制独立性字段。`_finite_number` 拒绝布尔值（误差、容差、离散度均不接受 `True/False`）；`repeatability_satisfied` 与 `failure_mode_ok` 必须是严格布尔值：非布尔/缺失为无效证据保持 `NOT_VERIFIED`，严格 `False` 为真实失败记 `VALIDATION_FAILED` 并长期保留；空通道判定不得升级。

## 5C. CC06-R3 定向边界修订

- **缺测不掩盖明确失败**：在通道判定与严格布尔条款判定完成后再处理缺测。任一已测通道明确超差/声明与数值冲突，或 `repeatability_satisfied`/`failure_mode_ok` 为严格 `False` 时，即使其他通道缺测仍记 `VALIDATION_FAILED`，并在失败尝试中同时保留 `unmeasured_channels` 与失败明细；同一请求补交全部合格值也不能翻案。仅缺测且无明确失败时保持 `NOT_VERIFIED` 并记录缺测清单，补齐后可升级；非严格布尔、非有限数值等无效输入仍按缺证保持 `NOT_VERIFIED`。
- **独立性核查返回值分离**：`check_protocol_independence` 将记录深拷贝后写入 `independence_checks`，并返回另一份深拷贝；调用方增删顶层字段、分组列表或嵌套冲突详情均不会改动账本记录。冲突记录仍参与升级判定，旧成功不能恢复。
- 版本：`closure.CONTRACT_VERSION="cc06-1.3"`、`ucs_bts_protocol.DRAFT_VERSION="cc06-1.3"`。

## 6. 集成说明

1. Codex 最终集成时，以研究者批准的数值填充草案后调用 `to_validation_protocol()`，由研究者/保管人显式 `lock()` 并经 `ClosureLedger.register_protocol(..., request_ids=[...])` 绑定请求；不得由 CC 代签。
2. 开发组与留出组的 `SampleIdentity` 必须在查看验证结果前登记，并用 `assert_split_independence` 检查；历史 T0 与全部开发 Run 排除出盲测。
3. 解除旧协议、修订容差或把验证数据转为开发数据时，走 `register_protocol` 新版本或 `convert_validation_to_development`，保留旧版本与旧判定；`protocol_history` 纳入归档核查。
4. `run_pr6_readiness.py` 仅作土尺度 PR6 回归门禁，其 `READY_FOR_AUTHORIZED_RUN` 或任何输出都不能解释为岩样 UCS/BTS 验证成功。
5. 真实 PFC 候选复算、许可与 WB06 盲测移交仍待 WB04-B/Codex 授权；本轮未执行，状态 `NOT_RUN` / `NOT_VERIFIED`。

## 7. 本轮验证分层汇总

| 类别 | 数量 | 说明 |
| --- | --- | --- |
| 本轮新求解 | 0（`NOT_RUN`） | 无授权、无许可、无 WB04-B 新 Run |
| 既有真实数据复算 | 0 | WB03 输入仅有 CC04 合成/样例复算；真实 BTS 答案未接触 |
| 离线回放 | 0 | 未重放 PFC300 真实运行数据 |
| 模拟/合成测试 | 42 项闭包测试（原 20 + CC06 8 + CC06-R1 7 + CC06-R2 4 + CC06-R3 3）+ 6 项 PR6 回归（原 5 + CC06 1）+ 32 项物理指标测试（CC04 10 + CC05 8 + CC04-R1 6 + CC05-R1 3 + CC05-R2 3 + CC05-R3 2）+ 35 项 BO 测试 | 仅在合成样例与既有离线夹具上运行；模拟回执被状态机拒绝 |

## 8. 剩余风险

- 协议草案中的容差、阈值来源、候选族、重复性与适用范围全部待研究者提供；在提供前无法锁定，也不构成可执行的验证协议。
- 独立性依赖研究者如实登记 `physical_specimen_id` 与原始数据哈希；错误或伪造标识无法由离线代码发现，需 Codex/保管人审计原始记录。
- `raw_data_sha256` 为空时只能靠 `raw_source_ref` 与物理试件号判定，若来源路径本身可复制换名，仍可能漏检；规则将其列为缺证条件，建议正式登记强制给出哈希。
- 盲测解封、保管人摘要留存与 WB06 独立复算流程尚未执行；真实材料标定与科研验证状态保持未验证。
