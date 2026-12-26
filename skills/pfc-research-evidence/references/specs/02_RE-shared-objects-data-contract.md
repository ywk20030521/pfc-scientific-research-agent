# RE-02 — RE 共享科研对象与数据契约强制规范 6.0
> 版本 6.0（与 PFC 生态 6.0 对齐，结构承袭 V1.0）；编号与交叉引用不变。


**规范编号：** RE-02
**规范级别：** 强制（RE 体系数据契约规范）
**适用对象：** 14 类共享科研对象、`ResearchLedger`、跨 Skill 请求信封
**关联规范：** RE-01（架构）、RE-03 至 RE-08（模块对象消费）、RE-09（验收）、`RE_BOUNDARIES.md`
**上位约束：** `00_PFC-RE-spec-index.md`；《PFC 五大 Skill 职责边界与共享数据契约规范 V2.0》
**实现基线：** `../data_contract.md`、`../pr_re1_acceptance.md`、`../technical_report_v0.2.md` §4–5；代码位于 `scripts/pfc_re/`

---

## 1. 设计目标

定义 RE 账本的对象 Schema、稳定 ID、版本、来源、哈希、审计与跨 Skill 数据语义，并显式管理 G1–G6 契约差距。核心回答：**五大 Skill 如何以一致的语义引用同一套科研对象，而不复制数据、不产生第二套账本？**

## 2. 强制原则

1. **稳定 ID 唯一**：对象 ID 由前缀 + UUID 生成，不从文件名推断；引用只传 ID 与 Schema 版本。
2. **不复制大型数据**：大型数据通过稳定 ID、FileRef、Manifest、版本与哈希引用。
3. **封存不可变**：`content_hash` 为除自身外全部字段的规范化 SHA-256；`update()` 后必须重算；已封存内容与历史版本不得静默覆盖。
4. **引用完整性**：`source_refs` 与 `*_ref(s)` 存放稳定对象 ID；`model_script_ref` 是文件路径，显式排除引用完整性检查。
5. **差距显式化**：G1–G6 未关闭前，相关结论标 `NOT_VERIFIED`，不得靠文档模糊处理或用实现现状反推规范已满足。
6. **幂等与审计**：写操作幂等，审计日志只追加。

## 3. 核心对象（14 类）

| 对象 | ID 前缀 | 作用 |
| --- | --- | --- |
| ResearchProject | `proj_` | 科研项目容器 |
| ResearchQuestion | `rq_` | 研究问题，关联 Hypothesis |
| Hypothesis | `hyp_` | 可验证假设，含支持/反证判据 |
| Experiment | `exp_` | 工况与实验设计，绑定 ModelVersion |
| ModelVersion | `mv_` | 模型脚本、参数快照、PFC 版本、维度 |
| Run | `run_` | 一次真实仿真，含时间、终止原因、输出文件哈希 |
| Dataset | `ds_` | raw/normalized/derived 数据，含单位与采样口径 |
| Analysis | `an_` | 分析记录，含输入 Dataset、方法、算法版本、指标 |
| Evidence | `ev_` | 证据记录，含来源对象、位置、支持方向 |
| Finding | `find_` | 科研发现，含证据、范围、局限、反证、置信等级 |
| Validation | `val_` | 验证活动，含判据、方法、观测值、结果 |
| Decision | `dec_` | 科研决策，含判据、成本、风险、是否需人工批准 |
| Provenance | `prov_` | 对象间生成关系 |

**CalibrationRecord** 的内容由 CV 生产，RE 以正式对象登记、版本管理与证据审查；不得由 CV 建立第二套账本，也不得由 RE 复制 CV 的标定算法（见 RE-05、`RE_BOUNDARIES.md` §3）。

## 4. 通用元数据契约

所有对象应具备：`id`、`project_id`、`schema_version`、`created_at`、`updated_at`、`created_by`、`source_refs`、`content_hash`、`status`、`metadata`、`version`。

