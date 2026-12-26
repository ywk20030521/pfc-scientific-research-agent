# 实施记录：上游互通 P0 与运行时契约校验

**日期：** 2026-12-05  
**分支：** `fix/upstream-interop-p0`  
**上游：** `itasca-mcp` 0.8.1（默认）与 0.11.8（已测试）

## 1. 上游错误信封解包

此前正式调用只检查 `result.isError` 与 JSON-RPC `error`。上游在业务失败时
返回 `isError=false`，真实错误位于 `result.structuredContent`：

```json
{"result": {"isError": false,
            "structuredContent": {"ok": false,
                                  "error": {"code": "bridge_unavailable"}}}}
```

新增 `unwrap_upstream_reply()` 与 `upstream_payload()`：

- 优先读取 `structuredContent`，其次解析 `content[0].text`，最后兼容直接
  返回业务对象的旧封装。
- `ok=false`、`isError=true`、JSON-RPC `error` 统一抛出
  `UpstreamToolError`，保留 `code`、`message`、`details`。
- `hl_gateway_adapter` 现在把解包后的 payload 写入证据；
  `mcp_evidence` 同时能识别旧版完整 reply 中的嵌套失败，避免历史证据被
  误判为成功。

## 2. 按实例 Bridge 端口路由

正式 Run 路径此前使用 `ItascaMCPClient()` 默认命令，只能连 9001。现在
`command_for_instance()` 从 Run 的实例记录读取 `bridge_port`，在
`PFC_ITASCA_MCP_COMMAND` 解析结果后追加 `--bridge-port`：

- `hl_gateway_adapter` 的 `execute` / `status` 均按 Run 的 `instance_id`
  路由；实例缺失时失败关闭。
- `bridge_session` 的 `connect` / `status` / `watch` 使用同一路由；
  `watch --ensure` 也改用 Run 的实例，而不是命令行默认值。
- `ITASCA_MCP_BRIDGE_URL` 仍可用于非本机 Bridge 主机。

上游 0.8.1 与 0.11.8 的 `--help` 均确认支持 `--bridge-port`。

## 3. 运行时契约校验

`ItascaMCPClient.validate_contract()` 在首次工具调用前请求 `tools/list`，
用 `context/contracts/mcp_tools.schema.json` 的指纹白名单和必需参数校验：

- 未知工具、缺少必需参数、指纹变化都会抛出
  `UPSTREAM_TOOL_CONTRACT_REJECTED`。
- `hl_gateway_adapter` 在 `initialize()` 后显式校验；
  `_call_tool()` 在未校验时自动校验。
- 校验结果按客户端实例缓存，不改变每次正式调用现有的“一次进程一次握手”
  模型。

## 4. 验证

- 全量测试：`Ran 229 tests — OK`。
- `pfc-headless` 测试：`Ran 32 tests — OK`。
- 对两个上游版本做了真实握手：

| 版本 | 契约校验 | 工具数 | 指纹 | 无 Bridge 时 `execute_code` |
|---|---|---|---|---|
| 0.8.1 | PASS | 10 | `sha256:991d27…` | `bridge_unavailable` |
| 0.11.8 | PASS | 7 | `sha256:7084f7…` | `bridge_unavailable` |

- `bridge_session` 集成测试的伪 MCP 会在缺少 `--bridge-port` 时退出，
  确认实例端口确实进入子进程命令。
- 重新生成 `build_manifest.json`（705 个文件，
  `sha256:789cef1c…b6491`）。
