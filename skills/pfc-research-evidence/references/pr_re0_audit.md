# PR-RE-0 — 现有能力审计与边界冻结

**日期：** 2026-11-27
**范围：** 代码级审计 pfc-headless、pfc-scientific-visualization、pfc-interaction；产出 RE-Skill 能力矩阵、重叠裁定与接口边界。
**方法：** 读取源码、Schema、能力矩阵与已有验收报告；以代码实际字段为准，不采信仅文档声明。历史真实 PFC 记录仅作引用，不在本 PR 重新宣称验证通过。
**状态：** TESTED（文档级审计完成）；不涉及真实 PFC 执行，故不标 REAL_ENV_VERIFIED。

---

## 1. 能力矩阵

状态缩写：`IMPLEMENTED` 已实现 / `TESTED` 自动化测试通过 / `REAL_ENV_VERIFIED` 真实环境验证 / `NOT_VERIFIED` 未验证 / `NOT_IMPLEMENTED` 未实现。

| 能力 | 现状 | 证据位置 | 对 RE-Skill 的含义 |
|---|---|---|---|
| PFC Console 执行、任务状态、失败任务留痕 | REAL_ENV_VERIFIED（历史记录） | `pfc-headless/scripts/pfc_headless/`，`acceptance/`；历史测试记录见交互 Skill 记忆 | RE 只读 Run 状态，不执行 |
| Run Manifest 与输出文件清单 | IMPLEMENTED / TESTED | `scripts/pfc_headless/contracts.py`（含 `validation_status`）、`tests/test_headless_contracts.py` | 可作为 Run/Dataset 证据源 |
| Manifest 含 PFC 版本 | IMPLEMENTED | Manifest `pfc_version`，脚本元数据 `pfc_version/pfc_app/pfc_mode` | 满足报告 §6.3 部分要求 |
| Manifest 含模型版本 ID、参数快照、随机种子、运行环境、文件哈希 | NOT_IMPLEMENTED（Manifest 层） | `MANIFEST_SCHEMA` 键为 task_id/status/started_at/ended_at/duration_seconds/pfc_version/runtime_mode/script_path/output_files/exit_reason/error；未见 `model_version_id`/`parameter_snapshot`/`seed`/`environment`/`content_hash`。`tests/test_project_simulation_contract.py` 有 `parameter_snapshot`，但不在 Run Manifest 中，`scripts/standardize/converter.py` 会用 `validation_status: PASS` 补字段 | RE 必须通过 Experiment/ModelVersion 对象补齐追溯，不得假设 Manifest 已具备 |
| 数据采集事件、质量标记、来源链 | IMPLEMENTED | `DataEmittedEvent.quality_flags`、`data_provenance.py` 哈希链、`provenance.jsonl` | RE M2 数据验证应消费 `quality_flags`，不重复实现采集 |
| 模型结构/数值质量检查 | NOT_IMPLEMENTED（Headless 侧） | `CAPABILITY_MATRIX.md` 明示 model-level `NOT_COVERED`，未验证清单含数值稳定性 | RE M2 主责，需外部模型证据 |
| 18 类分析函数、6 类物理量指标 | IMPLEMENTED | `pfc-scientific-visualization/scripts/`；README/CAPABILITY_MATRIX | RE M3/M4 消费指标 |
| Analysis 稳定 ID、输入 Dataset 引用、算法版本 | NOT_IMPLEMENTED | 全仓 grep `analysis_id`/`dataset_ref`/`algorithm_version` 无匹配；`analysis_result.json` 只有 generated_at/source_file/analysis_type/status/outputs | RE 契约层（PR-RE-1）补上，Viz 后续适配 |
| 实验参考数据 Schema、标定/不确定性模块 | NOT_IMPLEMENTED | Viz `schema/` 无对应文件 | RE M3/M4 主责 |
| Interaction M1–M6 六模块执行与质量闸门 | IMPLEMENTED / TESTED | `modules/v40_design.py`、`v40_modeling_full.py`、`v40_runner_full.py`、`v40_analysis_full.py`、`core/dispatcher.py` | Interaction 负责编排，不接管 RE 结论 |
| Interaction 分层诊断（observed/executed/verified）与证据引用 | IMPLEMENTED | `modules/v40_analysis_full.py::m5_full_run`，`evidence_refs`，拒绝 `agent_` 前缀作为 confirmed 证据；`core/gates.py` 阶段/物理闸门 | 属诊断与闸门，不是证据账本、Finding 状态机或标定判定 |
| Interaction 审批账本与多轮协商 | IMPLEMENTED | `core/gates.py::ApprovalLedger`、`DecisionItem.question_set/answers` | RE 建议经 Interaction 走审批，不得伪造批准 |
| 证据等级/反证/冲突/Finding 状态机 | NOT_IMPLEMENTED（Interaction 侧） | `core/` 只有诊断分层与 gate，无 Finding/Evidence 对象 | RE M5 主责 |

---

## 2. 重叠裁定（冻结边界）

