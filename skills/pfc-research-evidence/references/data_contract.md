# Shared Research Data Contract — 快速参考

契约版本 `1.0.0`，实现位于 `scripts/pfc_re/`。完整理由见 `technical_report_v0.2.md` §4–5；测试证据见 `pr_re1_acceptance.md`。

## 1. 核心对象

| 对象 | ID 前缀 | 作用 |
|---|---|---|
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

## 2. 通用元数据

所有对象都应具备：`id`、`project_id`、`schema_version`、`created_at`、`updated_at`、`created_by`、`source_refs`、`content_hash`、`status`、`metadata`、`version`。

- 对象 ID 由前缀 + UUID 生成，不从文件名推断；
- `content_hash` 为除自身外全部字段的规范化 SHA-256；`update()` 后必须重新计算；
- `source_refs` 与 `*_ref` / `*_refs` 字段存放稳定对象 ID；`model_script_ref` 是文件路径，不参与引用完整性检查；
- 对象更新产生新版本，旧版本保留在 `ResearchLedger.get_version()` 中。

## 3. Run 最低追溯字段

`experiment_ref`、`model_version_ref`、`pfc_version`、`dimension`（2D/3D）、`seed`、`environment`、`started_at`、`ended_at`、`termination_reason`、`data_collection_config`、`output_files`（path + size_bytes + sha256）。

上游 Manifest 常缺模型版本、参数快照、随机种子、环境与文件哈希；无法补齐时必须标记 `UNKNOWN` / `NOT_VERIFIED`。

## 4. 状态语义

验证结果：`PASS` / `FAIL` / `WARNING` / `NOT_RUN` / `NOT_APPLICABLE` / `UNKNOWN`。禁止把后四类自动升级为 `PASS`。

Finding：`OPEN → REVIEWED → ACTIONED → VERIFIED`，分支 `REFUTED` / `INCONCLUSIVE` / `SUPERSEDED`。

Hypothesis：`DRAFT → ACTIVE → SUPPORTED/REFUTED/INCONCLUSIVE → SUPERSEDED`。

置信等级：`E0` 无证据、`E1` 探索性、`E2` 范围内支持、`E3` 独立验证、`E4` 多条件稳健。等级版本化，不等同统计显著性。

## 5. 错误码

`SCHEMA_VALIDATION_ERROR`、`INVALID_REFERENCE`、`INVALID_TRANSITION`、`DUPLICATE_ID`、`VERSION_CONFLICT`、`NOT_FOUND`、`UNSUPPORTED_SCHEMA_VERSION`、`MIGRATION_REQUIRED`、`MIGRATION_FAILED`、`HASH_MISMATCH`、`IDEMPOTENCY_CONFLICT`、`FAKE_PASS`。异常通过 `ContractError.to_dict()` 输出机器可读结果。

## 6. 账本用法

```python
from pfc_re import ResearchLedger, ResearchProject, new_id, validate_object

ledger = ResearchLedger("research_ledger.json")
project = ResearchProject(id=new_id("proj"), project_id="demo", name="UCS study")
assert validate_object(project) == []
ledger.add(project, dedupe_key="demo-project")
ledger.add_provenance(project.id, experiment.id, "CONTAINS")
issues = ledger.validate_all()
ledger.save()
```

`update()` 使用 `expected_version` 做乐观锁；写入后审计日志只追加。迁移通过 `register_migration(from_version, to_version, fn)` 注册，要求唯一路径。
