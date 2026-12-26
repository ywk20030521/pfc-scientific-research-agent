from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import hl_gateway_adapter as adapter  # noqa: E402
from pfc_headless.runtime.itasca_mcp_execution import (  # noqa: E402
    MCPStdioTransport, default_server_command, tool_fingerprint,
)


# Exit at the chosen request without replying. No connection to a Bridge.
SERVER = """
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    method = request['method']
    if method == sys.argv[1]:
        print('error: Failed to fetch: https://user:secret@host/private', file=sys.stderr)
        sys.exit(2)
    if 'id' in request:
        print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': {'tools': []}}), flush=True)
"""


class StdioTransportTests(unittest.TestCase):
    def test_submission_uses_cache_and_preserves_operator_override(self):
        with patch.dict(os.environ, PFC_ITASCA_MCP_COMMAND=""):
            self.assertEqual(default_server_command(), ["uvx", "itasca-mcp"])
            self.assertEqual(default_server_command(offline=True),
                             ["uvx", "--offline", "itasca-mcp"])
            os.environ["PFC_ITASCA_MCP_COMMAND"] = "local-mcp --flag"
            self.assertEqual(default_server_command(offline=True), ["local-mcp", "--flag"])

    def test_eof_before_and_after_submission(self):
        phases = ["initialize", "tools/list", "tools/call"]
        for index, phase in enumerate(phases):
            with (
                self.subTest(phase=phase),
                patch.dict(os.environ, PFC_ITASCA_MCP_COMMAND=""),
                patch.object(adapter, "command_for_instance",
                             return_value=[sys.executable, "-c", SERVER, phase]) as route,
                patch("pfc_headless.runtime.itasca_mcp_execution.load_frozen_contract",
                      return_value={"fingerprint": tool_fingerprint([])}),
                patch.object(MCPStdioTransport, "request", autospec=True,
                             side_effect=MCPStdioTransport.request) as request,
            ):
                error = ConnectionError if phase == "tools/call" else RuntimeError
                with self.assertRaises(error) as caught:
                    adapter._mcp_call("itasca_execute_task", {}, request_id=101,
                                      project=Path("."), instance_id="fixture")
                self.assertEqual([call.args[2] for call in request.call_args_list], phases[:index + 1])
                message = str(caught.exception)
                self.assertIn("phase=" + phase, message)
                self.assertIn("exit_code=2", message)
                self.assertIn("elapsed_ms=", message)
                self.assertIn("stderr=FETCH_FAILED", message)
                self.assertNotIn("secret", message)
                self.assertIn("--offline", route.call_args.kwargs["command"])

    def test_rejected_initialization_stops_before_notification(self):
        server = "import sys; input(); print('{\"id\":1,\"error\":{\"code\":-32600}}')"
        transport = MCPStdioTransport([sys.executable, "-c", server])
        self.addCleanup(transport.close)
        with self.assertRaisesRegex(RuntimeError, "handshake rejected phase=initialize"):
            transport.connect()

    def test_initialization_timeout_is_before_dispatch(self):
        transport = MCPStdioTransport([sys.executable, "-c", "import time; time.sleep(5)"],
                                      timeout_s=0.1)
        self.addCleanup(transport.close)
        with self.assertRaisesRegex(RuntimeError, "phase=initialize"):
            transport.connect()