| 重叠区域 | 现有实现 | 裁定 | RE-Skill 侧动作 |
|---|---|---|---|
| Run/Dataset 追溯 | Headless Manifest + provenance.jsonl | Headless 继续主责生产；RE 只读消费 | 用 `Run`/`Dataset` 对象包装，不重做采集 |
| 数据质量标记 | Headless `quality_flags` + 标准化校验 | Headless 主责生成；RE 判定其对结论的影响 | M2 报告“数据验证”结论，不重复清洗 |
| 指标计算 | Visualization 18 类分析 | Viz 主责计算；RE 不实现绘图/统计引擎 | M3 读取指标做实验对比，M4 做试验设计与解释 |
| 诊断分层 | Interaction M5 | Interaction 保留诊断与 gate，不生成科研结论 | RE M2 输出 Verification Report；M5 输出 Finding/Evidence |
| 下一轮实验 | Interaction M6 质量闸门 | Interaction 负责用户确认与调度 | RE M6 只产出带判据的建议，不直接调用 Headless |

**非目标冻结（PR-RE-0 结论）：** RE-Skill 不启动 PFC、不管理任务生命周期、不重做通用清洗/绘图、不取代 Interaction 编排、不在无判据/无来源时宣称 PASS、不覆盖历史模型参数版本。

---

## 3. 技术报告 §13 待决策事项 — 审计后结论

| # | 问题 | 结论 | 状态 |
|---|---|---|---|
| 1 | Interaction M5/M6 哪些代码属于诊断、哪些已实现证据判断？ | `v40_analysis_full.py` 的 M5 为规则式分层诊断、M6 为 CSV 指标计算+质量闸门；`core/gates.py` 有证据存在性检查。均不构成证据账本、反证管理或 Finding 状态机 | 已裁定 |
| 2 | Headless Manifest 是否含模型版本、参数快照、PFC 版本、环境、采集配置、哈希？ | 只含 PFC 版本与输出文件清单；模型版本/参数快照/种子/环境/哈希缺位。RE 通过 `ModelVersion`/`Run`/`Dataset` 对象补齐 | 已裁定（缺位为事实，补齐方案已定） |
| 3 | Visualization Analysis 是否有稳定 ID、Dataset 引用、算法版本？ | 无。PR-RE-1 在契约层提供 `Analysis` 对象字段；Viz 适配不在本次 PR 范围 | 已裁定 |
| 4 | 实验参考数据统一 Schema？ | 当前不存在；PR-RE-3 定义 `ReferenceData`（复用 `Evidence.source_type=REFERENCE` + `FileRef` + 单位口径） | 设计已定，待实现 |
| 5 | 标定算法由 RE 调度还是新增模块？ | 第一阶段不新增独立优化器：Viz 提供指标，RE 负责对比、误差评价、判据与记录 | 已裁定 |
| 6 | 存储方案？ | PR-RE-1 提供 stdlib JSON 文件参考实现（`ResearchLedger`），不锁死持久化方案；并发/多用户后续再评估 SQLite | 阶段裁定 |
| 7 | 哪些动作必须人工审批？ | 修改模型参数、覆盖文件、启动高成本批量计算、删除/重写历史证据、变更已冻结判据，均须经 Interaction `ApprovalLedger`；RE 建议需标 `human_approval_required=True` | 已裁定 |
| 8 | 证据等级全局还是项目配置？ | 契约层采用版本化全局 E0–E4（`schema_version` 冻结定义）；项目可在 metadata 附加细则但不得静默改等级语义 | 已裁定 |
| 9 | 是否支持文献/实验报告外部引用？ | `Evidence.source_type=REFERENCE/COUNTER` + `source_ref`/`location` 已预留；完整文献元数据留待后续 PR | 部分裁定 |
| 10 | 第一阶段真实 E2E 案例？ | 优先单轴压缩（历史案例成熟、可复用数据）；真实新 PFC 多轮闭环为 PR-RE-7 条件项，当前未验证 | 已裁定，未验证 |
| 11–13 | 报告实际列 10 项；无第 11–13 项 | — | — |

---

## 4. 风险与未关闭项

- Headless Manifest 缺模型版本/参数快照/种子/哈希，导致 Run→ModelVersion 追溯需靠 RE 契约补齐；若上游无法提供，相关 Finding 必须标 `UNKNOWN`/`NOT_VERIFIED`。
- Visualization 无稳定 Analysis ID/输入引用/算法版本，RE 消费其输出时需先包装为契约对象；包装过程必须记录来源文件与哈希。
- Interaction 的 `evidence_refs` 是 artifact/task ID，语义不同于 RE 的 `Evidence` 对象；两者转换需在 PR-RE-5 明确定义，不能混用。
- 本次审计未连接真实 bridge/PFC；对真实环境能力的判断沿用历史记录，未重新验证。

---

## 5. 验收结论

- **通过**：完成三个 Skill 的代码级审计，每项能力给出状态与证据路径；冻结职责边界与非目标；报告 §13 的 10 项待决策事项均给出基于代码的结论或阶段裁定。
- **不宣称**：未做真实 PFC 执行，故本 PR 不标 `REAL_ENV_VERIFIED`；未执行《PFC 科研助手目标总体规划》的第一步/第三步（用户 2026-11-27 明确暂不做）。
