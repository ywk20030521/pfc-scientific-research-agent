# PR-RE-1 — 统一科研数据契约验收记录

**日期：** 2026-11-27
**状态：** TESTED（29/29 单元测试通过）；NOT_VERIFIED（尚未接入真实 PFC 数据）
**实现位置：** `pfc_re/`（enums.py / errors.py / contracts.py / validation.py / store.py / __init__.py）
**测试位置：** `tests/test_contract.py`

---

## 1. 实现内容

### 1.1 核心对象（13 类）
ResearchProject、ResearchQuestion、Hypothesis、Experiment、ModelVersion、Run、Dataset、Analysis、Evidence、Finding、Validation、Decision、Provenance。

- 通用元数据：`id`（前缀+UUID）、`project_id`、`schema_version`、`created_at`/`updated_at`、`created_by`、`source_refs`、`content_hash`、`status`、`metadata`、`version`。
- Run 最低追溯字段：`experiment_ref`、`model_version_ref`、`pfc_version`、`dimension`、`seed`、`environment`、`started_at`/`ended_at`、`termination_reason`、`data_collection_config`、`output_files`（路径+大小+SHA-256）。
- Dataset 口径：`kind`（raw/normalized/derived）、字段单位与量纲、时间基准、采样间隔、文件引用与哈希、行数、质量标记。
- Finding：假设引用、证据/实验/Run/Dataset/Analysis 引用、适用范围、不确定性、局限、反证、E0–E4 置信等级、状态机。
- Decision：触发证据、动作、待验证问题、所需输入、预期指标、通过/失败判据、成本、风险、是否需人工批准。

### 1.2 统一状态与错误码
- 验证状态：`PASS / FAIL / WARNING / NOT_RUN / NOT_APPLICABLE / UNKNOWN`；`assert_no_fake_pass` 禁止从 `NOT_RUN/UNKNOWN/WARNING/NOT_APPLICABLE` 升级为 `PASS`。
- Finding 状态机：`OPEN → REVIEWED → ACTIONED → VERIFIED`，分支 `REFUTED/INCONCLUSIVE/SUPERSEDED`，拒绝跳步。
- Hypothesis 状态机与生命周期状态机独立实现。
- 错误码：`SCHEMA_VALIDATION_ERROR / INVALID_REFERENCE / INVALID_TRANSITION / DUPLICATE_ID / VERSION_CONFLICT / NOT_FOUND / UNSUPPORTED_SCHEMA_VERSION / MIGRATION_REQUIRED / MIGRATION_FAILED / HASH_MISMATCH / IDEMPOTENCY_CONFLICT / FAKE_PASS`；异常可输出机器可读 `to_dict()`。

### 1.3 账本与接口约束
- `ResearchLedger.add/update/get/list/get_version`：稳定 ID、版本递增、历史版本只读保存、`expected_version` 乐观锁。
- `dedupe_key` 幂等写入与审计日志（只追加，外部拿到的是副本）。
- `validate_all()` 全账本 Schema + 引用完整性检查。
- `add_provenance()` 记录对象间生成关系。
- `save/load` JSON 原子写（`.tmp` + replace），`register_migration/migrate_payload` 提供前向迁移入口。

---

## 2. 测试证据

运行命令（工作区 `<你的 PFC-RE 工作目录>`）：

```bash
python -m unittest discover -s tests -v
```

结果：

```
Ran 29 tests in 0.044s
OK
```

覆盖分组：
- SchemaTests（11 项）：全对象合法性、ID 前缀、可证伪条件、Run 文件哈希、Dataset 单位/文件引用、Finding 证据引用、Decision 判据、哈希篡改、Schema 版本、未知对象类型、E0–E4。
- StateMachineTests（4 项）：Finding 正常路径、非法跳步、Hypothesis 状态、禁止伪 PASS（含 NOT_RUN/WARNING/NOT_APPLICABLE）。
- LedgerTests（14 项）：增删查、重复 ID、幂等、幂等冲突、版本历史、版本冲突、非法转换、伪 PASS 拦截、引用完整性、Provenance、JSON 往返、迁移（已注册/未注册）、审计日志不可变。

---

## 3. 已知限制（如实标注）

- 文件存储是单进程参考实现，无并发锁、无事务、无数据库后端；多用户/大规模场景需后续选型。
- 无真实 PFC Run/Dataset 接入，故本 PR 为 `TESTED`，不是 `REAL_ENV_VERIFIED`；PR-RE-2 接入真实 Manifest 时再验证字段映射。
- `ModelVersion.model_script_ref` 属文件路径而非对象 ID，引用完整性检查显式排除；文件存在性校验留待 PR-RE-2。
- 迁移框架要求单一注册路径；多分支迁移与数据变换脚本留待后续版本。
- 未执行《PFC 科研助手目标总体规划》的第一步/第三步（用户明确暂不做）。

---

## 4. 回滚方案

删除 `pfc_re/`、`tests/`、`docs/PR_RE1_验收记录.md` 即可；PR-RE-1 不修改任何现有 Skill，也不写入本工作区之外的文件。

---

## 5. 验收判定

**PR-RE-1 通过单元测试验收（TESTED），进入 PR-RE-2 前置条件满足；真实环境验证状态保持 NOT_VERIFIED。**
