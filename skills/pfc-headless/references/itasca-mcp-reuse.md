# itasca-mcp 可复用能力与 HL 架构边界

本文基于上游仓库 `https://github.com/yusong652/itasca-mcp`（main，0.12.0，提交 `feec9dcd`）及其子模块 `itasca-mcp-bridge`（0.6.20），以及本机实测握手结果整理。命名纪律：正文与代码一律使用正式工程标识，不使用生物学比喻专有名词。

## 1. 上游已提供的功能与接口

### 1.1 MCP 工具面（最新 0.12.0，共 7 个工具）

| 工具名 | 参数（粗体为必填） | 能力 | 备注 |
|---|---|---|---|
| `itasca_browse_doc` | **`software`**, **`source`**, `path`, `version` | 按路径浏览文档树（`source` ∈ `commands` / `python_api` / `fish` / `reference`） | 只读（带 `readOnlyHint`）；不需要引擎运行；`version` 默认 9.0 |
| `itasca_query_doc` | **`software`**, **`query`**, `source`, `version`, `limit` | 关键词检索四棵文档树（BM25 + 排序融合），返回可交给 `browse_doc` 的 `path` | 只读；可离线运行 |
| `itasca_execute_task` | **`entry_script`**, **`description`** | 提交后台异步 Python 任务，立即返回 `task_id` | 任务状态 `pending` 为提交成功；引擎内串行队列执行 |
| `itasca_check_task_status` | **`task_id`**, `skip_newest`, `limit`, `filter`, `wait_seconds` | 查询任务状态与分页/过滤后的输出；`wait_seconds` 经 MCP 层 SSE 门铃长等待 | 只读；返回 `task_status` / `output` / `pagination` / `error` |
| `itasca_interrupt_task` | **`task_id`** | 请求中断 pending/running 任务 | 不等待停止完成，需再查状态；引擎模型状态保留 |
| `itasca_list_tasks` | `skip_newest`, `limit` | 列出 bridge 跟踪的历史任务（最新提交在前） | 只读；持久化于引擎工作目录 `tasks.json`，GUI 重启后可恢复 `task_id` |
| `itasca_execute_code` | **`code`**, `timeout`（1–600s，默认 10s） | 在主线程执行同步 Python 片段；长任务运行期间可在 cycle 间隙并发插入执行（Live REPL） | 与运行任务共享 `__main__` 命名空间 |

旧版文档工具面（0.8.x，10 个工具）：`itasca_browse_commands`、`itasca_browse_reference`、`itasca_browse_python_api`、`itasca_query_command`、`itasca_query_python_api` 加 5 个执行工具。0.11.0 起合并为 `itasca_browse_doc` / `itasca_query_doc`。本插件 `itasca_mcp_execution.py` 对两套工具名均识别（`CAPABILITY_BY_TOOL`），对未知工具保持 default-deny（不可经 `_call_tool` 调用）。

### 1.2 Bridge 原生 HTTP + SSE 协议（引擎内运行，`itasca-mcp-bridge`）

上游 MCP 服务端本身只是这些 HTTP 端点的薄封装（`src/itasca_mcp/bridge/client.py` + `tools/*.py`）。bridge 使用纯标准库 `http.server` 实现，无第三方依赖：