- 对象 ID 由前缀 + UUID 生成；
- `content_hash` 为除自身外全部字段的规范化 SHA-256，`update()` 后必须重算；
- 对象更新产生新版本，旧版本保留在 `ResearchLedger.get_version()`；
- `add()` 顺序：Schema 校验 → `dedupe_key` 幂等命中 → 重复 ID 检查（顺序错误会导致幂等失效）；
- `update()` 使用 `expected_version` 做乐观锁；写入后审计日志只追加，外部拿到的是副本；
- `save()` 写 `.tmp` 后原子替换；迁移要求唯一注册路径，循环或歧义报错。

## 5. 关键对象最低字段

### 5.1 Run 最低追溯字段

`experiment_ref`、`model_version_ref`、`pfc_version`、`dimension`（2D/3D）、`seed`、`environment`、`started_at`、`ended_at`、`termination_reason`、`data_collection_config`、`output_files`（path + size_bytes + sha256）。

上游 Manifest 常缺模型版本、参数快照、随机种子、环境与文件哈希；无法补齐时必须标 `UNKNOWN` / `NOT_VERIFIED`。只有 `FORMAL_AUTHORIZED` 的 Run 可进入正式 Finding 证据链。

### 5.2 Dataset 口径

`kind`（raw / normalized / derived）、字段单位与量纲、时间基准、采样间隔、文件引用与哈希、行数、质量标记。Headless 生产原始数据并给出 `quality_flags`，RE 登记对象并审查其对结论的影响，不重复清洗。

### 5.3 Analysis 口径

输入 Dataset 引用、方法、算法版本、指标与输出引用。SV 生产分析结果，RE 登记引用和来源；无稳定 ID / dataset_ref / algorithm_version 的输出须先包装并记录来源文件哈希。

### 5.4 Finding 口径

假设引用、证据/实验/Run/Dataset/Analysis 引用、适用范围、不确定性、局限、反证、E0–E4 置信等级、状态机。Finding 必须至少引用一项 Evidence 并给出范围与局限。

### 5.5 Decision 口径

触发证据、动作、待验证问题、所需输入、预期指标、通过/失败判据、成本、风险、是否需人工批准。用户授权事实由 Interaction 管理，RE 只登记科研决策引用；不得把建议写成已获批准的 Decision。

## 6. 状态语义与错误码

**验证结果：** `PASS` / `FAIL` / `WARNING` / `NOT_RUN` / `NOT_APPLICABLE` / `UNKNOWN`；禁止把后四类自动升级为 `PASS`。`FAIL → PASS` 需外部证据，不由本层自动升级。

**Finding：** `OPEN → REVIEWED → ACTIONED → VERIFIED`，分支 `REFUTED` / `INCONCLUSIVE` / `SUPERSEDED`。

**Hypothesis：** `DRAFT → ACTIVE → SUPPORTED / REFUTED / INCONCLUSIVE → SUPERSEDED`。

**置信等级：** `E0` 无证据、`E1` 探索性、`E2` 范围内支持、`E3` 独立验证、`E4` 多条件稳健。等级版本化，不等同统计显著性。

**错误码：** `SCHEMA_VALIDATION_ERROR`、`INVALID_REFERENCE`、`INVALID_TRANSITION`、`DUPLICATE_ID`、`VERSION_CONFLICT`、`NOT_FOUND`、`UNSUPPORTED_SCHEMA_VERSION`、`MIGRATION_REQUIRED`、`MIGRATION_FAILED`、`HASH_MISMATCH`、`IDEMPOTENCY_CONFLICT`、`FAKE_PASS`；异常通过 `ContractError.to_dict()` 输出机器可读结果。

## 7. 跨 Skill 请求信封（G5）

所有跨 Skill 调用须包含：`request_id`、`idempotency_key`、`schema_version`、`source_ref`、`target`、`status`、`payload_refs`、`error_context`、`timestamp`。

