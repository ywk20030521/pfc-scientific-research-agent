"""Direct HTTP client for the native itasca-mcp-bridge protocol.

itasca-mcp's MCP server is a thin async wrapper over these same HTTP endpoints
(``POST /execute_task``, ``/check_task_status``, ``/execute_code``,
``/interrupt_task``, ``/list_tasks`` and ``GET /health``). Calling them directly
with Python stdlib urllib avoids spawning a fresh ``uvx itasca-mcp`` subprocess
on every status poll or live REPL probe.

Payloads returned by this client are normalized to the business shape produced
by upstream MCP tools (``{"ok": True, "data": ...}`` with ``task_status`` on task
status responses), so evidence validation and record_status consumers work
identically to MCP stdio calls. Documentation tools have no bridge endpoint and
must continue to use the MCP server transport.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable
from uuid import uuid4

from ..common import HeadlessError
from .itasca_mcp_execution import UpstreamToolError, reject_truncated

BRIDGE_HTTP_EXECUTION_TOOLS = frozenset({
    "itasca_execute_task",
    "itasca_check_task_status",
    "itasca_execute_code",
    "itasca_interrupt_task",
    "itasca_list_tasks",
})

# Bridge >=0.6.20 refuses duplicate client-supplied task_ids instead of
# overwriting the earlier task record, and can assign IDs itself.
MIN_CLIENT_TASK_ID_BRIDGE_VERSION = (0, 6, 20)


def parse_bridge_version(text: Any) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in str(text or "0").split("."):
        digits = ""
        for ch in piece:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits or 0))
    return tuple(parts)


def supports_client_task_id(version_text: Any) -> bool:
    return parse_bridge_version(version_text) >= MIN_CLIENT_TASK_ID_BRIDGE_VERSION


class BridgeHttpClient:
    """Synchronous stdlib client for one engine's bridge HTTP server."""

    def __init__(self, base_url: str, *, timeout_s: float = 30.0) -> None:
        base = str(base_url or "").strip().rstrip("/")
        if not base.startswith("http://") and not base.startswith("https://"):
            raise HeadlessError(f"Invalid bridge URL: {base_url!r}")
        self.base_url = base
        self.timeout_s = float(timeout_s)
        # Match upstream trust_env=False: localhost bridge traffic must bypass proxies.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"} if data is not None else {},
            method=method,
        )
        timeout = self.timeout_s if timeout_s is None else float(timeout_s)
        try:
            with self._opener.open(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            raise ConnectionError(f"Bridge HTTP {method} {path} failed with {exc.code}: {body}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise ConnectionError(f"Bridge HTTP {method} {path} unreachable: {exc}") from exc
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise ConnectionError(f"Bridge HTTP {path} returned non-JSON response") from exc
        if not isinstance(parsed, dict):
            raise ConnectionError(f"Bridge HTTP {path} returned non-object JSON")
        return parsed

    def health(self) -> dict[str, Any]:
        return self._request_json("GET", "/health", None, timeout_s=min(self.timeout_s, 10.0))

    def execute_code(self, code: str, *, timeout_s: float = 10.0) -> dict[str, Any]:
        tool = "itasca_execute_code"
        timeout_s = max(1.0, min(float(timeout_s), 600.0))
        env = self._request_json(
            "POST",
            "/execute_code",
            {"type": "execute_code", "request_id": uuid4().hex, "code": code, "timeout_ms": int(timeout_s * 1000)},
            timeout_s=timeout_s + 10.0,
        )
        status = str(env.get("status") or "")
        data = env.get("data") if isinstance(env.get("data"), dict) else {}
        if status in ("success", "ok"):
            payload: dict[str, Any] = {"ok": True, "data": dict(data)}
            reject_truncated(payload, tool)
            return payload
        err = env.get("error") if isinstance(env.get("error"), dict) else {}
        raise UpstreamToolError(
            tool,
            str(err.get("code") or status or "execute_code_failed"),
            str(err.get("message") or env.get("message") or "execute_code failed"),
        )

    def check_task_status(
        self,
        task_id: str,
        *,
        skip_newest: int = 0,
        limit: int = 64,
        filter_text: str | None = None,
    ) -> dict[str, Any]:
        tool = "itasca_check_task_status"
        body: dict[str, Any] = {
            "type": "check_task_status",
            "request_id": uuid4().hex,
            "task_id": str(task_id),
            "skip_newest": max(0, int(skip_newest)),
            "limit": max(1, min(int(limit), 200)),
        }
        if filter_text is not None:
            body["filter_text"] = filter_text
        env = self._request_json("POST", "/check_task_status", body, timeout_s=15.0)
        env_status = str(env.get("status") or "unknown")
        if env_status == "not_found":
            raise UpstreamToolError(tool, "not_found", str(env.get("message") or "Task not found"))
        data = dict(env.get("data")) if isinstance(env.get("data"), dict) else {}
        normalized = {
            "task_id": str(task_id),
            "task_status": env_status,
            "start_time": data.get("start_time"),
            "end_time": data.get("end_time"),
            "elapsed_time": data.get("elapsed_time"),
            "entry_script": data.get("entry_script") or data.get("script_path"),
            "description": data.get("description"),
            "output": data.get("output") or "",
            "pagination": data.get("pagination") or {},
        }
        if data.get("error"):
            normalized["error"] = data["error"]
        payload = {"ok": True, "data": normalized}
        reject_truncated(payload, tool)
        return payload

    def execute_task(
        self,
        entry_script: str,
        description: str,
        *,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        tool = "itasca_execute_task"
        body: dict[str, Any] = {
            "type": "execute_task",
            "request_id": uuid4().hex,
            "script_path": str(entry_script),
            "description": str(description)[:200] or "HL task",
        }
        if task_id:
            body["task_id"] = str(task_id)
        env = self._request_json("POST", "/execute_task", body, timeout_s=20.0)
        status = str(env.get("status") or "unknown")
        if status != "pending":
            err = env.get("error") if isinstance(env.get("error"), dict) else {}
            raise UpstreamToolError(
                tool,
                str(err.get("code") or status or "submission_failed"),
                str(err.get("message") or env.get("message") or "Task submission rejected by bridge"),
            )
        data = env.get("data") if isinstance(env.get("data"), dict) else {}
        assigned = str(data.get("task_id") or task_id or "")
        if not assigned:
            raise UpstreamToolError(tool, "missing_task_id", "Bridge pending response did not include task_id")
        return {
            "ok": True,
            "data": {
                "task_id": assigned,
                "entry_script": str(entry_script),
                "description": str(description)[:200],
                "task_status": "pending",
                "message": str(env.get("message") or "submitted"),
            },
        }

    def interrupt_task(self, task_id: str) -> dict[str, Any]:
        tool = "itasca_interrupt_task"
        env = self._request_json(
            "POST",
            "/interrupt_task",
            {"type": "interrupt_task", "request_id": uuid4().hex, "task_id": str(task_id)},
            timeout_s=10.0,
        )
        status = str(env.get("status") or "unknown")
        if status != "success":
            raise UpstreamToolError(tool, status or "interrupt_failed", str(env.get("message") or "Interrupt failed"))
        return {
            "ok": True,
            "data": {
                "task_id": str(task_id),
                "interrupt_requested": True,
                "message": str(env.get("message") or "signal sent"),
            },
        }

    def list_tasks(self, *, skip_newest: int = 0, limit: int = 32) -> dict[str, Any]:
        env = self._request_json(
            "POST",
            "/list_tasks",
            {
                "type": "list_tasks",
                "request_id": uuid4().hex,
                "offset": max(0, int(skip_newest)),
                "limit": max(1, min(int(limit), 200)),
            },
            timeout_s=10.0,
        )
        if str(env.get("status") or "") != "success":
            raise UpstreamToolError("itasca_list_tasks", str(env.get("status") or "list_failed"), str(env.get("message") or "list failed"))
        tasks = env.get("data") if isinstance(env.get("data"), list) else []
        pagination = env.get("pagination") if isinstance(env.get("pagination"), dict) else {}
        return {
            "ok": True,
            "data": {
                "total_count": int(pagination.get("total_count", len(tasks))),
                "tasks": tasks,
            },
        }

    def call_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch an upstream execution tool name using bridge-native fields."""
        if tool not in BRIDGE_HTTP_EXECUTION_TOOLS:
            raise ValueError(f"Tool has no bridge HTTP endpoint: {tool}")
        if tool == "itasca_check_task_status":
            return self.check_task_status(
                str(arguments["task_id"]),
                skip_newest=int(arguments.get("skip_newest") or 0),
                limit=int(arguments.get("limit") or 64),
                filter_text=arguments.get("filter"),
            )
        if tool == "itasca_execute_code":
            return self.execute_code(str(arguments["code"]), timeout_s=float(arguments.get("timeout") or 10))
        if tool == "itasca_execute_task":
            return self.execute_task(
                str(arguments["entry_script"]),
                str(arguments.get("description") or "HL task"),
                task_id=arguments.get("task_id") or None,
            )
        if tool == "itasca_interrupt_task":
            return self.interrupt_task(str(arguments["task_id"]))
        return self.list_tasks(
            skip_newest=int(arguments.get("skip_newest") or 0),
            limit=int(arguments.get("limit") or 32),
        )


def bridge_client_for_instance(project: Any, instance_id: str, *, timeout_s: float = 30.0) -> BridgeHttpClient:
    from ..instance import load_instance

    record = load_instance(project, instance_id)
    port = int(record["bridge_port"])
    return BridgeHttpClient(f"http://127.0.0.1:{port}", timeout_s=timeout_s)


def call_execution_tool_with_fallback(
    tool: str,
    arguments: dict[str, Any],
    *,
    bridge_client: BridgeHttpClient | None = None,
    mcp_caller: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    prefer_bridge: bool = True,
) -> tuple[dict[str, Any], str]:
    """Run one upstream execution tool via bridge HTTP first, MCP stdio fallback.

    Returns ``(business_payload, transport_used)`` where transport_used is
    ``"bridge_http"`` or ``"mcp_stdio"``. Business rejections (UpstreamToolError)
    and integrity rejections are never silently replayed onto another transport;
    only transport/connection failures trigger MCP fallback.
    """
    if tool not in BRIDGE_HTTP_EXECUTION_TOOLS:
        if mcp_caller is None:
            raise ValueError(f"MCP transport required for non-bridge tool: {tool}")
        return mcp_caller(tool, arguments), "mcp_stdio"

    if prefer_bridge and bridge_client is not None:
        try:
            return bridge_client.call_tool(tool, arguments), "bridge_http"
        except (ConnectionError, OSError, TimeoutError):
            if mcp_caller is None:
                raise
    if mcp_caller is None:
        raise HeadlessError("No MCP caller available for fallback execution tool call")
    return mcp_caller(tool, arguments), "mcp_stdio"
