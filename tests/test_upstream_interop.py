from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
HEADLESS_SCRIPTS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS_SCRIPTS))

from pfc_headless.mcp_evidence import extract_task_error, validate_evidence  # noqa: E402
from pfc_headless.runtime.itasca_mcp_execution import (  # noqa: E402
    ItascaMCPClient,
    UpstreamToolError,
    unwrap_upstream_reply,
)
from pfc_headless.runtime.runtime_connection_manager import (  # noqa: E402
    command_for_instance,
)


class UpstreamEnvelopeTests(unittest.TestCase):
    def test_structured_business_error_carries_code(self) -> None:
        reply = {
            "result": {
                "content": [{"type": "text", "text": ""}],
                "structuredContent": {
                    "ok": False,
                    "error": {
                        "code": "bridge_unavailable",
                        "message": "Bridge is not reachable",
                    },
                },
                "isError": False,
            }
        }
        with self.assertRaises(UpstreamToolError) as caught:
            unwrap_upstream_reply(reply, tool="itasca_execute_code")
        self.assertEqual(caught.exception.code, "bridge_unavailable")
        self.assertIn("not reachable", caught.exception.message)

    def test_text_envelope_business_error_carries_code(self) -> None:
        payload = {"ok": False, "error": {"code": "task_not_found", "message": "missing"}}
        reply = {
            "result": {
                "content": [{"type": "text", "text": json.dumps(payload)}],
                "isError": False,
            }
        }
        with self.assertRaises(UpstreamToolError) as caught:
            unwrap_upstream_reply(reply, tool="itasca_check_task_status")
        self.assertEqual(caught.exception.code, "task_not_found")

    def test_json_rpc_error_is_raised(self) -> None:
        with self.assertRaises(UpstreamToolError) as caught:
            unwrap_upstream_reply(
                {"error": {"code": -32602, "message": "invalid params"}},
                tool="itasca_execute_task",
            )
        self.assertEqual(caught.exception.code, "-32602")

    def test_successful_structured_payload_is_returned(self) -> None:
        reply = {
            "result": {
                "structuredContent": {"ok": True, "data": {"task_id": "task-1"}},
                "isError": False,
            }
        }
        payload = unwrap_upstream_reply(reply, tool="itasca_execute_task")
        self.assertEqual(payload["data"]["task_id"], "task-1")

    def test_text_payload_is_parsed_when_structured_content_is_absent(self) -> None:
        reply = {
            "result": {
                "content": [
                    {"type": "text", "text": json.dumps({"data": {"task_id": "task-2"}})}
                ],
                "isError": False,
            }
        }
        payload = unwrap_upstream_reply(reply, tool="itasca_execute_task")
        self.assertEqual(payload["data"]["task_id"], "task-2")


class EvidenceUnwrapTests(unittest.TestCase):
    def _evidence(self, response: dict) -> dict:
        return {
            "schema_version": "1.0.0",
            "status": "PASS",
            "tool": "itasca_check_task_status",
            "run_id": "run-1",
            "instance_id": "pfc3d_9001",
            "task_id": "task-1",
            "connection_id": "conn-1",
            "identity_fingerprint": "fp-1",
            "observed_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "request": {},
            "response": response,
        }

    def _validate(self, evidence: dict) -> dict:
        return validate_evidence(
            evidence,
            tool="itasca_check_task_status",
            run_id="run-1",
            instance_id="pfc3d_9001",
            task_id="task-1",
            connection_id="conn-1",
            identity_fingerprint="fp-1",
        )

    def test_nested_business_failure_in_full_reply_is_rejected(self) -> None:
        response = {
            "jsonrpc": "2.0",
            "id": 7,
            "result": {
                "structuredContent": {
                    "ok": False,
                    "error": {"code": "bridge_unavailable", "message": "down"},
                },
                "isError": False,
            },
        }
        with self.assertRaisesRegex(Exception, "reports failure"):
            self._validate(self._evidence(response))

    def test_truncated_evidence_is_rejected(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "OUTPUT_TRUNCATED"):
            self._validate(self._evidence({"ok": True, "data": {"_truncated": True}}))

    def test_nested_error_is_extracted(self) -> None:
        evidence = self._evidence({
            "result": {
                "structuredContent": {
                    "ok": False,
                    "error": {"code": "task_failed", "message": "engine stopped"},
                },
                "isError": False,
            }
        })
        error = extract_task_error(evidence)
        self.assertEqual(error["type"], "task_failed")
        self.assertEqual(error["message"], "engine stopped")


class RuntimeContractTests(unittest.TestCase):
    class _StubTransport:
        def __init__(self, tools: list[dict]) -> None:
            self.tools = tools
            self.methods: list[str] = []

        def request(self, request_id: int, method: str, params: dict) -> dict:
            self.methods.append(method)
            if method == "tools/list":
                return {"result": {"tools": self.tools}}
            return {
                "result": {
                    "content": [{"type": "text", "text": '{"ok":true}'}],
                    "isError": False,
                }
            }

    def test_contract_rejects_unregistered_tool_surface(self) -> None:
        transport = self._StubTransport([])
        client = ItascaMCPClient(transport=transport)
        with self.assertRaisesRegex(RuntimeError, "UPSTREAM_TOOL_CONTRACT_REJECTED"):
            client.validate_contract()
        self.assertEqual(transport.methods, ["tools/list"])

    def test_first_tool_call_validates_the_contract(self) -> None:
        transport = self._StubTransport([])
        client = ItascaMCPClient(transport=transport)
        with self.assertRaisesRegex(RuntimeError, "UPSTREAM_TOOL_CONTRACT_REJECTED"):
            client._call_tool("itasca_check_task_status", {"task_id": "task-1"})
        self.assertEqual(transport.methods, ["tools/list"])


class InstanceRoutingTests(unittest.TestCase):
    def _project(self, temp: Path, port: int) -> SimpleNamespace:
        instance_dir = temp / "instances" / "pfc3d_9002"
        instance_dir.mkdir(parents=True)
        (instance_dir / "instance.json").write_text(
            json.dumps({
                "schema_version": "1.0.0",
                "instance_id": "pfc3d_9002",
                "engine_type": "PFC3D_CONSOLE",
                "executable_path": "pfc3d-console",
                "pid": 4321,
                "bridge_port": port,
                "state": "READY",
                "bootstrap_path": "bootstrap.py",
                "identity_verified": True,
                "health_verified": True,
                "execution_verified": True,
                "mcp_verified": True,
                "started_utc": "2026-01-01T00:00:00+00:00",
                "stopped_utc": None,
            }),
            encoding="utf-8",
        )
        return SimpleNamespace(root=temp)

    def test_instance_port_is_appended_to_the_operator_command(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = self._project(Path(temp), 9002)
            previous = os.environ.get("PFC_ITASCA_MCP_COMMAND")
            os.environ["PFC_ITASCA_MCP_COMMAND"] = "uvx itasca-mcp@0.11.8"
            try:
                command = command_for_instance(project, "pfc3d_9002")
            finally:
                if previous is None:
                    os.environ.pop("PFC_ITASCA_MCP_COMMAND", None)
                else:
                    os.environ["PFC_ITASCA_MCP_COMMAND"] = previous
            self.assertEqual(
                command,
                ["uvx", "itasca-mcp@0.11.8", "--bridge-port", "9002"],
            )

    def test_missing_instance_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = self._project(Path(temp), 9002)
            with self.assertRaises(Exception):
                command_for_instance(project, "pfc3d_9999")


if __name__ == "__main__":
    unittest.main()
