# RE-09 — RE 质量验收与发布治理强制规范 6.0
> 版本 6.0（与 PFC 生态 6.0 对齐，结构承袭 V1.0）；编号与交叉引用不变。


**规范编号：** RE-09
**规范级别：** 强制（RE 体系质量与发布规范）
**适用对象：** RE 测试体系、集成验收、真实 PFC E2E、审计、迁移、版本与发布
**关联规范：** RE-01（架构）、RE-02（数据契约）、RE-03 至 RE-08（模块验收落点）、`RE_BOUNDARIES.md`
**上位约束：** `00_PFC-RE-spec-index.md`
**证据基线：** `../pr_re0_audit.md`、`../pr_re1_acceptance.md`、`../technical_report_v0.2.md`、`../pr_roadmap.md`

---

## 1. 设计目标

定义 RE 的验收层级、真实 PFC E2E 要求、审计与迁移治理、版本与发布门槛。核心回答：**什么条件下 RE 可以宣称某一能力可用或发布？什么情况下必须保持 `NOT_VERIFIED`？**

## 2. 强制原则

1. **分层验收**：契约层、模块层、集成层、证据层、真实环境层、端到端层、回归层逐层通过，不得跨层宣称。
2. **真实验收不可代替**：软件测试通过不等于真实 PFC 环境验证通过；不得用合成数据替代真实 PFC E2E。
3. **诚实能力状态**：实现状态按 `IMPLEMENTED / TESTED / REAL_ENV_VERIFIED / NOT_VERIFIED / NOT_IMPLEMENTED / DEPRECATED` 如实标注；相邻 Skill 测试成绩不计为 RE 能力。
4. **失败保留**：不得通过删除失败案例、隐藏反证或降低科学判据制造通过结果。
5. **历史可追溯**：Schema 迁移、版本历史、审计日志与已封存证据必须保留；不得静默覆盖。
6. **模块独立验收**：每个新增模块必须有单独测试、集成测试与能力状态记录。

## 3. 七层验收体系

| 层 | 内容 | 当前证据 | 门槛 |
| --- | --- | --- | --- |
| 1 契约层 | 对象、Schema、版本、哈希、幂等、状态机 | 29/29 契约测试 `TESTED` | 必须通过 |
| 2 模块层 | M1–M6 各自功能测试 | `NOT_IMPLEMENTED` | 实现后逐模块通过 |
| 3 集成层 | 与 Headless、SV、CV、Interaction 的数据映射与引用测试 | `NOT_VERIFIED` | 真实字段映射通过 |
| 4 证据层 | 反证、冲突、伪 PASS、范围外推、追溯测试 | 仅契约层禁止伪 PASS `TESTED` | 模块实现后必须通过 |
| 5 真实环境层 | 真实 PFC2D/PFC3D Run、Dataset、Analysis、CalibrationRecord 接入 | `NOT_VERIFIED` | 真实数据接入通过 |
| 6 端到端层 | 至少一个完整多轮科研闭环 | `NOT_VERIFIED` | 真实 E2E 通过 |
| 7 回归层 | 历史对象、Schema 迁移、审计记录、兼容性 | 契约层迁移入口 `TESTED` | 每次发布通过 |

**发布门槛：** 第 1、2、3、4、7 层必须全部通过；涉及真实环境或 E2E 能力声明时，第 5、6 层也必须通过。未通过时相应能力只能标 `NOT_VERIFIED` / `NOT_IMPLEMENTED`，不得发布为已验证。

## 4. 测试体系

### 4.1 契约层（已通过）

- `tests/test_contract.py`：29 项，覆盖 SchemaTests 11、StateMachineTests 4、LedgerTests 14；
- 包括：全对象合法性、ID 前缀、可证伪条件、Run 文件哈希、Dataset 单位/文件引用、Finding 证据引用、Decision 判据、哈希篡改、Schema 版本、未知对象类型、E0–E4、Finding 正常/非法跳步、Hypothesis 状态、禁止伪 PASS、幂等、版本历史/冲突、引用完整性、Provenance、JSON 往返、迁移、审计日志不可变。

### 4.2 模块层（待建立）

