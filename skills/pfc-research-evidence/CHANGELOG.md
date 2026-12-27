# CHANGELOG

## 6.0.0 — 2026-11-28（版本锁定）

- **RE 6.0 升级改造**：按 11 份强制技术规范体系（6.0，承袭 V1.0）重新审查并升级 RE-Skill，与 PFC 生态 6.0（一个大脑 + 四职能）对齐；SKILL 0.3.0 → 6.0.0，后续迭代不递增补丁号，变更只记入本条目。
- **SKILL.md 按六段式架构重写**：Scope / Load authoritative rules（00–09 + B 表格 + 冲突顺序）/ Working procedure / Runtime code and contract layer / Current capability baseline / Non-negotiable truth rules + Known limitations；frontmatter 加英文 description 与 `metadata.short-description`。
- **11 份规范版本标签 V1.0 → 6.0**：标题、`版本` 字段更新，每份首行加"承袭 V1.0"说明；编号 00–09、文件名、交叉引用不变；G1 处置措辞从"V1.1 前"改为"在 RE-02 内统一"。
- **新增 Python 规范契约层** `scripts/pfc_re/spec_contracts.py`：把 6.0 规范关键语义落成可执行协议层——能力状态/验证状态分离与禁止洗白、E0–E4 证据升级守卫、G1–G6 差距登记与受影响结论拦截、14 类对象权威归属与 CV 内容生产/RE 登记分离、六模块职责边界（M3/M4 禁止回迁 CV 算法）、证据准入红线、正式 Run 授权、跨 Skill 请求信封与幂等；`__init__.py` 导出，`__version__` → 6.0.0。
- **新增测试** `tests/test_spec_contracts.py` 45 项；测试总数 29 → **74 全部通过**（源目录与安装目录）。协议层测试通过不等于科研验证成立。
- **诚实边界不变**：契约层/协议层 `TESTED`；G1–G6 关闭与真实 PFC 多轮闭环 `NOT_VERIFIED`；M1–M6 `NOT_IMPLEMENTED`；代码核心（13 对象/状态机/账本）零改动，纯增量契约层。

## 0.3.0 — 2026-11-28

- **建立 RE 强制技术规范体系 V1.0（11 份文件）**：新建 `references/specs/`，含 `00_PFC-RE-spec-index.md`、`01`–`09` 九份专项强制规范与独立 `RE_BOUNDARIES.md`。
- 六模块重新定义：M1 假设与证据需求、M2 模型运行数据验证、M3 标定与独立验证**证据审查**（不再负责参数标定计算）、M4 研究层不确定性与稳健性（不再重复 CV 参数敏感性计算）、M5 证据账本与结论裁定、M6 科研反馈与下一轮建议。
- 边界冻结：`RE_BOUNDARIES.md` 明确 RE×CV / SV / Headless / Interaction 唯一职责矩阵、关键对象归属、十二条证据红线与冲突裁定顺序；CV 生产技术标定结果，RE 登记/审查/裁定。
- 契约差距 G1–G6 在 RE-02 显式登记；九份规范逐份如实标注实现状态（契约层 TESTED / M1–M6 NOT_IMPLEMENTED / 真实 PFC E2E NOT_VERIFIED），不把设计能力写成已实现。
- `SKILL.md` 新增 Mandatory specifications 章节并调整 Operating procedure / Resources；README 同步强制规范段与目录树。
- 代码零变更：29/29 契约测试不变；真实 PFC 多轮科研闭环仍 `NOT_VERIFIED`。

## 0.2.0 — 2026-11-28

- **恢复为独立 Skill（五大架构）**：撤销"并入 pfc-calibration-validation / 由 Interaction Core 承接科研管理"的安排；本 Skill 重新成为全系统唯一正式科研对象账本（运行参数快照、参数调整 CalibrationRecord、实验结果等 13 类对象共享数据契约的承载实现）。
- 架构定位："一个大脑（pfc-interaction，最高统筹地位，唯一调度入口）+ 四个职能"（headless / visualization / research-evidence / calibration-validation）；职能 Skill 之间不得互相委托。
- 边界更新：标定计算与流程（六模块、C1–C8、代理模型）归 `pfc-calibration-validation` 主责；本 Skill 保留判据定义、独立验证证据复核、结果裁定与 CalibrationRecord 登记与版本管理。
- `SKILL.md`：description 重写、恢复声明、Hard boundaries 表加入大脑与 CV 行；`references/skill_boundaries.md` 重写为五大架构版。
- 代码无变更：契约实现与测试保持 v0.1.0 状态（29/29 TESTED）；M1–M6 上层流程仍 `NOT_IMPLEMENTED`，真实 PFC 端到端仍 `NOT_VERIFIED`。

## 0.1.0 — 2026-11-27

- 按 WorkBuddy skill-creator 框架初始化并重构为独立 Skill `pfc-research-evidence`。
- 新增 `SKILL.md`：运行时规范、触发场景、硬边界、能力状态、操作流程与资源索引。
- 内置 `scripts/pfc_re/` 参考实现：13 类科研对象、状态机、错误码、内容哈希、版本历史、幂等账本、审计日志、JSON 持久化、迁移入口。
- 内置 `references/`：数据契约、职责边界、PR 路线图、V0.2 技术报告、PR-RE-0/1 证据。
- 内置 `tests/test_contract.py`：29 项单元测试全部通过。
- 诚实基线：M1–M6 为 `NOT_IMPLEMENTED`，真实 PFC 端到端为 `NOT_VERIFIED`。