| HTTP 端点 | 请求字段（bridge 原生字段名） | 响应信封要点 |
|---|---|---|
| `GET /health` | 无 | `{"status":"success","version":"0.6.20","runtime_mode":"console"\|"gui"}` |
| `POST /execute_task` | `script_path`（注意不是 `entry_script`）、`description`、`task_id`（0.6.20 起可选，客户端可指定）、`source` | 成功 `status="pending"`，`data.task_id` 返回最终任务 ID |
| `POST /check_task_status` | `task_id`、`skip_newest`、`limit`、`filter_text`（注意不是 `filter`） | 顶层 `status` 直接是任务状态（`pending`/`running`/`completed`/`interrupted`/`failed`/`not_found`），`data` 含 `output`/`pagination`/`error` |
| `POST /execute_code` | `code`、`timeout_ms` | `status="success"`，`data.output` 为捕获的 stdout + 命令输出 |
| `POST /interrupt_task` | `task_id` | `status="success"` 表示中断信号已发出 |
| `POST /list_tasks` | `offset`、`limit`（注意不是 `skip_newest`） | `data` 为任务数组，`pagination.total_count` |
| `POST /console_history` | `limit` | `data.entries`（用户在 GUI IPython / 命令窗口的输入与视图事件）、`cursor`、`state.unsaved`（未保存文件）、`state` 对话框状态。**带消费游标，读一次即前进；Console 阻塞泵模式下不可用（返回 `console_history_unavailable`）** |
| `GET /events` | SSE 长连接 | 推送 `task_status_changed` 门铃事件（上游 MCP 层用于 `wait_seconds` 唤醒） |

上游 bridge 已内置的关键能力（**HL 不应重复实现**）：

1. **任务队列与持久化**：同一引擎上多个任务按提交顺序排队执行（`pending` → `running`）；`tasks.json` 落盘并在重启后加载，未完成重启后标为失败而非假装仍在运行；0.6.20 起 `task_id` 由 bridge 分配或校验客户端指定 ID，**重复 `task_id` 拒绝并保留原任务记录**（防重投）；`start_time` 从脚本真正开始执行计时（0.6.20 起，避免排队时间虚增 `elapsed_time`）。
2. **命令归一化与可中断性**：`itasca.command("""多行...""")` 自动拆成逐条引擎调用，保证批处理中途可中断、bridge 保持响应；FISH 定义块（`fish define`/`fish operator`/`define` 到独立 `end`）识别为一个整体，未闭合直接报错；`program call '<file>'` 由 bridge 内联逐条执行（输出逐条进任务日志，脚本保持可中断）。识别规则依赖 **`import itasca` 原名调用 `itasca.command`**，不得经中间变量重绑定。
3. **命令输出捕获**：`itasca.command` 的表格/摘要输出与 Python `print` 按真实顺序交错写入任务日志。
4. **中断机制**：引擎侧信号中断 + 超时双层终止流（见 `signals/interrupt.py`、`execution/termination.py`），中断后引擎状态保留可继续检查或续跑。
5. **版本兼容约束（实测代码确认）**：
   - bridge **0.6.19+ / itasca-mcp 0.11.10+**：响应中**移除了 `result` 字段**，也不再从 `__main__` 删除 `result` 变量；返回值必须靠 `print(...)` 输出读取。本插件 `PROBE_CODE` 与 `_read_text_snapshot` 均使用 `print`，已兼容。
   - bridge **0.6.20+ / itasca-mcp 0.12.0+**：`execute_task` 可由 bridge 分配 `task_id`；`itasca-mcp 0.11.8` 客户端自行生成 `task_id`（对新旧 bridge 都兼容提交）。本插件默认不锁版本（最新版），由上游 server 处理该差异。
   - 工具指纹：0.11.10 与 0.12.0 的 `tools/list` `inputSchema` 指纹相同（实测均为 `sha256:cec11892...`），`itasca_browse_doc` 必填 `software`/`source`，`itasca_query_doc` 必填 `software`/`query`。

### 1.3 无界面启动方式（上游 Cookbook `docs/cookbook/headless.md`）

- 控制台可执行文件（如 `pfc3d9_console.exe`）配两行数据文件或 `--run` 引导脚本：
  `import itasca_mcp_bridge` / `itasca_mcp_bridge.start(mode="console")`（console 模式阻塞主线程驱动任务泵，不自启 IPython 控制台捕获）。
- `start()` 默认 `auto_upgrade=True`（best-effort 联网升级，失败回退已装版本；环境变量 `ITASCA_MCP_BRIDGE_AUTO_UPGRADE=0` 可关闭），`mode="console"` 阻塞运行。
- 控制台模式不渲染图表（`plot export` 不产文件），出图由 SV 用离线数据绘制，HL 不负责绘图。

## 2. 可复用能力映射与避免重复实现结论

