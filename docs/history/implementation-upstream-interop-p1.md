# 实施记录：上游默认版本与边界文档对齐

**日期：** 2026-12-05  
**分支：** `fix/upstream-interop-p1`  
**上游：** `itasca-mcp` 0.11.8（新默认）与 0.8.1（仍允许）

## 1. 默认版本提升

`DEFAULT_SERVER_COMMAND` 由 `uvx itasca-mcp@0.8.1` 改为
`uvx itasca-mcp@0.11.8`。0.11.8 是 `version_matrix.json` 已测试版本，
7 个工具、指纹 `sha256:7084f7…` 已通过运行时契约校验；0.8.1 保留在冻结
契约白名单中，可通过 `PFC_ITASCA_MCP_COMMAND` 选择。

README 与 `pfc-headless/SKILL.md` 同步，README 的覆盖示例改为 0.8.1，避免
与默认值重复。

## 2. 边界文档修正

`skills/pfc-interaction/references/itasca_mcp_boundary.md`：

- 0.8.1 的文档检索工具由 4 个更正为 5 个
  （补上 `browse_python_api`）；
- 0.11.8 的 2 个工具与默认文档版本 9.0 已写明；
- `_context` 改为版本化描述：0.8.1 不附加；0.11.8 对
  `execute_code`、`execute_task`、`check_task_status`、`interrupt_task`、
  `list_tasks` 在 Bridge 上下文可用时附加 `_context`；
- 示例中的旧工具名 `itasca_query_command` 改为 `itasca_query_doc`。

## 3. `_context` 是否裁剪

评估结论：本批不裁剪。

- `_context` 是交互上下文（用户控制台输入、GUI 视图/文件/对话框），
  不是任务结果；
- 上游对单条控制台输出限制 2000 字符，`fetch_bridge_context()` 在无新事件
  时返回 `None`，不会持续增长；
- 正式证据需要保留上游原始响应以便复核，裁剪会改变已签名证据的语义；
- 若后续观察到证据体积问题，应在证据层增加“保留摘要/丢弃正文”的显式
  策略，并单独做兼容性评估。

## 4. 验证

- `tools/list` 实测：0.11.8 为 7 个工具，契约校验 PASS。
- `itasca_browse_doc`、`itasca_list_tasks`、`itasca_execute_code` 的实时
  响应均确认 `ok`/`error`/`data` 结构与解包逻辑一致；无 Bridge 时
  `_context` 不出现。
- 全量测试与 `pfc-headless` 测试通过后重新生成 `build_manifest.json`。
