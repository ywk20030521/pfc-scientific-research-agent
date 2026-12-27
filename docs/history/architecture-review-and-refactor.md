# PFC 科研代理架构审核与等价整理

## 范围与结论

核对了 [GitHub 默认分支 d00e9ec](https://github.com/ywk20030521/pfc-scientific-research-agent/tree/d00e9ec) 和 [当前分支 b10b2fe](https://github.com/ywk20030521/pfc-scientific-research-agent/tree/b10b2fe)。两者各有独立提交。本次改动在本地 `fix/workflow-integrity-legacy-key` 上完成，保留开始时已有的 13 个已修改文件。下文行号按整理后工作区，模块名可用于跨版本定位。未切换分支或改写远端。

本地基线 703 个跟踪文件，306 个 Python 文件。对 233 个测试目录外的 Python 文件做 AST 扫描、同内容文件比对和导入引用检查，人工追踪关键入口及失败分支。扫描涵盖示例，静态无引用不能排除外部导入。五个技能各有独立部署边界，适合在同一边界内合并重复实现。最大的流程风险集中在回执分类、验证与状态提交之间，以及并发写账。

## 问题清单

P1 影响正常流程或记录一致性，P2 取决于异常输入、入口或部署方式，P3 主要影响维护。下表均为**保留的现有行为**。改变这些行为需要单独确定兼容约定。默认分支和当前分支的已提交网关、工作流核心、状态机及下列 HL、SV 主入口代码相同。故障注入在本地工作区执行。

| 优先级 | 位置与证据 | 影响范围与验证要点 |
|---|---|---|
| P1 | `scripts/pfc_gateway.py` 1348、1544、2442、2638 和 `runtime.py` 1050、1250。准备与仅规划允许 `AGENT_ACTION_REQUIRED`、`READY_FOR_USER_SELECTION`，但通用收尾将其记成 `PARTIAL`，外层状态变成 `UNKNOWN`。 | 以自带 Mock_Experiment 生成图表计划，再用该状态和模拟准备结果分别调用正式操作包装器。两组的下一次普通操作均被 `WORKFLOW_RECONCILIATION_REQUIRED` 拦截。现有对账仅支持放弃或标为失败。应分别验收准备后执行、规划后确认、真正中断后对账，保留中断保护。 |
| P1 | `scripts/pfc_plugin/verification_service.py` 212、249、372–396。对象绑定、验证断言、转换提交分多次写盘。用现有夹具模拟交付校验通过，在最终提交注入版本冲突。 | 阶段仍为 `SIMULATION_READY`，记录版本从 11 变为 16，新增 simulation_run、dataset、artifact_manifest，已有 run_status 和 data_verification 断言。需验证每个写入点中断后的可恢复性、重试幂等性、回执与对象版本的一致性。 |
| P1 | `scripts/pfc_plugin/decision_ledger.py` 134–159。读、改、替换和绑定没有覆盖整个操作的账本锁或版本比较。用两个从相同初始快照出发的写入者顺序模拟交错，两个 propose 都返回 PASS，最终仅保留后一条。 | 并发对话可能覆盖决策，绑定失败后的回滚还可能覆盖其他写入。应验证两个不同决策均保留或一方得到明确冲突，再验证绑定失败时的恢复。单文件原子替换只保证一次替换完整。 |
| P1 | `scripts/pfc_gateway.py` 940–981 的子进程状态分支。模拟退出码 1、标准输出含 status=PASS，返回值同时出现 PASS 和 returncode=1。退出码 0 且非 JSON 时还会推断 PASS。 | 依赖脚本结果判定成败的网关入口可能误报。应覆盖退出码、有效或无效 JSON、缺失状态以及标准错误之间的组合，明确优先顺序。 |
| P2 | `scripts/plugin_workflow.py` 67–68 直接走 `WorkflowStore.advance`，网关 `workflow_advance` 另做决策、待处理回执、恢复许可及验证器检查。现有夹具绑定三个必需对象后，底层可进入 RESEARCH_PLANNING，回执 validators 为空。 | CLI 与网关的阶段判定范围不同。区分底层维护入口与正式流程，逐项比较同一记录的两种调用结果。阶段变化本身不授予执行权限。 |
| P2 | `transition_validators.py` 231、296。模拟未注册 ID，返回 NOT_IMPLEMENTED，failed() 返回空列表。当前状态机声明的 7 个 ID 均已有注册。技术验证服务另有 4 条硬编码 ID 和版本。 | 新增或拼错配置时可能漏报。验收配置 ID、版本、注册表和实际执行回执一一匹配。不要给未经执行的验证器自动填 PASS。 |
| P2 | `verification_service.py` 422–452、529–535。分析读取既有数据报告后再次绑定 dataset，随后辅助函数重复绑定同一对象。证据摘要只遍历所提供的 objects，空映射没有缺失项。此项为静态发现。 | 检查换源重验、旧断言失效、证据对象为空或缺项及类型不符。尚未验证空摘要能通过整条交付链。 |
| P2 | `scripts/cv_calibrate.py` 39–78。向 identifiability_report 传空字典，得到 IDENTIFIABLE_IN_SURROGATE_DOMAIN。命令行两个 mode 均调用同一反演流程。 | 数据不完整时存在过度解释风险。验证缺失通道、自由度未知、逆解不唯一以及两个模式的兼容语义。当前 calibration_status 仍为 NOT_VERIFIED。 |
| P2 | `plugin.json`、WorkBuddy 描述和版本矩阵为 1.5.0，默认分支 plugin.json 为 1.4.1。当前 manifest.yaml、plugin.yaml、pyproject.toml 为 1.2.6，uv.lock 的项目条目为 1.0.0。 | 不同安装工具可能显示不同版本。现有 release 元数据测试只比较部分来源。应区分插件发行版、Python 项目版本和协议版本，再决定哪些必须同步。未改版本和锁文件。 |
| P3 | `runtime.py` 1007、1072、1234 对审计追加或归档失败采用尽力处理。验证服务 97、519 在每次验证时插入技能路径。 | 主记录可已提交而审计日志不完整。验证磁盘写失败后的状态、归档重扫及长会话路径增长。另需关注 Gateway 单文件 3051 行，协议、路由、门禁和结果处理集中。 |

## 目录、职责与调用关系

| 目录或文件 | 职责与依赖 |
|---|---|
| plugin.json、manifest.yaml、plugin.yaml、mcp.json、capabilities.json、version_matrix.json、deployment_profiles.json | 描述宿主接入、入口、五项能力、版本和部署方式。安装脚本及 scripts 下的安装、探测和兼容性工具消费这些信息。 |
| hooks、host_adapters、agents、.agents、.workbuddy-plugin、ai.workbuddy | 宿主事件、提问、范围识别、停止检查与适配。prompt_gate、stop_guard 和网关共用 stage_policy，后者读取 hooks/decision_gates.json 并使用 readiness。 |
| scripts、scripts/pfc_plugin | 网关、CLI 和技能适配。WorkflowStore 管阶段与对象，DecisionLedgerStore 管用户决策，OperationReceiptStore 管操作回执，VerificationService 核验产物。workflow_integrity 负责记录完整性，provenance 负责运行来源分类。 |
| workflow、policies、profile、context、knowledge、tools、assets | 状态机、流程说明、策略、研究背景、工具说明和资源。实际转移边及必需对象来自 workflow/state_machine.json。 |
| skills/pfc-interaction | 研究问题、交互卡片和决策。StateStore 区分交互、任务和模块状态。 |
| skills/pfc-headless | Project、建模编译、授权分派、运行时连接、采集、标准化、交付。依赖外部 Itasca MCP、Bridge 和有许可的 PFC Console。 |
| skills/pfc-calibration-validation | 代理模型、反演、敏感性、基准和标定闭环。离线反演可使用 PFC300，交付审查依赖 HL 数据和 SV 分析。 |
| skills/pfc-scientific-visualization | 标准数据契约、分析、图表计划、Viewer、出版图与打包。读取 HL 交付，在另一目录产生分析结果。 |
| skills/pfc-research-evidence | ResearchLedger、证据契约、来源和有效性。登记依赖交付、分析和 CV 结果。 |
| tests、skills/*/tests、evaluation、acceptance、verification、docs、.github | 自动测试、行为场景、验收记录、随包验证资料、文档及 CI。build、dist 为本地产物，.pfc_workflow 为本地运行状态。 |

### 实际调用链

1. `start_gateway.py → runtime_python.select_runtime_python → pfc_gateway.main → _handle → Gateway.call_tool`。先校验参数，再分派处理器，最后由 invocation_envelope 包装结果。部分能力通过 _run_script 调用独立进程。
2. `research_route / workflow_resume → stage_policy → workflow_decide → DecisionLedgerStore`。提问与用户确认分开记录。workflow_advance 检查阶段计划、未决回执和验证器，再由 commit_transition 在锁内检查版本、幂等键、对象和断言，写入状态与转换回执。
3. `hl_prepare_run / hl_execute_run / hl_finalize_run → _run_formal_operation → hl_gateway_adapter → execution_dispatch → ControlledExecutionService.dispatch`。准备、执行、终结分别处理。执行适配器经 Itasca MCP 与外部运行时交互，终结后由 verify_run_data 核验交付和来源。
4. `sv_analyze → run_pipeline → verify_analysis`，仅规划时跳过后验验证。`cv_inspect` 审查交付与分析，`cv_calibrate → run_level2_inversion` 是独立数值反演路径。`re_register → ResearchLedger → verify_evidence` 登记技术证据。最终交付由 finalize_delivery 构建，verify_report_scope 检查范围决策和清单。
5. `workflow_status / workflow_resume → pending → workflow_reconcile`。STARTED、PARTIAL、EXECUTED_UNRECORDED 需处理，损坏记录显示 UNTRUSTED。正常成功回执归档，对账关闭为 FAIL。异常路径与正常的下一步建议分开处理。

正常阶段为 `PROJECT_READY → RESEARCH_PLANNING → CALIBRATION_READY → SIMULATION_READY → DATA_READY → ANALYSIS_READY → EVIDENCE_REVIEW → REPORT_READY`。BLOCKED、FAILED、INTERRUPTED 可进入 RECOVERY_REQUIRED 或取消。恢复到 SIMULATION_READY 时网关另查恢复决策。SAFETY_STOPPED 仅允许取消，REPORT_READY 与 CANCELLED 无出边。技术通过不构成科研验证。

## 已合并项与影响范围

| 合并项 | 实现位置及保持的约定 |
|---|---|
| 正常阶段次序与下一步 | runtime.TECHNICAL_STATES 提供技术阶段，stage_policy 派生顺序和相邻状态。verification_service 原导入名可用。异常边仍由 JSON 配置定义。 |
| 两类回执对象快照 | runtime.receipt_input_objects 供网关正式操作和 WorkflowStore 转换使用，保留顺序以及 type、object_ref、version、content_hash。 |
| 三处待处理状态判定 | OperationReceiptStore 的 finish、pending、reconcile 使用同一个不可变集合，保留已有归档和对账语义。 |
| 决策账本原子写入 | 复用工作区已有的 runtime.atomic_write_json，沿用临时文件、UTF-8、换行、替换与绑定失败回滚。 |
| 三份并查集 | 新增技能内部 pfc_calibration/_grouping.py。元数据构建、近重复审计、反演聚类共用 UnionFind，各自保留距离定义、阈值、排序和编号。 |
| CV 抽样、元数据位置和文件摘要 | 两个基准委托 train_surrogate_v2.benchmark_targets，保留 BO 上限 8、Pareto 上限 6。四份相同的文件摘要函数改用 train_pfc300_surrogate._sha256。清理相关模块未用导入。 |
| SV 写入与摘要 | run_pipeline 与 finalize_acceptance 复用 packaging.experiment_output 的严格 JSON 写入，流水线使用 standard_contract.sha256_file。保持原内部调用名、格式和异常行为。 |

CHANGELOG 和 build_manifest 已同步。分发内容从 594 到 595 个文件，新增项为技能内的并查集模块。没有新增外部依赖、命令、参数、工作流状态或科研判据。开始时已存在的宿主钩子、凭据、问答及部分 CV 等改动未计入本次成果。

## 其余冗余与保留理由

- **依赖**。pyproject.toml 的直接依赖为 NumPy、psutil、PyYAML，各一项。uv.lock 的 NumPy 2.4.6 与 2.5.5 分别匹配 Python 低于 3.12 和至少 3.12 的互斥条件。CI、release 和 CONTRIBUTING 重复声明最低版本，存在维护漂移，当前约束相符。openpyxl、dill 用于独立提取脚本，SHAP 为可选解释依赖，itasca 属于引擎环境。
- **类与文件**。没有发现可整类替换的同构生产类。交互 StateStore、运行时 RuntimeStateMachine、项目 WorkflowStore、决策账本、标定 ClosureLedger 和 ResearchLedger 的粒度、写入者及存储约定不同。HL 与 SV 的 schema/layers.py 部分相同，两个 run_tests.py 内容相同，独立安装时都需要本地入口。参考案例 capture_case.py 与示例 schema 是历史快照。
- **函数与配置**。独立运行的采集脚本、钩子和构建器保留各自的文件函数。部分摘要带 sha256 前缀，部分为纯十六进制，另有缓存实现。两种基准的特征键保留各自的 FEATURES，基准取 10 位而 bo.py 内部取 12 位。acceptance 与 verification 的 generic_host_smoke.json 是源记录和分发记录。图标、许可证及各宿主描述文件保留原路径。
- **静态无引用候选**。CV inverse._clip_to_domain、HL capture_case._bond_model_requested、standardize/converter 的 _append_flat 和 _wall_force_from_index、runtime.TERMINAL_OR_EXCEPTION_STATES、RuntimeBootstrapAdapter 在仓库 Python 内未找到直接消费点。后者所在模块的其他函数有测试。hl_gateway_adapter.record_interrupt、arm_capture.hashlib、performance_baseline.hashlib 等为未用导入候选。未删除可能被动态加载或外部调用的符号。

## 验证记录

Windows，Python 3.15.2，NumPy 2.5.5，psutil 7.2.2，PyYAML 6.0.4。使用临时副本，未覆盖已有分发目录。

| 快照 | 根测试 | Headless | Research Evidence | 合计 | 清单校验 |
|---|---:|---:|---:|---:|---|
| 默认分支 d00e9ec | 337 | 38 | 3 | 378 | 通过，562 文件 |
| 本地整理前，含既有改动 | 426 | 38 | 3 | 467 | 通过，594 文件 |
| 本地整理后 | 430 | 38 | 3 | 471 | 通过，595 文件 |

三组部署审计和行为场景结构检查均通过。未修改的 b10b2fe 存档另做了清单校验，594 个文件通过。本地整理前后均完成构建和 --verify-output。新增测试覆盖正常阶段与异常边区分、PARTIAL 对账、数值排序及两种抽样上限、近重复的传递性，并补强现有回执字段断言。

额外对比 PFC300 全量元数据、core5/full10 分组、两个基准在 0 至 300 个样本下的目标列表、特征键和六组聚类输入，前后序列化摘要均为 `6e2bad469a2cf482f856dbb71422a48fc2e8db64379519dccc3668d3b89a6f34`。SV 示例仅规划运行成功，验证两个入口的 --help、中文 JSON 字节、NaN 拒绝和文件摘要。故障注入结果见问题清单，未将风险行为固定成必须通过的回归断言。

可在仓库根目录使用已装依赖的解释器复核。构建命令的输出路径应使用新的空闲目录，脚本会重建该目录。

```text
python -m unittest discover -s tests
python -m unittest discover -s skills/pfc-headless/tests
python -m unittest discover -s skills/pfc-research-evidence/tests
python scripts/deployment_audit.py
python scripts/behavior_eval.py validate-suite
python scripts/build_package.py --check-manifest
python scripts/build_package.py --output build/review-package
python scripts/build_package.py --verify-output build/review-package
git diff --check
```

未执行真实 PFC、Bridge、宿主安装、浏览器交互或 CI 的 Linux 和 Python 3.11/3.12 矩阵。行为场景检查仅验证场景契约。科研状态保持 NOT_VERIFIED。
