# pfc-research-evidence

PFC Research Evidence Skill（RE-Skill）——PFC2D/PFC3D 科研验证与证据管理 Skill，**全系统唯一正式科研对象账本**。

本包按 WorkBuddy skill-creator 框架构建，包含 `SKILL.md`、可执行契约实现、按需加载的参考文档和单元测试。采用标准布局：`SKILL.md` + `scripts/` + `references/` + `assets/`（`tests/` 为验证套件）。跨 Skill 调度归 `pfc-interaction`（大脑），标定计算归 `pfc-calibration-validation`。

## Current status

| 能力 | 状态 |
|---|---|
| 14 类共享科研对象与账本（含 `CalibrationRecord`） | `TESTED`（29/29 契约测试） |
| 状态机、错误码、禁止伪 PASS | `TESTED` |
| RE 6.0 规范契约层（状态分离/证据升级/G1–G6/归属/红线） | `TESTED`（45 项协议层测试；协议层，不等于科研验证） |
| M1–M6 科学模块 | `NOT_IMPLEMENTED` |
| 真实 PFC2D/PFC3D 多轮验证 | `NOT_VERIFIED` |

**版本：6.0.0**（规范体系 6.0，结构承袭 V1.0，与 PFC 生态 6.0 对齐）。全部测试 74/74 通过。

契约测试通过不代表科学验证成立。当前版本不产生 Finding，也不宣称模型验证通过。

## Mandatory specifications

`references/specs/` 下的 11 份文件构成 RE 强制技术规范体系 **6.0**（承袭 V1.0）：总索引 + 九份专项规范 + 独立边界文件。先读 `00_PFC-RE-spec-index.md`，再按任务读取对应专项规范。设计层能力不自动视为已实现；实现状态按 `TESTED / TESTED（契约层/协议层）/ NOT_IMPLEMENTED / NOT_VERIFIED` 如实记录。九份规范是九个强制约束层级，代码以 `scripts/pfc_re/` 契约层为基线，M1–M6 尚未实现。规范关键语义已落成可执行协议层 `scripts/pfc_re/spec_contracts.py`（TESTED，不代表科研验证）。

## Layout

```text
pfc-research-evidence/
|-- SKILL.md                    # 运行时规范
|-- README.md
|-- LICENSE                     # MIT
|-- CHANGELOG.md
|-- scripts/
|   `-- pfc_re/                 # 标准库参考实现
|       |-- contracts.py
|       |-- enums.py
|       |-- errors.py
|       |-- validation.py
|       |-- store.py
|       `-- spec_contracts.py   # RE 6.0 规范契约层（协议层）
|-- references/
|   |-- specs/                       # 11 份强制规范 6.0（00 总索引 + 01–09 + 边界）
|   |   |-- 00_PFC-RE-spec-index.md
|   |   |-- 01_RE-architecture-validation-workflow.md
|   |   |-- 02_RE-shared-objects-data-contract.md
|   |   |-- 03_RE-hypotheses-evidence-requirements.md
|   |   |-- 04_RE-model-run-data-trust.md
|   |   |-- 05_RE-calibration-validation-evidence-review.md
|   |   |-- 06_RE-uncertainty-robustness.md
|   |   |-- 07_RE-evidence-ledger-conclusion.md
|   |   |-- 08_RE-feedback-next-study.md
|   |   |-- 09_RE-quality-acceptance-release-governance.md
|   |   `-- RE_BOUNDARIES.md
|   |-- data_contract.md             # 历史基线；冲突以 specs/ 为准
|   |-- skill_boundaries.md          # 历史基线；正式边界见 RE_BOUNDARIES.md
|   |-- pr_roadmap.md
|   |-- technical_report_v0.2.md
|   |-- pr_re0_audit.md
|   `-- pr_re1_acceptance.md
|-- assets/                     # 预留输出资源目录（当前无需资产）
|-- tests/                      # 开发期测试（未随分发包提供）
|   |-- test_contract.py         # 29 项契约测试
|   `-- test_spec_contracts.py   # 45 项 RE 6.0 协议层测试
```

## Run tests

> 注：`tests/` 属开发期资产，未包含在安装版/分发包内；下列命令仅在持有
> 开发仓库时可用。安装版可用直接功能测试（见 `scripts/pfc_re/` 契约 API）
> 校验，不得把文档中的 74/74 视为安装版可复现的验证结果。

```bash
python -m unittest discover -s tests -v
```

## Install

将整个目录复制到用户级 Skill 目录：

```text
<你的用户目录>/.workbuddy/skills/pfc-research-evidence/
```

安装后需重启会话或按宿主提示使新 Skill 生效。

## License

MIT