| 能力域 | itasca-mcp / bridge 已有能力 | HL 原实现 / 问题 | 调整后的复用方式 |
|---|---|---|---|
| 上游 MCP 启动与版本 | `uvx itasca-mcp`（上游最新版）；`--bridge-port` / `--bridge-url` 路由 | 默认硬编码 `itasca-mcp@0.11.8`；`version_matrix.json` 上限卡死 `<0.12.0`；`validate_contract` 未冻结指纹即拒 | **不锁死版本**：默认 `["uvx", "itasca-mcp"]`（offline 时 `uvx --offline itasca-mcp`）；保留 `PFC_ITASCA_MCP_COMMAND` 覆盖；删除 `maximum_exclusive` 并纳入 `0.12.0`；校验改为双模式：已知固定版本走精确冻结指纹，未锁版本/新版走能力契约（5 执行工具 + 文档工具族必需、必填参数兼容、未知工具可共存但 `_call_tool` 仍禁调） |
| Bridge 启动与升级 | `itasca_mcp_bridge.start(mode="console", auto_upgrade=True)` | 3 处启动片段硬编码 `auto_upgrade=False` | 改为 `auto_upgrade=True`（跟随上游默认自升级，运维可用 `ITASCA_MCP_BRIDGE_AUTO_UPGRADE=0` 显式退出），不改自研引擎身份/端口分配治理 |
| 任务提交 | MCP `itasca_execute_task`（上游封装，0.12 由 bridge 分配 ID）/ bridge `POST /execute_task`（支持客户端 `task_id`、0.6.20 防重） | 网关提交每次新起 `uvx` 子进程（低频可接受） | 提交仍走官方 `itasca_execute_task`（保留上游参数校验与 `_context`）；`BridgeHttpClient.execute_task` 支持可选客户端 `task_id`，仅在 bridge >= 0.6.20（`supports_client_task_id`）时才可用其防重语义 |
| 状态轮询与证据 | bridge `POST /check_task_status`（原生分页/过滤）与 MCP `itasca_check_task_status`（带 SSE 等待） | `hl_run_status` 每次起新 `uvx` 进程做状态查询，开销大 | HL `BridgeHttpClient`（纯标准库 `urllib`、禁代理）优先直连 bridge HTTP，返回归一化为上游 MCP 业务载荷（`ok: True` + `data.task_status`），`record_status`/`validate_evidence` 完全复用不改；bridge 连接失败回退到本次命令内共享的单个 MCP stdio 会话；证据额外记录 `transport` 字段便于审计 |
| 实时探针（L0–L3 判级输入） | `itasca_execute_code` / `POST /execute_code` 在 cycle 间隙主线程执行只读代码 | 判级函数在 `runtime_monitor`，但探针拼装散落在网关适配器且只走 `uvx` stdio | 统一收口到 HL `runtime_monitor.probe_and_classify_live`：bridge HTTP 直连优先、MCP stdio 回退；解析 `PFC_RUNTIME_SNAPSHOT` 后由 HL `classify` 判级；**只分类不自动刹车**，刹车仍走独立授权 `hl_interrupt_run` |
| 命令拆分、FISH 块、`program call` 内联执行、命令日志捕获 | bridge `command_splitter.py`、`program_call.py`、`command_log.py` | HL 入口脚本生成逐条 `itasca.command` 调用与自研采集回调 | 不另造命令拆分器或任务执行器；HL 脚本生成遵守上游书写规则（`import itasca` 原名调用、`fish define ... end` 整块单字符串、`program call` 交由 bridge 内联处理），HL 脚本只保留实验采集与 `physics_gate` 领域职责 |
| 任务中断与任务历史恢复 | `itasca_interrupt_task` / `itasca_list_tasks`（`tasks.json` 重启可恢复） | HL 有自有 `run` 状态机与证据绑定 | 不自建任务注册表；中断调用上游工具后由 HL `record_interrupt` 记录证据；`BridgeHttpClient` 提供 `interrupt_task`/`list_tasks` 供恢复核对，不替代 HL 的 Run 证据账本 |
| 手册/命令文档核对 | MCP `itasca_browse_doc`（`path` 参数）与 `itasca_query_doc`（`query` 参数），旧版 `itasca_browse_commands`（`command` 参数） | `manual.py` 产出虚构的 `operation: "browse_command"`；`ingest_manual_docs` 把 0.12 的 `category="wall"` + `command="wall servo"` 错拼成 `wall wall servo`；`plan_manual_queries` 内部重复编译 spec；硬编码 `"9.0"` | 重写 `plan_manual_queries` 产出真实工具规格（默认 `itasca_browse_doc`，`tool_surface="legacy"` 产出 `itasca_browse_commands`），显式带 `software`/`version`/`source`；修复全命令名拼接与多版本字段解析；`config_patch`/`compiled`/`ExecutionPlan` 输入零重编译；`_verify_manual` 支持 `version`/`manual_tool_surface` 参数与 `engine_version` 透传。文档工具无 bridge 端点，**必须走 MCP stdio** |
| GUI 用户操作感知（`console_history` / `_context`） | bridge `POST /console_history`（消费游标）；上游执行工具响应 `_context` | 无直接消费 | **不在 HL 高频轮询中调用 `console_history`**，避免抢走上游 `_context` 共享投递游标；GUI 场景写数据文件前按既有边界文档检查 `state.unsaved`；Console 模式承认用户控制台输入不可观测（上游源码级限制） |
| 参数配对/装载核对、静态预检、凭证哈希绑定、不可变交付、反馈闭环、保留清理 | 上游不提供（属于科研治理而非引擎桥接） | HL `script_compiler`、`preflight.py`、`execution_authorization.py`、`data.py`、`feedback.py`、`retention.py` | **保留在 HL 内自建并统一收口**（上游只做执行与文档通道，不替代 HL 的治理契约） |

