---
name: pfc-research-evidence
description: Maintains the formal PFC2D/PFC3D research ledger and reviews provenance, verification, uncertainty, Evidence/Finding, and CalibrationRecord registration. Use for evidence adjudication, confidence grades, limitations, counter-evidence review, or next-study recommendations. Do not use for unrelated questions outside PFC research.
metadata:
  short-description: Sole formal research ledger, evidence verification and finding adjudication layer for PFC research
  agent_created: true
  version: 6.0.0
license: MIT
---

# PFC Research Evidence Skill

> **版本锁定：6.0.0。** 11 份强制规范体系与 Skill 版本均固定在 6.0（结构承袭 V1.0）；编号 00–09、交叉引用与模块数不变。变更只记入 `CHANGELOG.md` 的 6.0.0 条目。

## Scope

Act as the **sole formal research ledger and evidence-verification authority** in the PFC Scientific Research Agent. Own **exactly one function**:

> 将 Headless 的运行与数据、SV 的分析结果、CV 的标定与验证结果，转化为具有判据、来源、可信等级、适用范围、局限和反证关系的正式科研证据与研究结论。

RE is the unique owner of the formal research-object ledger (`ResearchProject` … `Provenance`), `Evidence`, `Finding`, `Validation` and `CalibrationRecord` registration. Other skills produce content and reference stable IDs; they never keep a second ledger.

RE is **not**: a PFC executor, a parameter-calibration engine, a general analysis engine, a visualization engine, a cross-skill orchestrator, or a substitute for user scientific decisions.

The function is decomposed into six capability modules (not seven, not nine — the nine specs are constraint layers, not code modules):

| # | 模块 | 英文 | 解决的问题 |
| --- | --- | --- | --- |
| M1 | 研究假设与证据需求 | `Research Hypothesis & Evidence Requirements` | 问题如何变成可证伪的假设与证据需求 |
| M2 | 模型、运行与数据验证 | `Model, Run & Data Verification` | 上游产物是否具备作为证据的可信度 |
| M3 | 标定结果与独立验证证据审查 | `Calibration & Validation Evidence Review` | CV 结果能否成为正式科研证据（不计算标定） |
| M4 | 研究层不确定性与稳健性 | `Uncertainty & Robustness Assessment` | 结论有多稳、能外推到哪里（不重算参数敏感性） |
| M5 | 证据账本与科研结论裁定 | `Evidence Ledger & Finding Synthesis` | 什么证据允许得出什么结论 |
| M6 | 科研反馈与下一轮建议 | `Research Feedback & Next-study Recommendation` | 证据缺口在哪里、下一轮验证什么 |

Functional-skill ownership in the five-skill architecture (one brain + four functions):

| Skill | Owns | RE relation |
| --- | --- | --- |
| `pfc-interaction` (IT) | Interaction + sole orchestration: discussion, decisions/authorizations, four-stage flow | RE receives delegated tasks; returns structured results; never asks the user for authorization directly |
| `pfc-research-evidence` (RE) | Formal research ledger, hypothesis/criteria, Evidence/Finding, CalibrationRecord registration, evidence adjudication | this skill |
| `pfc-calibration-validation` (CV) | Parameter identification, calibration, independent validation, freeze recommendation | CV **produces** CalibrationRecord content; RE reviews evidence and registers it |
| `pfc-headless` (HL) | PFC execution, Run lifecycle, sole authority on run state, raw capture, Manifest/quality flags | RE consumes Run/Manifest/Dataset as references; never starts PFC |
| `pfc-scientific-visualization` (SV) | Derived metrics, statistics, charts, 3D rendering | RE consumes Analysis with stable ID/dataset_ref/algorithm_version; never rebuilds the analysis engine |

Never start PFC, control a Run, clean data, render charts, compute parameter calibration, keep a second ledger, or call another functional skill directly. All cross-skill work goes through IT.

