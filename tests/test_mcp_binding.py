from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import mcp_config  # noqa: E402
from pfc_plugin.runtime import plugin_root  # noqa: E402
from runtime_python import select_runtime_python  # noqa: E402


class McpBindingTests(unittest.TestCase):
    def test_source_binding_is_not_accepted_as_materialized(self) -> None:
        self.assertTrue(mcp_config.validate(ROOT))

    def test_materialized_binding_is_absolute_and_valid(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "scripts").mkdir()
            for name in ("mcp_config.py", "start_gateway.py"):
                (root / "scripts" / name).write_bytes(
                    (ROOT / "scripts" / name).read_bytes()
                )
            mcp_config.materialize(root, sys.executable)
            self.assertEqual(mcp_config.validate(root), [])
            config = json.loads((root / "mcp.json").read_text(encoding="utf-8"))
            server = config["mcpServers"]["pfc-expert"]
            self.assertTrue(Path(server["command"]).is_absolute())
            self.assertEqual(server["args"][:2], ["-X", "utf8"])
            self.assertEqual(Path(server["cwd"]).resolve(), root.resolve())

    def test_claude_plugin_layout_gets_dot_mcp_json_mirror(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "scripts").mkdir()
            (root / ".claude-plugin").mkdir()
            for name in ("mcp_config.py", "start_gateway.py"):
                (root / "scripts" / name).write_bytes(
                    (ROOT / "scripts" / name).read_bytes()
                )
            mcp_config.materialize(root, sys.executable)
            self.assertEqual(mcp_config.validate(root), [])
            self.assertEqual(
                json.loads((root / ".mcp.json").read_text(encoding="utf-8")),
                json.loads((root / "mcp.json").read_text(encoding="utf-8")),
            )

    def test_plugin_root_ignores_environment_override(self) -> None:
        original = os.environ.get("PFC_EXPERT_PLUGIN_ROOT")
        try:
            os.environ["PFC_EXPERT_PLUGIN_ROOT"] = str(ROOT)
            self.assertEqual(plugin_root(), ROOT.resolve())
            os.environ["PFC_EXPERT_PLUGIN_ROOT"] = str(ROOT.parent)
            self.assertEqual(plugin_root(), ROOT.resolve())
        finally:
            if original is None:
                os.environ.pop("PFC_EXPERT_PLUGIN_ROOT", None)
            else:
                os.environ["PFC_EXPERT_PLUGIN_ROOT"] = original

    def test_runtime_python_uses_selected_runtime_pointer(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PFC_PLUGIN_PYTHON", None)
            selected = select_runtime_python(ROOT)
            pointer = ROOT / "runtime" / "python-path.txt"
            expected = (
                Path(pointer.read_text(encoding="utf-8").strip())
                if pointer.is_file()
                else ROOT / ".venv" / "Scripts" / "python.exe"
            )
            if expected.is_file():
                self.assertEqual(selected.resolve(), expected.resolve())

    def test_start_gateway_pins_loaded_root(self) -> None:
        env = os.environ.copy()
        env["PFC_EXPERT_PLUGIN_ROOT"] = str(ROOT.parent)
        process = subprocess.run(
            [
                sys.executable,
                "-X", "utf8",
                str(ROOT / "scripts" / "start_gateway.py"),
                "--list-tools",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            cwd=str(ROOT),
            env=env,
            timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        payload = json.loads(process.stdout)
        self.assertGreaterEqual(len(payload["tools"]), 20)

    def test_mcp_resource_response_is_utf8(self) -> None:
        process = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "start_gateway.py")],
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            requests = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "resources/read",
                    "params": {"uri": "pfc-skill://pfc-interaction/SKILL.md"},
                },
            ]
            for request in requests:
                process.stdin.write((json.dumps(request) + "\n").encode("ascii"))
            process.stdin.flush()
            process.stdout.readline()
            response = process.stdout.readline().decode("utf-8", errors="strict")
            payload = json.loads(response)
            self.assertEqual(payload["id"], 2)
            self.assertIn("contents", payload["result"])
        finally:
            if process.stdin:
                process.stdin.close()
            process.terminate()
            process.wait(timeout=10)
            if process.stdout:
                process.stdout.close()
            if process.stderr:
                process.stderr.close()


if __name__ == "__main__":
    unittest.main()