- 传 ID 与 Schema 版本，不传大型数组；
- 重复请求须幂等或明确返回重复风险；
- 失败保留错误上下文与部分产物；未知状态保持 `UNKNOWN` / `RECOVERY_REQUIRED`；
- 高风险动作（改模型、覆盖历史、改冻结判据、高成本批量）必须经 Interaction 的用户授权。

当前代码仅在账本层实现幂等键，统一请求信封适配层尚未落地（G5 未关闭）。

## 8. G1–G6 契约差距登记

| # | 差距 | 现状 | 强制处置 |
| --- | --- | --- | --- |
| G1 | Dataset 层级命名 | 规范用 `STANDARDIZED`；代码用 `normalized` | 在 RE-02 内统一为 `standardized` 或提供兼容别名；不得静默改写 |
| G2 | Run 状态集 | 规范定义 `CREATED/PREPARING/SUBMITTED/…`；代码用通用 `DRAFT/ACTIVE/FROZEN/…` | 接入真实 Manifest 时补 Run 专用状态枚举 |
| G3 | ResearchQuestion 状态 | 规范为 `OPEN/DISCUSSING/REFINED/…`；代码用通用生命周期 | 与 Interaction 对齐后补枚举 |
| G4 | Validation 结果 | 规范用顶层 `status`；代码用 `result` 字段 + 生命周期 `status` | 固定语义；接口层提供映射 |
| G5 | 请求/响应信封 | 规范定义 `request_id/idempotency_key/…`；代码仅在账本层实现幂等键 | 补统一信封适配层 |
| G6 | JSON Schema 产物 | 只有 dataclass 与单元测试 | 后续导出 JSON Schema 文件供外部 Skill 校验 |

**原则**：差距不是“文档没写好”，而是契约未冻结；在关闭前，相关结论必须标 `NOT_VERIFIED`。不得用实现现状反推规范已满足。

## 9. 禁止事项与异常处理

**禁止：** 用文件名推断对象 ID；静默覆盖历史版本或封存内容；把 `model_script_ref` 当对象 ID 校验；在无来源引用时登记 Evidence；在 G1–G6 未关闭时宣称契约完全对齐。

**异常处理：** Schema 校验失败返回 `SCHEMA_VALIDATION_ERROR`；未知对象类型报错；迁移无注册路径返回 `MIGRATION_REQUIRED`；哈希不匹配返回 `HASH_MISMATCH`；幂等冲突返回 `IDEMPOTENCY_CONFLICT`。所有错误以机器可读形式回执 Interaction。

## 10. 验收指标与实现状态

**验收清单：**

- [ ] 14 类对象均可校验、可哈希、可版本化、可幂等写入；
- [ ] 禁止伪 PASS 有守护测试；引用完整性检查覆盖所有 `*_ref(s)`（除 `model_script_ref`）；
- [ ] G1–G6 逐项有决策或兼容映射，未关闭项标 `NOT_VERIFIED`；
- [ ] 跨 Skill 请求信封在集成测试中可验证；
- [ ] 历史对象与 Schema 迁移回归测试通过。

**实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
| --- | --- | --- |
| 14 类对象、通用元数据、Schema 校验 | `TESTED` | `../pr_re1_acceptance.md`，29/29 |
| 状态机、错误码、禁止伪 PASS | `TESTED` | 同上 |
| 哈希、版本、幂等、审计、JSON 往返、迁移入口 | `TESTED` | 同上 |
| 跨 Skill 请求信封 | `NOT_IMPLEMENTED` | G5 |
| JSON Schema 产物 | `NOT_IMPLEMENTED` | G6 |
| G1–G6 完全关闭 | `NOT_VERIFIED` | `../technical_report_v0.2.md` §5.2 |

契约测试通过不等于跨 Skill 数据语义已对齐；引用上游对象时须逐项核对来源与版本。
