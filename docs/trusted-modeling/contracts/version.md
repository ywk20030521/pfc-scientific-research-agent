# C0 公共契约 · 版本说明

## 版本记录

| 版本 | 日期 | 状态 | 内容 | 作者 |
|---|---|---|---|---|
| 0.1.0 | 2026-12-26 | **草案（DRAFT_PENDING_THREE_PARTY_FREEZE）** | 首版：13 项必需字段、字段映射、状态词表、读取判定规则、normal/missing/failed 三份 `simulated` 示例与读取测试 | Claude（代拟稿） |

- 当前版本号：`0.1.0`；契约文件：[field_mapping.json](field_mapping.json)（机器可读）、[field_mapping.md](field_mapping.md)（说明）。
- **v1.0 尚未签发**：按逐日计划 Day 3/5，需 A（可观察性确认）、B（回读与三类输出）、C（主持并汇总歧义决定）三方确认后，由 C 签发 `interface_freeze_v1.0.md`。本稿不代签。
- 后续改动只允许升版本（`0.1.0 → 0.2.0 → … → 1.0.0`），不覆盖旧版本记录；每个决定给编号。

## 与既有资料的对应

| 本稿来源 | 内容 |
|---|---|
| `output/PFC三方任务书/03_Codex_证据与集成.md` C0「必需信息」 | 13 项必需字段（课题和案例 …… 验证状态） |
| `output/可信建模任务_第1-30天逐日计划_20261225.md` Day 2–5 | 交付物清单：`field_mapping.md|json`、`version.md`、`examples/{normal,missing,failed}.json`、`test_read_contract.py`；预期判定 normal→PASS、missing→缺证、failed→失败 |
| `docs/trusted-modeling/evaluation/experiment_register.md`（ER-01） | 字段状态词 `PROVIDED`/`NOT_PROVIDED`/`NOT_CAPTURED`/`NOT_VERIFIED`/`NOT_APPLICABLE` |
| `docs/trusted-modeling/evaluation/blind_handoff.md`（BH-01） | 数据角色用途字段（标定/调参/选模/代理训练/提前泄露） |
| `docs/trusted-modeling/evaluation/report_template.md`（RT-01） | 证据类型 `SYNTHETIC_DRILL`/`REAL_TEST`/`REAL_PFC`/`NOT_APPLICABLE`；不缺证不默认通过 |
| `skills/pfc-research-evidence/scripts/pfc_re/enums.py` | `VerificationStatus` 六态；不洗白原则 |
| `skills/pfc-research-evidence/scripts/pfc_re/contracts.py` | `ModelVersion`、`Run`、`Dataset`、`Analysis`、`Validation` 等既有字段名 |
| `skills/pfc-calibration-validation/scripts/pfc_calibration/closure.py` | `ModelConditionSnapshot.condition_fingerprint`、`RunReceipt.parameter_snapshot`/`parameter_snapshot_hash`、`OperationPermit.condition_fingerprint` |
| `skills/pfc-scientific-visualization/scripts/analysis/rock_mechanics.py` | `METHOD_VERSION = "cc04-1.1"`；指标 item 结构（`id`,`status`,`value`,`unit`,`formula`,`inputs`,`reason`） |
| `skills/pfc-scientific-visualization/scripts/analysis/physical_diagnostics.py` | `DIAGNOSTIC_VERSION = "cc05-1.3"`；诊断输出字段（`class`,`status`,`code`,`observed`,`criterion`,`suggested_action`…） |

## 待三方确认的歧义项（本稿的暂定处置）

| 编号 | 歧义 | 本稿暂定处置 | 需谁确认 |
|---|---|---|---|
| AMB-01 | 字段状态词（5 态）与 RE `VerificationStatus`（6 态）是两套词表 | `field.status` 用 5 态；顶层 `verification_status` 用 RE 6 态；两套不混用 | C 汇总、三方确认 |
| AMB-02 | `scientific_validation` 是否独立于 `verification_status` | 独立字段，恒 `NOT_VERIFIED`，不随读取 PASS 升级 | 研究负责人 / 三方 |
| AMB-03 | `data_role.role` 缺少既有枚举（ER-01 只列用途字段） | 建议 `role` 取 RT-01 证据类型，并保留 5 个用途布尔字段（来自 BH-01） | A/B/C |
| AMB-04 | 指标 item 的状态与原因码 | 沿用 CC04：`COMPUTED`/`NOT_COMPUTED`，原因码如 `LOAD_UNIT_MISSING`、`MISSING_INITIAL_HEIGHT` | B 确认即可 |
| AMB-05 | 「父版本」的既有表达不统一（RE `version`、workflow `record_version`、supersedes） | 示例用 `parent_record_id` + `parent_version` 字符串，首版 `NOT_APPLICABLE` + reason | C |
| AMB-06 | 「运行前允许没有 Run」如何与「必需字段齐全」并存 | `run_and_data_source.status = PROVIDED`，内含 `run.run_status = NOT_APPLICABLE` + `reason` | C |
| AMB-07 | 读取 PASS 的语义边界 | 只代表契约读取与字段/判据表达通过；不代表科学验证通过（`scientific_validation` 恒 `NOT_VERIFIED`） | 三方确认并写入冻结记录 |
| AMB-08 | 判据阈值来源 | 本稿示例阈值均为 `simulated_*` 示例判据，非真实标准；真实判据须由研究者/预注册给出 | 研究负责人 |

## 冻结条件（G1 待办）

1. A 对照 12 题评分表核对「可评分字段是否可观察」，交可观察性确认单。
2. B 按 v1.0 读取三份示例并交 B 侧三类模拟输出（正常、缺少单位、已知判据不满足）。
3. C 汇总上述歧义决定并签发 `interface_freeze_v1.0.md`（含三方确认与日期）。
4. 冻结后改动只允许升版本；不得以 v0.1 草案冒充已冻结接口。

## 本次（2026-12-26）补交说明

- 审计（`output/trusted-audit-20261226/`）指出 `docs/trusted-modeling/contracts/` 与 `integration/` 缺失、normal/missing/failed 示例及读取测试缺失。
- 本稿为补交的 v0.1 草案；`integration/` 侧只做了读取回执（见 [../integration/readback_20261226.md](../integration/readback_20261226.md)），未冒充已冻结。