## 3. 调整后 HL 职责边界、调用关系与数据流

### 3.1 模块分层（领域逻辑全部在 `pfc_headless` 包内，网关层只做薄转发）

| 归口层（生物功能对应的正式工程职能） | HL 内部载体（正式模块/函数） | 对外网关接口 | 职责与边界 |
|---|---|---|---|
| 规范与计划编译层 | `script_compiler/spec.py`、`compiler.py`、`planner.py`（`build_execution_plan`、`compile_to_plan`、`plan_from_compiled`）、`model_build.py` | `hl_compile_model`（适配器只调 `compile_to_plan`） | 把 `program_spec` 单次编译为内容寻址 `ExecutionPlan`（`plan_hash`）；`strict_parameters` 参数漏译门禁；`strict_manual` + `manual.py` 手册证据核对；不改写物理参数 |
| 参数配对与指令输送层 | `spec.py` 参数物化与 `_substitute`、`planner.py` 参数映射追踪、命令适配器 `_op_*`；Bridge/MCP 传输 `runtime/itasca_mcp_execution.py` 与 `runtime/bridge_http_client.py` | `hl_prepare_run`、`hl_execute_run`（经 `execution_dispatch` / `policy_dispatch` 许可后下发） | 一端核对指令/手册与参数占位符映射，一端经上游通道把 `entry_script` 提交进引擎；凭证与 `OPERATION_PERMIT` 校验在许可消费前完成 |
| 执行与采集骨架层 | `simulation.py`（`prepare_project_case`、`prepare_planned_run`、`attach_task`）、`run_case.py`/`capture_case.py`（引擎内采集回调）、`runtime/` 实例管理 | `hl_execute_run`、`hl_finalize_run` | 提供求解分段、采集回调与命令记录支架；**数值计算由 PFC 引擎完成**，任务执行与队列由 bridge 完成；交付包标准化由 HL 生成 |
| 投产前静态质检层 | `preflight.py`、`planner.load_execution_plan`/`verify_execution_plan`、`capture_preflight.py` | `hl_prepare_run` 前置校验 | 缺 `solve`、胶结参数矛盾、`plan_hash`/`script_sha256` 篡改、手册 `strict_manual` 拒绝时在创建 Run 目录或消费许可前 fail-closed |
| 运行监控与分级刹车层 | `runtime_monitor.py`（`probe_and_classify_live`、`classify`、`brake_operation`、`runtime_event`）、`task_watchdog.py` | `hl_run_status`（可选 `live_probe`）、`hl_interrupt_run` | HL 负责机械判级（L0–L3）与授权后的刹车执行/证据保留；**L3 判级结果本身不自动触发刹车**（刹车需独立许可的 `hl_interrupt_run`）；科学归因归 RE、通知归 IT |
| 反馈闭环与保留清理层 | `feedback.py`（`ingest_feedback`/`approve_feedback`/`prepare_feedback_run`）、`retention.py` | 经工作流许可与反馈 CLI/管理器调用 | 反馈重跑走「新 `program_spec` 重编译」或「已批准 `ExecutionPlan`」或「继承原 Run 已编译 `input/config.json`」三选一；建目录前做预检和 `validated_plan_hash` 一致性校验；不可变交付绝不改写 |

