"""PR-GUI-2 acceptance: Runtime ID routing without upstream fabrication."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pfc_headless.runtime.itasca_mcp_execution import DEFAULT_SERVER_COMMAND  # noqa: E402
from pfc_headless.runtime.runtime_connection_manager import (  # noqa: E402
    RuntimeConnectionManager, build_server_command,
)


class TestRuntimeConnectionManager(unittest.TestCase):
    def test_console_default_command_unchanged(self):
        self.assertEqual(build_server_command(), DEFAULT_SERVER_COMMAND)
        m = RuntimeConnectionManager()
        self.assertEqual(m.no_runtime_command(), DEFAULT_SERVER_COMMAND)

    def test_gui_and_console_endpoints_isolated(self):
        m = RuntimeConnectionManager()
        m.register("pfc3d_console_001", mode="console", bridge_url="http://127.0.0.1", bridge_port=9001)
        m.register("pfc3d_gui_001", mode="gui", bridge_url="http://127.0.0.1", bridge_port=9002)
        cc = m.command_for("pfc3d_console_001")
        gc = m.command_for("pfc3d_gui_001")
        self.assertIn("9001", cc)
        self.assertIn("9002", gc)
        self.assertNotIn("9002", cc)
        self.assertNotIn("9001", gc)

    def test_bridge_url_and_port_flags_match_upstream(self):
        cmd = build_server_command(bridge_url="http://127.0.0.1", bridge_port=9004)
        self.assertIn("--bridge-url", cmd)
        self.assertIn("--bridge-port", cmd)
        self.assertEqual(cmd[cmd.index("--bridge-port") + 1], "9004")

    def test_unknown_runtime_is_default_deny(self):
        m = RuntimeConnectionManager()
        with self.assertRaises(KeyError):
            m.command_for("not_registered")

    def test_invalid_port_rejected(self):
        with self.assertRaises(ValueError):
            build_server_command(bridge_port=0)
        with self.assertRaises(ValueError):
            build_server_command(bridge_port=70000)

    def test_invalid_mode_rejected(self):
        m = RuntimeConnectionManager()
        with self.assertRaises(ValueError):
            m.register("bad", mode="headless")


if __name__ == "__main__":
    unittest.main()
