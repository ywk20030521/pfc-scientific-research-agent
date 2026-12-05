"""PR7.1 Itasca MCP Execution Adapter.

Dynamic tool discovery, schema validation and a private tool gateway.  Raw
upstream execution tools are never registered to the Agent; the HL broker is
the only caller allowed to reach them.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import shlex
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

DEFAULT_SERVER_COMMAND = ["uvx", "itasca-mcp@0.8.1"]


def default_server_command() -> List[str]:
    """Return the upstream MCP command, allowing an operator override.

    Set PFC_ITASCA_MCP_COMMAND to a shell-like command line, e.g.
    ``uvx itasca-mcp@0.11.8`` or an absolute path to an installed executable.
    With no override the pinned stable 0.8.1 command is used.
    """
    override = os.environ.get("PFC_ITASCA_MCP_COMMAND")
    if not override:
        return list(DEFAULT_SERVER_COMMAND)
    command = shlex.split(override)
    if not command:
        raise ValueError("PFC_ITASCA_MCP_COMMAND is empty")
    return command


FROZEN_SCHEMA_PATH = (
    Path(__file__).resolve().parents[5]
    / "context" / "contracts" / "mcp_tools.schema.json"
)

CAPABILITY_BY_TOOL = {
    "itasca_execute_task": "SUBMIT",
    "itasca_check_task_status": "STATUS",
    "itasca_list_tasks": "LIST",
    "itasca_interrupt_task": "INTERRUPT",
    "itasca_execute_code": "LIVE_REPL",
    # Upstream <=0.8.x exposes five documentation tools.
    "itasca_browse_commands": "DOCUMENTATION",
    "itasca_browse_reference": "DOCUMENTATION",
    "itasca_browse_python_api": "DOCUMENTATION",
    "itasca_query_command": "DOCUMENTATION",
    "itasca_query_python_api": "DOCUMENTATION",
    # Upstream >=0.11.x merged them into two tools. Both sets are accepted so
    # the same plugin works with either upstream tool surface; unknown tools
    # remain default-deny.
    "itasca_browse_doc": "DOCUMENTATION",
    "itasca_query_doc": "DOCUMENTATION",
}

REQUIRED_BY_TOOL = {
    "itasca_execute_task": ["entry_script", "description"],
    "itasca_check_task_status": ["task_id"],
    "itasca_list_tasks": [],
    "itasca_interrupt_task": ["task_id"],
    "itasca_execute_code": ["code"],
    # Required fields verified against itasca-mcp 0.11.8 tools/list.
    "itasca_browse_doc": ["software", "source"],
    "itasca_query_doc": ["software", "query"],
}


def tool_fingerprint(tools: List[Dict[str, Any]]) -> str:
    payload = [{"name": t.get("name"), "inputSchema": t.get("inputSchema")} for t in tools]
    return "sha256:" + hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


class UpstreamToolError(RuntimeError):
    """A business failure reported inside an upstream MCP tool envelope."""

    def __init__(self, tool: str, code: str, message: str, details: Any = None) -> None:
        self.tool = tool
        self.code = code
        self.message = message
        self.details = details
        super().__init__(f"itasca-mcp tool failed: {tool}: {code}: {message}")


def _payload_text(result: Dict[str, Any]) -> str:
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    return text
    return ""


def upstream_payload(reply: Dict[str, Any]) -> Dict[str, Any]:
    """Return the business payload from a ``tools/call`` reply.

    Upstream FastMCP versions put the same object in ``structuredContent`` or
    in ``content[0].text``. Older wrappers return the payload directly. The
    original reply is returned unchanged when no known envelope is present,
    so diagnostics never lose information.
    """
    result = reply.get("result")
    if not isinstance(result, dict):
        return reply
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    text = _payload_text(result)
    if text:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return {"output": text}
        if isinstance(parsed, dict):
            return parsed
    data = result.get("data")
    if isinstance(data, dict):
        return data
    return reply


def _upstream_failure(payload: Dict[str, Any]) -> tuple[str, str, Any] | None:
    if payload.get("ok") is not False and payload.get("isError") is not True:
        return None
    error = payload.get("error")
    if isinstance(error, dict):
        return (
            str(error.get("code") or error.get("type") or "UPSTREAM_ERROR"),
            str(error.get("message") or error.get("detail") or "upstream tool failed"),
            error.get("details", error.get("data")),
        )
    return ("UPSTREAM_ERROR", str(error or "upstream tool failed"), None)


def unwrap_upstream_reply(
    reply: Dict[str, Any], *, tool: str = ""
) -> Dict[str, Any]:
    """Validate a ``tools/call`` reply and return its business payload.

    Raises ``UpstreamToolError`` for JSON-RPC errors, ``isError`` replies and
    upstream ``ok: false`` envelopes. This is the fail-closed boundary that
    keeps a business failure from being mistaken for a successful call.
    """
    if "error" in reply:
        error = reply.get("error")
        if isinstance(error, dict):
            raise UpstreamToolError(
                tool,
                str(error.get("code") or "JSON_RPC_ERROR"),
                str(error.get("message") or error),
                error.get("data"),
            )
        raise UpstreamToolError(tool, "JSON_RPC_ERROR", str(error))
    result = reply.get("result")
    if isinstance(result, dict) and result.get("isError") is True:
        raise UpstreamToolError(
            tool,
            "TOOL_ERROR",
            _payload_text(result) or "upstream tool returned isError",
            result,
        )
    payload = upstream_payload(reply)
    failure = _upstream_failure(payload)
    if failure is not None:
        raise UpstreamToolError(tool, *failure)
    return payload


def classify_tool(name: str) -> str:
    """Unknown tools are default-deny."""
    return CAPABILITY_BY_TOOL.get(name, "UNKNOWN")


def validate_tools(
    tools: List[Dict[str, Any]],
    *,
    frozen_fingerprint: Optional[str] = None,
    frozen_fingerprints: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Validate by names and required parameters; never hardcode tool count.

    ``frozen_fingerprint`` remains supported for the original single-version
    contract. ``frozen_fingerprints`` accepts the multi-version allowlist used
    when several upstream releases are supported.
    """
    names = [t.get("name", "") for t in tools]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    errors: List[str] = []
    for tool in tools:
        name = tool.get("name", "")
        schema = tool.get("inputSchema") or {}
        required = set(schema.get("required") or [])
        expected = set(REQUIRED_BY_TOOL.get(name, []))
        if name in REQUIRED_BY_TOOL and not expected.issubset(required):
            errors.append(f"SCHEMA_REQUIRED_MISMATCH:{name}")
        if classify_tool(name) == "UNKNOWN":
            errors.append(f"UNKNOWN_TOOL:{name}")
    fingerprint = tool_fingerprint(tools)
    allowlist = list(frozen_fingerprints or [])
    if frozen_fingerprint:
        allowlist.append(frozen_fingerprint)
    allowlist = [item for item in allowlist if item]
    if allowlist and fingerprint not in allowlist:
        errors.append("SCHEMA_FINGERPRINT_CHANGED")
    return {
        "tool_count": len(tools),
        "tools": sorted(names),
        "fingerprint": fingerprint,
        "duplicates": duplicates,
        "errors": errors,
        "pass": not errors and not duplicates,
    }


