"""PR7.1 Itasca MCP Execution Adapter.

Dynamic tool discovery, schema validation and a private tool gateway.  Raw
upstream execution tools are never registered to the Agent; the HL broker is
the only caller allowed to reach them.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import re
import shlex
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

DEFAULT_SERVER_COMMAND = ["uvx", "itasca-mcp"]


def default_server_command(*, offline: bool = False) -> List[str]:
    """Return the upstream MCP command, allowing an operator override.

    Unpinned by default (``uvx itasca-mcp`` resolves the latest release, or the
    newest cached one with offline=True). Set PFC_ITASCA_MCP_COMMAND to a
    shell-like command line to pin a release or use a local executable.
    """
    override = os.environ.get("PFC_ITASCA_MCP_COMMAND")
    if not override:
        command = list(DEFAULT_SERVER_COMMAND)
        if offline:
            command.insert(1, "--offline")
        return command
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
    # Merged documentation tools (upstream >=0.11.x).
    "itasca_browse_doc": ["software", "source"],
    "itasca_query_doc": ["software", "query"],
}

EXECUTION_TOOLS = frozenset({
    "itasca_execute_task",
    "itasca_check_task_status",
    "itasca_list_tasks",
    "itasca_interrupt_task",
    "itasca_execute_code",
})
MERGED_DOC_TOOLS = frozenset({"itasca_browse_doc", "itasca_query_doc"})
LEGACY_DOC_TOOLS = frozenset({
    "itasca_browse_commands",
    "itasca_browse_reference",
    "itasca_browse_python_api",
    "itasca_query_command",
    "itasca_query_python_api",
})


def pinned_version_from_command(command: Optional[List[str]]) -> Optional[str]:
    """Extract an explicit version pin (``itasca-mcp@x`` / ``==x``) if present."""
    if not isinstance(command, (list, tuple)):
        return None
    for token in command:
        text = str(token)
        if text.startswith("itasca-mcp@") and len(text) > len("itasca-mcp@"):
            return text.split("@", 1)[1].strip()
        if text.startswith("itasca-mcp=="):
            return text.split("==", 1)[1].strip()
    return None


def _is_upstream_cli_command(command: Any) -> bool:
    """True only when a token names the upstream executable/spec itself (not its parent dir)."""
    if not isinstance(command, (list, tuple)):
        return False
    import os

    for token in command:
        base = os.path.basename(str(token).replace("\\", "/")).lower()
        if base.startswith(("itasca-mcp", "itasca_mcp")):
            return True
    return False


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


def reject_truncated(payload: Dict[str, Any], tool: str) -> None:
    """Upstream can return ok=true even after discarding output."""
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        return
    output = data.get("output")
    marker = isinstance(output, str) and re.search(
        r"(?:^|\n)\.\.\. \(truncated, \d+ total chars\. Use pagination or filter to see more\.\)\s*$"
        r"|^\.\.\. \(truncated, \d+ earlier chars omitted;"
        r"|^\.\.\. \[TRUNCATED: \d+ earlier chars omitted,", output
    )
    if data.get("_truncated") or data.get("truncated") or marker:
        raise UpstreamToolError(tool, "OUTPUT_TRUNCATED",
                                "Incomplete response. Use a snapshot or smaller page.",
                                {"truncated": True, "received_chars": len(output) if isinstance(output, str) else 0})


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
    reject_truncated(payload, tool)
    return payload


def classify_tool(name: str) -> str:
    """Unknown tools are default-deny."""
    return CAPABILITY_BY_TOOL.get(name, "UNKNOWN")


def validate_tools(
    tools: List[Dict[str, Any]],
    *,
    frozen_fingerprint: Optional[str] = None,
    frozen_fingerprints: Optional[List[str]] = None,
    enforce_frozen: bool = True,
    require_core: bool = False,
    allow_unknown_tools: bool = False,
) -> Dict[str, Any]:
    """Validate by names and required parameters; never hardcode tool count.

    ``enforce_frozen=False`` disables exact fingerprint matching and instead
    validates the capability contract (required fields of known tools). When
    ``require_core=True`` (unpinned mode), all 5 execution tools plus at least
    one known documentation family must be present. Unknown extra tools are
    reported in ``unknown_tools`` and remain non-callable via ``_call_tool``.
    """
    names = [t.get("name", "") for t in tools]
    name_set = set(names)
    duplicates = sorted({n for n in names if names.count(n) > 1})
    errors: List[str] = []
    unknown_tools: List[str] = []
    for tool in tools:
        name = tool.get("name", "")
        schema = tool.get("inputSchema") or {}
        required = set(schema.get("required") or [])
        expected = set(REQUIRED_BY_TOOL.get(name, []))
        if name in REQUIRED_BY_TOOL and not expected.issubset(required):
            errors.append(f"SCHEMA_REQUIRED_MISMATCH:{name}")
        if classify_tool(name) == "UNKNOWN":
            unknown_tools.append(name)
            if not allow_unknown_tools:
                errors.append(f"UNKNOWN_TOOL:{name}")
    if require_core:
        for missing in sorted(EXECUTION_TOOLS - name_set):
            errors.append(f"MISSING_EXECUTION_TOOL:{missing}")
        has_merged = MERGED_DOC_TOOLS.issubset(name_set)
        has_legacy = bool(LEGACY_DOC_TOOLS & name_set)
        if not (has_merged or has_legacy):
            errors.append("DOCUMENTATION_TOOL_FAMILY_MISSING")
    fingerprint = tool_fingerprint(tools)
    allowlist = list(frozen_fingerprints or [])
    if frozen_fingerprint:
        allowlist.append(frozen_fingerprint)
    allowlist = [item for item in allowlist if item]
    if enforce_frozen and allowlist and fingerprint not in allowlist:
        errors.append("SCHEMA_FINGERPRINT_CHANGED")
    return {
        "tool_count": len(tools),
        "tools": sorted(names),
        "fingerprint": fingerprint,
        "duplicates": duplicates,
        "unknown_tools": sorted(unknown_tools),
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
        self._stderr_summary = "EMPTY"

    def _read_stdout(self, stream) -> None:
        try:
            with stream:
                for line in stream:
                    self.stdout_q.put(line)
        finally:
            self.stdout_q.put(None)

    def _read_stderr(self, stream) -> None:
        # Never put raw URLs, arguments or credentials in operation receipts.
        categories = {
            "failed to fetch": "FETCH_FAILED",
            "failed to download": "DOWNLOAD_FAILED",
            "offline": "OFFLINE",
            "not found in the cache": "CACHE_MISS",
            "no solution found": "RESOLUTION_FAILED",
            "modulenotfounderror": "MODULE_NOT_FOUND",
            "permission denied": "PERMISSION_DENIED",
            "(os error 5)": "PERMISSION_DENIED",
            "timed out": "TIMEOUT",
        }
        with stream:
            for line in stream:
                line = line.lower()
                if self._stderr_summary == "EMPTY":
                    self._stderr_summary = "UNCLASSIFIED"
                for marker, label in categories.items():
                    if marker in line:
                        self._stderr_summary = label
                        break

    def _diagnostic(self, phase: str, start: float) -> str:
        assert self.proc is not None
        elapsed = round((time.monotonic() - start) * 1000)
        # Pipe EOF can race process exit and the last stderr line.
        try:
            code = self.proc.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            code = "RUNNING"
        self._stderr_thread.join(timeout=0.2)
        return (f"phase={phase} elapsed_ms={elapsed} exit_code={code} "
                f"stderr={self._stderr_summary}")

    def _wait(self, wanted_id: int, method: str, start: float) -> Dict[str, Any]:
        deadline = start + self.timeout_s
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                line = self.stdout_q.get(timeout=remaining)
            except queue.Empty:
                break
            if line is None:
                raise RuntimeError(f"MCP server closed stdout {self._diagnostic(method, start)}")
            try:
                message = json.loads(line.strip())
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and message.get("id") == wanted_id:
                if method in ("initialize", "tools/list") and not isinstance(message.get("result"), dict):
                    raise RuntimeError(f"MCP handshake rejected {self._diagnostic(method, start)}")
                return message
        error = TimeoutError if method == "tools/call" else RuntimeError
        raise error(f"no MCP reply for id={wanted_id} {self._diagnostic(method, start)}")

    def connect(self) -> Dict[str, Any]:
        if self.proc is not None:
            raise RuntimeError("MCP transport already connected")
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1, encoding="utf-8", errors="replace",
        )
        self._stderr_thread = threading.Thread(target=self._read_stderr, args=(self.proc.stderr,), daemon=True)
        self._stderr_thread.start()
        threading.Thread(target=self._read_stdout, args=(self.proc.stdout,), daemon=True).start()
        return self.request(1, "initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pfc-headless-runtime", "version": "1.0.0"},
        })

    def _send(self, method: str, params: Dict[str, Any], request_id: Optional[int] = None) -> float:
        assert self.proc is not None
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        start = time.monotonic()
        try:
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise RuntimeError(f"MCP write failed {self._diagnostic(method, start)}") from exc
        return start

    def notify_initialized(self) -> None:
        self._send("notifications/initialized", {})

    def request(self, request_id: int, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        start = self._send(method, params, request_id)
        return self._wait(request_id, method, start)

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
        command = getattr(self.transport, "command", None)
        pin = pinned_version_from_command(command)
        frozen_versions = set(frozen.get("versions") or [])
        unpinned_cli = pin is None or pin not in frozen_versions
        if _is_upstream_cli_command(command) and unpinned_cli:
            # Unpinned (latest) or a newer pin not in the frozen file: validate by
            # capability surface so upstream upgrades are never blocked by a hash.
            self.validation = validate_tools(
                self.tools,
                enforce_frozen=False,
                require_core=True,
                allow_unknown_tools=True,
            )
            self.validation["contract_mode"] = "capability_unpinned"
            self.validation["pinned_version"] = pin
        else:
            # Explicit known pin or custom operator command: frozen fingerprint check.
            self.validation = validate_tools(
                self.tools,
                frozen_fingerprint=frozen.get("fingerprint"),
                frozen_fingerprints=frozen.get("fingerprints") or [],
            )
            self.validation["contract_mode"] = "frozen_pinned" if pin else "frozen_custom"
            self.validation["pinned_version"] = pin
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
        if not self.validation.get("pass"):
            self.validate_contract()
        self._request_id += 1
        reply = self.transport.request(
            self._request_id, "tools/call", {"name": name, "arguments": arguments}
        )
        reject_truncated(upstream_payload(reply), name)
        return reply

    def _read_text_snapshot(self, expression: str) -> str:
        """Internal trusted expressions only. Evaluate once, never replay a snippet."""
        tool = "itasca_execute_code"
        key = "_pfc_snapshot_" + uuid.uuid4().hex

        def read(code: str) -> str:
            reply = self._call_tool(tool, {"code": code})
            payload = unwrap_upstream_reply(reply, tool=tool)
            return payload.get("data", payload).get("output", "").strip()

        try:
            header = read(
                f"{key} = ({expression}).encode('utf-8')\n"
                f"print(len({key}), __import__('hashlib').sha256({key}).hexdigest())"
            )
            size, digest = header.split()
            # Base64 bounds the JSON size even for Unicode and control characters.
            data = bytearray()
            for offset in range(0, int(size), 4500):
                chunk = read(f"print(__import__('base64').b64encode("
                             f"{key}[{offset}:{offset + 4500}]).decode('ascii'))")
                data.extend(base64.b64decode(chunk, validate=True))
            if len(data) != int(size) or hashlib.sha256(data).hexdigest() != digest:
                raise UpstreamToolError(tool, "SNAPSHOT_INTEGRITY", "Size or SHA-256 mismatch")
            return data.decode("utf-8")
        finally:
            read(f"if '{key}' in globals(): del {key}")

    def read_ball_positions(self) -> str:
        """Read one compact JSON snapshot within an authorized HL operation."""
        from ..controlled_execution import require_any_token
        require_any_token()
        return self._read_text_snapshot(
            "__import__('json').dumps(__import__('itasca').ballarray.pos().tolist(),"
            "separators=(',', ':'),allow_nan=False)"
        )

    def close(self) -> None:
        self.transport.close()
