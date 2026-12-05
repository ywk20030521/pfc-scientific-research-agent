#!/usr/bin/env python3
"""Probe one host adapter's ask_user transport with a synthetic MCP client.

The probe never claims that a real vendor binary opened a panel. It records
which transport the gateway selected, whether a native ``elicitation/create``
request was sent, and whether the handoff carried a ready-to-call host action.
Real panel evidence must be supplied by the host Agent through
``workflow_decide`` channel reporting.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.host_questions import (  # noqa: E402
    load_question_profiles,
    resolve_host_question_transport,
)

OUTPUT_ROOT = ROOT / "verification" / "host_panels"


class ProbeClient:
    def __init__(
        self,
        host_profile: dict[str, Any],
        *,
        advertise_elicitation: bool,
    ) -> None:
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "start_gateway.py")],
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self.request_id = 0
        name = (host_profile.get("match") or [host_profile["host_id"]])[0]
        capabilities: dict[str, Any] = {}
        if advertise_elicitation:
            key = (host_profile.get("elicitation_keys") or ["elicitation"])[0]
            capabilities[key] = {}
        self.client_info = {"name": name, "version": "probe-1.0.0"}
        self.send({
            "jsonrpc": "2.0",
            "id": self.next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": capabilities,
                "clientInfo": self.client_info,
            },
        })
        initialized = self.read()
        if initialized.get("error"):
            raise RuntimeError(initialized["error"])
        self.send({
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        })

    def next_id(self) -> int:
        self.request_id += 1
        return self.request_id

    def send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def read(self) -> dict[str, Any]:
        assert self.process.stdout is not None
        line = self.process.stdout.readline()
        if not line:
            stderr = self.process.stderr.read() if self.process.stderr else ""
            raise RuntimeError("Gateway closed stdout: %s" % stderr)
        return json.loads(line)

    def call_ask_user(self, state_dir: str, fallback: str) -> tuple[dict[str, Any], bool]:
        request_id = self.next_id()
        self.send({
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {
                "name": "ask_user",
                "arguments": {
                    "task_id": "host-panel-probe",
                    "state_dir": state_dir,
                    "interaction_id": "probe-%d" % request_id,
                    "fallback": fallback,
                    "timeout_seconds": 10,
                    "questions": [{
                        "id": "probe-card",
                        "title": "Probe panel",
                        "prompt": "Choose a probe value",
                        "options": [
                            {"label": "Proceed", "value": "proceed"},
                            {"label": "Hold", "value": "hold"},
                        ],
                    }],
                },
            },
        })
        saw_elicitation = False
        while True:
            message = self.read()
            if message.get("method") == "elicitation/create":
                saw_elicitation = True
                self.send({
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": {
                        "action": "accept",
                        "content": {"q0": "Proceed"},
                    },
                })
                continue
            if message.get("id") == request_id:
                return message, saw_elicitation

    def close(self) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)


def _run_route(
    profile: dict[str, Any],
    *,
    advertise_elicitation: bool,
    fallback: str,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as state_dir:
        client = ProbeClient(
            profile,
            advertise_elicitation=advertise_elicitation,
        )
        try:
            response, saw_elicitation = client.call_ask_user(state_dir, fallback)
            client_info = client.client_info
        finally:
            client.close()
    envelope = (response.get("result") or {}).get("structuredContent") or {}
    result = envelope.get("result") or {}
    handoff = result.get("host_handoff") or {}
    host_action = handoff.get("host_action") or {}
    return {
        "client_info": client_info,
        "elicitation_request_sent": saw_elicitation,
        "status": envelope.get("status"),
        "error": envelope.get("error"),
        "outcome": result.get("outcome"),
        "panel_transport": (result.get("panel") or {}).get("transport"),
        "native_panel_opened": (result.get("panel") or {}).get(
            "native_panel_opened"
        ),
        "host_tool": (result.get("panel") or {}).get("host_tool"),
        "host_action_present": bool(host_action),
        "host_action_tool": host_action.get("tool"),
        "host_action_error": handoff.get("host_action_error"),
    }


def probe(host: str) -> dict[str, Any]:
    profiles = load_question_profiles()
    if host not in profiles:
        raise SystemExit(
            "Unknown host adapter: %s (known: %s)"
            % (host, ", ".join(sorted(profiles)))
        )
    profile = profiles[host]
    resolver_context = {
        "client_info": {
            "name": (profile["match"] or [host])[0],
            "version": "probe-1.0.0",
        },
        "capability_keys": list(profile["elicitation_keys"]),
    }
    resolution = resolve_host_question_transport(resolver_context, profiles=profiles)
    native_route = _run_route(
        profile,
        advertise_elicitation=True,
        fallback="fail",
    )
    agent_route = _run_route(
        profile,
        advertise_elicitation=False,
        fallback="agent",
    )
    return {
        "schema_version": "1.0.0",
        "host": host,
        "adapter_version": profile.get("version"),
        "declared_capability_keys": resolver_context["capability_keys"],
        "resolved_transport": resolution["transport"],
        "resolution_reason": resolution["reason"],
        "native_route": native_route,
        "agent_route": agent_route,
        "live_verification": "HARNESS_ONLY",
        "note": (
            "Synthetic MCP client. A real vendor panel is not exercised; "
            "host-reported channel evidence remains required."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    record = probe(args.host)
    output = (
        Path(args.output)
        if args.output
        else OUTPUT_ROOT / ("%s.json" % args.host)
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