def load_frozen_contract() -> Dict[str, Any]:
    if not FROZEN_SCHEMA_PATH.is_file():
        return {
            "available": False, "fingerprint": None, "fingerprints": [],
            "protocol_version": None, "versions": [],
        }
    data = json.loads(FROZEN_SCHEMA_PATH.read_text(encoding="utf-8"))
    versions = list(data.get("versions") or [])
    fingerprints = [
        str(item["schema_fingerprint"])
        for item in versions
        if isinstance(item, dict) and item.get("schema_fingerprint")
    ]
    # Backward compatibility with the original flat single-version contract.
    if data.get("schema_fingerprint"):
        fingerprints.append(str(data["schema_fingerprint"]))
    return {
        "available": True,
        "fingerprint": fingerprints[0] if fingerprints else None,
        "fingerprints": fingerprints,
        "protocol_version": data.get("protocol_version"),
        "server_info": data.get("server_info"),
        "tool_count": len(data.get("tools") or []),
        "versions": [
            str(item.get("version")) for item in versions if isinstance(item, dict)
        ],
    }


class MCPStdioTransport:
    """Stdio JSON-RPC transport for the configured upstream MCP server."""

    def __init__(self, command: List[str] = None, *, timeout_s: float = 45.0) -> None:
        self.command = list(command) if command else default_server_command()
        self.timeout_s = timeout_s
        self.proc: Optional[subprocess.Popen] = None
        self.stdout_q: queue.Queue = queue.Queue()
        self.stderr_q: queue.Queue = queue.Queue()

    @staticmethod
    def _reader(stream, out: queue.Queue) -> None:
        for line in iter(stream.readline, ""):
            out.put(line)
        out.put(None)

    def _wait(self, wanted_id: int) -> Dict[str, Any]:
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            try:
                line = self.stdout_q.get(timeout=0.5)
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError("MCP server closed stdout")
            try:
                message = json.loads(line.strip())
            except json.JSONDecodeError:
                continue
            if message.get("id") == wanted_id:
                return message
        raise TimeoutError(f"no MCP reply for id={wanted_id}")

    def connect(self) -> Dict[str, Any]:
        if self.proc is not None:
            raise RuntimeError("MCP transport already connected")
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1, errors="replace",
        )
        threading.Thread(target=self._reader, args=(self.proc.stdout, self.stdout_q), daemon=True).start()
        threading.Thread(target=self._reader, args=(self.proc.stderr, self.stderr_q), daemon=True).start()
        return self.request(1, "initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pfc-headless-runtime", "version": "1.0.0"},
        })

    def notify_initialized(self) -> None:
        assert self.proc is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) + "\n")
        self.proc.stdin.flush()

    def request(self, request_id: int, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        assert self.proc is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}) + "\n")
        self.proc.stdin.flush()
        return self._wait(request_id)

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            self.proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.proc.kill()
        self.proc = None