### 3.2 调用关系与数据流（单次运行主线）

```text
用户/IT 许可批准
   │
   ▼
MCP 工具网关 pfc_gateway.py（治理账本、阶段门禁、OPERATION_PERMIT 回执）
   │  子进程调用
   ▼
scripts/hl_gateway_adapter.py（薄适配：参数解析、project 边界、模型一致性哈希预检）
   │  调用
   ▼
pfc_headless 领域层（HL 全部核心职责归口处）
   ├─ script_compiler.compile_to_plan / build_execution_plan ──► ExecutionPlan (plan_hash) / bundle
   ├─ simulation.resolve_compiled_build + preflight_config ──► 不可变 Run 目录 input/（plan_hash 落盘）
   └─ simulation.prepare_planned_run ──► mcp_operation(entry_script, description)
   │
   ▼  执行下发（两条通道，按用途分工）
   ├─ 任务提交 / 中断（正式证据）：MCP stdio（ItascaMCPClient → uvx [不锁版本] itasca-mcp --bridge-port <port>）
   │     └─► itasca-mcp MCP Server ──HTTP──► 引擎内 bridge（任务队列/命令归一化/中断/日志/tasks.json）
   └─ 高频只读查询（状态、live_probe 探针）：BridgeHttpClient ──HTTP直连──► 引擎内 bridge
         └─（连接失败自动回退）► 本次命令共享的单个 MCP stdio 会话
   │
   ▼  引擎内产出
标准化数据帧 + 采集清单 ──► HL finalize_run / verify_delivery（不可变交付 deliveries/）
   │
   ▼  外部消费与反馈（单向闭环，不回写旧产物）
SV 分析与结论 ──► feedback.py（核验交付哈希 + 用户批准）──► 新 program_spec / ExecutionPlan / 继承配置 ──► 新 Run ID
```

数据流单向性红线：`program_spec` → `ExecutionPlan`/`bundle` → Run 输入与执行 → 原始采集 → 标准化交付 → 反馈提案（新 `program_spec` + 新 Run）。任何下游反馈不得原地修改已生成的 `program_spec`、已落盘的 Run `input/` 或已发布的交付包。

## 4. 版本兼容矩阵