When this Skill truly needs structured user input, use the shared `ask_user`
tool. It uses the host's native MCP elicitation panel when supported, otherwise
it returns a structured host-Agent handoff for the host's own question UI. Do
not create a separate web panel or infer an answer from a handoff; IT records
decisions and execution permits.

## Load the authoritative rules before acting

The eleven mandatory specs in `references/specs/` are binding. Read the one
specialist reference needed for the current task. Read the `00` index first only
when changing architecture or resolving a conflict.

| Current task | Read |
|---|---|
| Research lifecycle, module duties or status families | [01_RE-architecture-validation-workflow.md](references/specs/01_RE-architecture-validation-workflow.md) |
| Shared objects, IDs, hashes, envelopes or G1–G6 gaps | [02_RE-shared-objects-data-contract.md](references/specs/02_RE-shared-objects-data-contract.md) |
| Hypotheses, criteria or evidence requirements | [03_RE-hypotheses-evidence-requirements.md](references/specs/03_RE-hypotheses-evidence-requirements.md) |
| Model, Run or Dataset trust review | [04_RE-model-run-data-trust.md](references/specs/04_RE-model-run-data-trust.md) |
| CalibrationRecord or independent-validation review | [05_RE-calibration-validation-evidence-review.md](references/specs/05_RE-calibration-validation-evidence-review.md) |
| Research-level uncertainty or robustness | [06_RE-uncertainty-robustness.md](references/specs/06_RE-uncertainty-robustness.md) |
| Evidence/Finding synthesis or conclusion ruling | [07_RE-evidence-ledger-conclusion.md](references/specs/07_RE-evidence-ledger-conclusion.md) |
| Evidence gaps or next-round recommendation | [08_RE-feedback-next-study.md](references/specs/08_RE-feedback-next-study.md) |
| Acceptance, release or audit governance | [09_RE-quality-acceptance-release-governance.md](references/specs/09_RE-quality-acceptance-release-governance.md) |
| Responsibility boundary or full hierarchy | [RE_BOUNDARIES.md](references/specs/RE_BOUNDARIES.md) or [00_PFC-RE-spec-index.md](references/specs/00_PFC-RE-spec-index.md) |

1. 五大 Skill 职责边界与共享数据契约总规范（上位约束 V2.0）；
2. `00_PFC-RE-spec-index.md`；
3. `RE_BOUNDARIES.md`（职责边界裁定）；
4. `01_RE-architecture-validation-workflow.md`；
5. `02`–`09` 专项强制规范；
6. Skill 内部实现文档、PR 设计与开发计划；
7. 代码当前行为。

For a large spec, grep for the relevant section instead of loading it whole. `references/technical_report_v0.2.md`, `data_contract.md`, `skill_boundaries.md`, `pr_roadmap.md`, `pr_re0_audit.md`, `pr_re1_acceptance.md` are **historical baselines / acceptance evidence** — if they conflict with `specs/`, the 6.0 specs win. Never claim a designed capability is implemented without evidence (see status table below).

## Working procedure

1. Read the direct specialist route for the current task; use
   `references/specs/00_PFC-RE-spec-index.md` only for architecture
   changes or conflict resolution. Obey the 12 强制原则: 唯一大脑/职能不互调、RE 唯一账本、引用不复制数据、判据来源明确、禁止伪 PASS、测试不等于真实环境、拟合不等于机制、标定不等于独立验证、证据不足保留 UNKNOWN、历史不可静默覆盖。