- M1：可证伪判据完整性、证据需求生成；
- M2：四类验证分列、禁止把正常结束写为物理验证；
- M3：CV 结果来源审查、隔离审查、CalibrationRecord 登记；
- M4：研究层稳健性、外推降级；
- M5：反证/冲突、E0–E4、双向追溯、禁止伪 PASS；
- M6：建议判据完整性、批准分离、闭环状态。

### 4.3 集成层与证据层

- 与 Headless Manifest / quality_flags 的字段映射；
- 与 SV Analysis 的稳定 ID / dataset_ref / algorithm_version 包装；
- 与 CV CalibrationRecord 内容、参数快照、独立验证报告的对接；
- 与 Interaction 的派发、授权引用与 `evidence_refs` 语义转换；
- 反证、冲突、范围外推与伪 PASS 负向用例。

### 4.4 真实环境层与 E2E

- 真实 PFC2D/PFC3D Run、Dataset、Analysis、CalibrationRecord 接入；
- 至少覆盖单轴压缩、代表性三维模型、多工况对比、重复试验与负向案例；
- 至少一个完整多轮科研闭环：假设 → 证据 → Finding → 下一轮建议 → 新证据 → Finding 更新；
- 只有 `FORMAL_AUTHORIZED` 的 Run 可进入正式证据链。

## 5. 审计、迁移与版本治理

### 5.1 审计

- `ResearchLedger.audit_log` 只追加，外部访问返回副本；
- 每次写入记录对象 ID、操作类型、时间、操作者、版本与 dedupe_key；
- 高风险动作（改模型、覆盖历史、改冻结判据、高成本批量）必须经 Interaction 用户授权，RE 只登记决策引用。

### 5.2 版本与迁移

三类版本必须分离：

- Skill 软件版本（`SKILL.md` / CHANGELOG）；
- Schema 版本（`SCHEMA_VERSION`，当前 1.0.0）；
- 对象版本（`version` 字段，每次 `update()` 递增，历史只读保留）。

迁移：`register_migration(from, to, fn)` + `migrate_payload()`；无注册路径抛 `MIGRATION_REQUIRED`，循环或歧义抛 `MIGRATION_FAILED`；旧数据不得因 Skill 升级被静默改写。

### 5.3 发布

- 发布说明须列明实现状态、证据等级、已知限制与未关闭差距（G1–G6）；
- 规范体系与 SKILL.md 交叉引用一致，编号 01–09 对齐；
- 源目录、安装目录与 docs 规范副本保持一致；
- 不得通过文档措辞把 `NOT_IMPLEMENTED` 写成可用能力。

## 6. 禁止事项与异常处理

**禁止：** 跨层宣称能力；用合成数据替代真实 PFC E2E；把相邻 Skill 测试成绩计为 RE 成绩；删除失败案例；静默覆盖历史对象或证据；在 G1–G6 未关闭时宣称契约完全对齐。

**异常处理：** 测试失败时定位到具体层级并阻塞发布；真实 E2E 无法执行时保持 `NOT_VERIFIED` 并记录原因；迁移失败回滚并报 `MIGRATION_FAILED`；规范与实现冲突时以规范为准，记为不符合项。

## 7. 验收指标与实现状态

**验收清单：**

- [ ] 29 项契约测试在源目录与安装目录均通过；
- [ ] SKILL.md / README / CHANGELOG / 11 份规范交叉引用一致；
- [ ] quick_validate 校验通过；
- [ ] G1–G6 逐项有状态记录，未关闭项明确标 `NOT_VERIFIED`；
- [ ] 新增模块有单独测试与能力状态记录；
- [ ] 真实 PFC E2E 完成前不宣称真实环境验证。

**实现状态（如实标注）：**

| 能力 | 状态 | 依据 |
| --- | --- | --- |
| 契约层 29 项测试 | `TESTED` | `../pr_re1_acceptance.md` |
| 代码级审计与边界冻结 | `TESTED`（文档级） | `../pr_re0_audit.md` |
| 模块层、集成层、证据层测试 | `NOT_IMPLEMENTED` | `../pr_roadmap.md` |
| 真实 PFC E2E 与多轮闭环 | `NOT_VERIFIED` | 无真实数据 |
| G1–G6 关闭 | `NOT_VERIFIED` | `../technical_report_v0.2.md` §5.2 |

**发布判定：当前 RE 仅具备契约层能力，不具备科研模块与真实环境验收能力；任何发布说明必须如实反映这一点。**
