#!/usr/bin/env python3
"""Independent generic stdio host smoke test for the plugin gateway."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from pfc_plugin.layout import resource

ROOT = Path(__file__).resolve().parents[1]


class HostClient:
    def __init__(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "start_gateway.py")],
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="strict",
            bufsize=1,
        )
        self.request_id = 0

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.request_id += 1
        assert self.process.stdin is not None
        assert self.process.stdout is not None
        message = {
            "jsonrpc": "2.0",
            "id": self.request_id,
            "method": method,
            "params": params or {},
        }
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            stderr = self.process.stderr.read() if self.process.stderr else ""
            raise RuntimeError(f"Gateway closed stdout: {stderr}")
        return json.loads(line)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(
            json.dumps({
                "jsonrpc": "2.0",
                "method": method,
                "params": params or {},
            }) + "\n"
        )
        self.process.stdin.flush()

    def close(self) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        self.process.terminate()
        self.process.wait(timeout=10)


def main() -> int:
    with tempfile.TemporaryDirectory() as state_dir:
        client = HostClient()
        try:
            initialized = client.request(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "generic-host-smoke", "version": "1.0.0"},
                },
            )
            client.notify("notifications/initialized")
            listed = client.request("tools/list")
            resources = client.request("resources/list")
            call = client.request(
                "tools/call",
                {
                    "name": "common_list_capabilities",
                    "arguments": {"task_id": "host-smoke"},
                },
            )
            capability = client.request(
                "tools/call",
                {
                    "name": "common_get_capability",
                    "arguments": {
                        "task_id": "host-smoke",
                        "capability_id": "hl.execution",
                    },
                },
            )
            client.request(
                "tools/call",
                {
                    "name": "workflow_create",
                    "arguments": {
                        "task_id": "host-smoke",
                        "state_dir": state_dir,
                        "project_id": "generic-host-project",
                    },
                },
            )
            route = client.request(
                "tools/call",
                {
                    "name": "research_route",
                    "arguments": {
                        "task_id": "host-smoke",
                        "state_dir": state_dir,
                        "project_id": "generic-host-project",
                    },
                },
            )
        finally:
            client.close()
    tools = (listed.get("result") or {}).get("tools") or []
    tool_names = {tool.get("name") for tool in tools}
    skill_resources = (resources.get("result") or {}).get("resources") or []
    structured = (call.get("result") or {}).get("structuredContent") or {}
    capability_structured = (
        (capability.get("result") or {}).get("structuredContent") or {}
    )
    capability_record = capability_structured.get("result", {}).get("capability") or {}
    route_structured = (route.get("result") or {}).get("structuredContent") or {}
    route_result = route_structured.get("result") or {}
    status = (
        "PASS"
        if initialized.get("result", {}).get("serverInfo", {}).get("name")
        == "pfc-expert-gateway"
        and len(tools) >= 20
        and "ask_user" in tool_names
        and len(skill_resources) == 5
        and structured.get("status") == "PASS"
        and capability_record.get("capability_id") == "hl.execution"
        and route_result.get("stage_owner") == "research.interaction"
        else "FAIL"
    )
    report = {
        "status": status,
        "host_adapter": "generic-mcp",
        "host_kind": "independent stdio JSON-RPC harness",
        "compatibility_level": "C1",
        "server": initialized.get("result", {}).get("serverInfo"),
        "tool_count": len(tools),
        "ask_user_declared": "ask_user" in tool_names,
        "skill_resource_count": len(skill_resources),
        "capability_call_status": structured.get("status"),
        "capability_get_status": capability_structured.get("status"),
        "capability_get_id": capability_record.get("capability_id"),
        "it_route_status": route_structured.get("status"),
        "it_stage_owner": route_result.get("stage_owner"),
    }
    report_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    for output in (
        ROOT / "verification" / "generic_host_smoke.json",
        resource(ROOT, "acceptance") / "generic_host_smoke.json",
    ):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report_text, encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