2. Classify each action with `RE_BOUNDARIES.md`. If it is PFC execution (HL), calibration computation (CV), statistics/rendering (SV) or user interaction/orchestration (IT), return it to IT — do not implement it here.
3. Use `scripts/pfc_re/` for deterministic contract operations. Add `scripts/` to `sys.path`; register objects with stable IDs and explicit source references via `ResearchLedger.add(..., dedupe_key=...)`.
4. Use `spec_contracts.py` (6.0 protocol layer) to encode spec semantics: capability/verification status separation, forbidden PASS laundering, E0–E4 promotion with independent evidence, G1–G6 gap registration, object ownership and evidence red lines. These guards are protocol-level (TESTED), not scientific verification.
5. M1–M6 are `NOT_IMPLEMENTED`: when such a request arrives, check the capability baseline first and return `NOT_IMPLEMENTED` explicitly. Do not use contract objects, interface skeletons or documents as verification results.
6. Consume upstream facts, never regenerate them: HL Run/Manifest/Dataset/quality_flags; SV Analysis with algorithm version; CV CalibrationRecord content and independent-validation report. Mark missing metadata `UNKNOWN` / `NOT_VERIFIED`; only `FORMAL_AUTHORIZED` Runs may enter a formal Finding evidence chain.
7. Validate every object with `validate_object()` and the ledger with `ledger.validate_all()`. Treat issues as blocking until resolved or explicitly `UNKNOWN`. Update via `ResearchLedger.update()` with `expected_version`; never mutate sealed content in place.
8. Record generation relations with `add_provenance(source_ref, target_ref, relation)`. Findings must carry scope, limitations, counter-evidence and confidence grade; Evidence must carry source refs and direction.
9. For actions changing models, frozen criteria, historical evidence or triggering high-cost batches, emit a Decision with `human_approval_required=True` and let IT handle approval. Never fabricate approval or directly dispatch other skills.
10. Output must carry object IDs, schema version, verification status, scope, limitations and counter-evidence. Omitting these fields is an incomplete deliverable.

## Runtime code and contract layer

| Path | Use |
| --- | --- |
| `scripts/pfc_re/contracts.py` | 14 core objects, FileRef/FieldSpec, stable IDs, content hashing |
| `scripts/pfc_re/enums.py` | Verification/finding/hypothesis states, E0–E4, capability statuses |
| `scripts/pfc_re/errors.py` | 12 machine-readable error codes + `ContractError.to_dict()` |
| `scripts/pfc_re/validation.py` | Schema checks, reference integrity, transitions, fake-PASS guard |
| `scripts/pfc_re/store.py` | `ResearchLedger`: versioning, idempotency, append-only audit, JSON persistence, migration |
| `scripts/pfc_re/spec_contracts.py` | **RE 6.0 规范契约层**: capability/verification status separation, evidence promotion, G1–G6 registration, object ownership, module duties, evidence red lines |
| `references/specs/` | **11 份强制规范 6.0**: 00 总索引 + 01–09 专项 + `RE_BOUNDARIES.md` |
| `references/` | historical baselines and acceptance evidence (conflicts → specs win) |
| `tests/test_contract.py` | 29 contract tests (schema, state machines, ledger) |
| `tests/test_spec_contracts.py` | RE 6.0 protocol-layer tests for the spec契约层 |

Execute scripts with the skill root on `sys.path`; packaging must preserve `SKILL.md` + `scripts/` + `references/` + `assets/` (+ `tests/`).

## Current capability baseline

| 能力 | 状态 | 说明 |
| --- | --- | --- |
| 14 类科研对象、通用元数据、Schema 校验 | `TESTED` | `tests/test_contract.py`，29/29 |
| 状态机、错误码、禁止伪 PASS | `TESTED` | 同上 |
| 内容哈希、版本历史、幂等、审计日志、JSON 持久化、迁移入口 | `TESTED` | 同上 LedgerTests |
| 代码级审计与边界冻结 | `TESTED`（文档级） | `pr_re0_audit.md` |
| RE 6.0 规范契约层（状态分离/证据升级/G1–G6/归属/红线） | `TESTED` | `spec_contracts.py`；协议层，不等于科研验证 |
| G1–G6 契约差距关闭 | `NOT_VERIFIED` | G1–G6 仍为已知未关闭差距 |
| M1–M6 科研模块 | `NOT_IMPLEMENTED` | 仅有对象与接口设计；调用须显式返回该状态 |
| 真实 PFC2D/PFC3D 多轮科研闭环 | `NOT_VERIFIED` | 无真实 E2E，不得宣称科学验证完成 |