class ItascaMCPClient:
    """Internal client.  All raw tool calls are private by convention and
    guarded by the broker at runtime."""

    def __init__(self, transport: Optional[MCPStdioTransport] = None) -> None:
        self.transport = transport or MCPStdioTransport()
        self._request_id = 10
        self.initialize_result: Optional[Dict[str, Any]] = None
        self.tools: List[Dict[str, Any]] = []
        self.validation: Dict[str, Any] = {}

    def initialize(self) -> Dict[str, Any]:
        self.initialize_result = self.transport.connect()
        self.transport.notify_initialized()
        return self.initialize_result

    def discover_tools(self) -> Dict[str, Any]:
        frozen = load_frozen_contract()
        reply = self.transport.request(self._request_id, "tools/list", {})
        self._request_id += 1
        self.tools = list((reply.get("result") or {}).get("tools") or [])
        self.validation = validate_tools(
            self.tools,
            frozen_fingerprint=frozen.get("fingerprint"),
            frozen_fingerprints=frozen.get("fingerprints") or [],
        )
        return {
            "initialize": self.initialize_result,
            "frozen_contract": frozen,
            "validation": self.validation,
        }

    def validate_contract(self) -> Dict[str, Any]:
        """Fail closed unless the live tool surface matches the frozen contract."""
        discovery = self.discover_tools()
        validation = discovery.get("validation") or {}
        if not validation.get("pass"):
            errors = ",".join(validation.get("errors") or []) or "UNKNOWN"
            raise RuntimeError(
                "UPSTREAM_TOOL_CONTRACT_REJECTED:"
                + errors
                + ":fingerprint="
                + str(validation.get("fingerprint"))
            )
        return discovery

    def _call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if classify_tool(name) == "UNKNOWN":
            raise ValueError(f"UPSTREAM_TOOL_NOT_ALLOWED:{name}")
        if not self.validation:
            self.validate_contract()
        self._request_id += 1
        reply = self.transport.request(
            self._request_id, "tools/call", {"name": name, "arguments": arguments}
        )
        return reply

    def close(self) -> None:
        self.transport.close()
