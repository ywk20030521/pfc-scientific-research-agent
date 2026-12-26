# Tool Namespaces

The authoritative executable entrypoint is `scripts/pfc_gateway.py`.

| Namespace | Exposed tools |
|---|---|
| `common.*` | capability discovery, compatibility, installation and dependency status |
| `research.*` | IT stage routing and decision policy |
| `workflow.*` | guarded workflow create/status/bind/assert/advance and signed decision propose/answer/status/migrate |
| `hl.*` | prepared Run execution, status, finalization, interruption and data verification |
| `sv.*` | scientific analysis |
| `cv.*` | provenance-linked calibration inspection |
| `re.*` | authoritative research-ledger registration |

Raw `itasca-mcp` execution tools are internal implementation details of the
gateway and are never registered on the Agent-facing MCP surface.