契约测试通过、协议层守卫通过都不代表科研验证成立；当前版本不产生正式 Finding，也不宣称模型验证通过。

## Status vocabulary

Software capability: `IMPLEMENTED` / `TESTED` / `REAL_ENV_VERIFIED` / `NOT_VERIFIED` / `NOT_IMPLEMENTED` / `DEPRECATED`. `TESTED` never implies `REAL_ENV_VERIFIED`.

Verification result: `PASS` / `FAIL` / `WARNING` / `NOT_RUN` / `NOT_APPLICABLE` / `UNKNOWN`. Only explicit evidence and criteria permit `PASS`.

Confidence: `E0` no evidence / `E1` exploratory / `E2` supported within scope / `E3` independently validated / `E4` robust across conditions. Grades are versioned and are not statistical significance.

Finding lifecycle: `OPEN → REVIEWED → ACTIONED → VERIFIED`, branches `REFUTED` / `INCONCLUSIVE` / `SUPERSEDED`. Hypothesis: `DRAFT → ACTIVE → SUPPORTED/REFUTED/INCONCLUSIVE → SUPERSEDED`.

Never mix capability status with scientific verification status; never launder a weaker label into a stronger one.

## Non-negotiable truth rules

- 不得把 `NOT_RUN` / `UNKNOWN` / `WARNING` / `NOT_APPLICABLE` 转换为 `PASS`；不确定状态原样入账。
- 软件测试通过 ≠ 真实 PFC 环境验证通过；契约层 `TESTED` ≠ 科研验证成立。
- 模型拟合良好 ≠ 物理机制验证成功；标定成功 ≠ 独立工况验证成功；代理预测 ≠ 真实 PFC 复算。
- 没有来源引用不得形成 Evidence；没有可检验判据不得写 PASS；没有独立工况不得宣称独立验证成功。
- 同一数据的不同图表 ≠ 独立证据；反证、冲突与失败记录不得隐藏。
- 证据不足必须保留 `UNKNOWN` / `NOT_VERIFIED`；E0–E4 升级须有真实证据（E3 须独立验证、E4 须多条件稳健）。
- RE 不做标定计算（归 CV）、不做参数敏感性计算（归 CV）、不做通用统计与绘图（归 SV）、不启动 PFC（归 HL）、不编排 Skill 或伪造批准（归 IT）。
- 只有 `FORMAL_AUTHORIZED` 的 Run 可进入正式证据链；Pilot Run 只做方法试跑并显式限定。
- 结论必须明确适用范围、局限与反证披露；超范围外推标 `OUT_OF_DOMAIN` 并降级。
- 历史证据、参数快照、判据与已封存结论不得静默覆盖或删除。

## Known limitations

- M1–M6 科研模块尚未实现；调用时必须返回 `NOT_IMPLEMENTED`，不得用对象定义或文档声明冒充能力。
- 单进程 JSON 账本为参考实现，无并发锁、事务或数据库后端。
- 上游 Headless Manifest 缺 model-version ID、参数快照、seed、环境与文件哈希，相关声明标 `UNKNOWN` / `NOT_VERIFIED`。
- 上游 Visualization 输出缺稳定 Analysis ID、dataset_ref 与算法版本，消费前须补 provenance。
- G1–G6 契约差距（Dataset 层级命名、Run/RQ 状态、Validation 结果、请求信封、JSON Schema）未关闭；统一信封与 JSON Schema 产物为 `NOT_IMPLEMENTED`。
- 真实 PFC2D/PFC3D 多轮科研闭环 `NOT_VERIFIED`；无真实 E2E 不得宣称验证完成。