| 维度 | 支持范围 | 兼容机制 |
|---|---|---|
| 默认上游 MCP 版本 | 不锁版本：默认 `uvx itasca-mcp`（离线 `--offline` 用 uv 缓存最新）；实测本机离线缓存 0.12.0 握手与 `query_doc` PASS | `PFC_ITASCA_MCP_COMMAND` 可指定任意版本或本地可执行文件；`version_matrix.json` 无上限，仅保留最低 `0.8.1` 下限，未测新版本只给 warning 不阻断 |
| `tools/list` 契约校验 | 已知固定版本（`0.8.1`/`0.11.8`/`0.11.10`）精确指纹；未锁版本或未知新版走能力契约 | 5 个执行工具必须在场且必填参数匹配；文档工具族（2 合并工具或旧 5 工具）必须在场；未知新增工具不阻断握手，但 `_call_tool` 对未知工具始终 default-deny |
| 文档工具调用 | `merged`（0.11+：`itasca_browse_doc`/`itasca_query_doc`）与 `legacy`（0.8.x：`itasca_browse_commands` 等） | 所有请求显式传 `version`（上游默认版本在 7.0 与 9.0 间不同）；`manual.py` 解析支持 browse 全命令名与 query `path` 两种条目 |
| Bridge 版本 | 0.6.x（推荐 0.6.19+，完整能力需 0.6.20+；本机已装 0.6.20） | `result` 字段有无均可：统一解析 stdout `print`/`output`；客户端指定 `task_id` 仅在 `supports_client_task_id`（>=0.6.20，防重复覆盖）时启用；bridge 自升级默认开启，环境变量可关 |
| 传输选择 | bridge HTTP 直连与 MCP stdio 自动回退 | 只对传输连接异常回退；业务拒绝（`UpstreamToolError`）与输出截断完整性拒绝（`OUTPUT_TRUNCATED`）绝不换通道重放，避免重复执行副作用 |

## 5. 本次改动清单（2026-12-24）

- `pfc_headless/runtime/itasca_mcp_execution.py`：`DEFAULT_SERVER_COMMAND` 改为不锁版本 `["uvx", "itasca-mcp"]`；新增 `EXECUTION_TOOLS`/`MERGED_DOC_TOOLS`/`LEGACY_DOC_TOOLS`、`pinned_version_from_command`；`validate_tools` 增加 `enforce_frozen`/`require_core`/`allow_unknown_tools` 参数；`discover_tools` 实现 `capability_unpinned` 与 `frozen_pinned`/`frozen_custom` 双模式。
- `pfc_headless/runtime/bridge_http_client.py`（新增）：纯标准库 `BridgeHttpClient`（覆盖 bridge 6 个原生接口中的 5 个执行端点 + `/health`）、`bridge_client_for_instance`、`supports_client_task_id`、`call_execution_tool_with_fallback`（bridge 优先、连接失败回退 MCP，业务/完整性错误不回放）。刻意不封装 `console_history`（避免消费共享游标）。
- `pfc_headless/runtime_monitor.py`：新增 `probe_and_classify_live`（bridge 直连优先、MCP 回退的只读探针 + L0–L3 判级，统一 HL 归口且不自动刹车）。
- `pfc_headless/script_compiler/planner.py`：新增 `compile_to_plan`（`program_spec` 与旧 recipe 统一单次编译成 `ExecutionPlan`）；`script_compiler/__init__.py` 导出。
- `pfc_headless/script_compiler/manual.py`：重写 `plan_manual_queries` 输出真实 `itasca_browse_doc` / `itasca_browse_commands` 工具规格并支持 `tool_surface`/`version`；修复 `ingest_manual_docs` 对上游 `command="wall servo"` 的前缀重复拼接 bug 与多版本列表解析；`_verify_manual` 参数化 `version`/`tool_surface`；`compiler.py` 透传 `engine_version` 与 `manual_tool_surface`。
- `scripts/hl_gateway_adapter.py`：`compile_model` 委托 HL `compile_to_plan`；`run_status` 改用 `BridgeHttpClient` + 单次命令共享 `_McpSession`（懒加载，仅回退时启动 MCP 子进程），live probe 委托 `runtime_monitor.probe_and_classify_live`。
- 版本与升级配置：`version_matrix.json` 删除 `itasca-mcp.maximum_exclusive` 并纳入 `0.12.0`；`pfc_runtime_bootstrap.py`、`console_runtime.py`、`gui_runtime_adapter.py` 的 `auto_upgrade` 改为 `True`。
- 测试与文档：新增/更新 `tests/test_hl_qc_seams.py`、`test_mcp_stdio_transport.py`、`test_version_compatibility.py`、`test_script_compiler.py` 与 `skills/pfc-headless/tests/test_gui_runtime_adapter.py`；更新 `README.md`、`skills/pfc-headless/SKILL.md`、相关 `references/` 文档与本文件。
