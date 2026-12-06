"""PR-GUI-1 acceptance: attach-only GUI adapter, no upstream fabrication."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pfc_headless.runtime.gui_runtime_adapter import (  # noqa: E402
    GuiRuntimeAdapter, gui_bootstrap_instructions, identity_from_probe,
    probe_bridge_health,
)

PROBE = {
    "marker": "gui-check", "pid": 4242, "executable": "D:/Itasca/PFC900/exe64/pfc3d900_gui.exe",
    "cwd": "D:/work", "dimension": 3, "cycle": 0, "balls": 0,
    "version_sources": {"model_version_command": "PFC 9.00.123"}, "python": "3.10.0",
}


class TestGuiRuntimeAdapter(unittest.TestCase):
    def test_bootstrap_instructions_do_not_execute_in_hl(self):
        i = gui_bootstrap_instructions(port=9002)
        self.assertIn("itasca_mcp_bridge.start(", i["snippet"])
        self.assertIn("auto_upgrade=False", i["snippet"])
        self.assertIsNone(i["mode_argument"])  # start() auto-detects GUI
        self.assertFalse(i["hl_executes"])

    def test_identity_from_probe_uses_hl_probe_not_health(self):
        ident = identity_from_probe(PROBE)
        self.assertEqual(ident["pid"], 4242)
        self.assertEqual(ident["dimension"], 3)
        self.assertEqual(ident["product_version"], "PFC 9.00.123")
        self.assertEqual(ident["source"], "HL_read_only_probe_via_broker")

    def test_identity_missing_fields_are_not_captured(self):
        ident = identity_from_probe({})
        self.assertEqual(ident["pid"], "NOT_CAPTURED")
        self.assertEqual(ident["product_version"], "NOT_CAPTURED")

    def test_failed_version_probe_is_not_reported_as_product_version(self):
        probe = dict(PROBE)
        probe["version_sources"] = {
            "model_version_command": (
                "ERR:Unused extra parameter 2 (version) found on command line."
            ),
            "itasca.version": "9.0.0",
        }
        self.assertEqual(identity_from_probe(probe)["product_version"], "9.0.0")
        probe["version_sources"] = {
            "model_version_command": "ERR:Unused extra parameter 2"
        }
        self.assertEqual(
            identity_from_probe(probe)["product_version"], "NOT_CAPTURED"
        )

    def test_health_unreachable_does_not_raise(self):
        r = probe_bridge_health("127.0.0.1", 59999, timeout_s=0.3)
        self.assertEqual(r["status"], "UNREACHABLE")
        self.assertIn("diagnostic", r["scope"]) if "scope" in r else None

    def test_attach_requires_probe_identity(self):
        a = GuiRuntimeAdapter("gui-test", port=9002)
        with self.assertRaises(ValueError):
            a.attach({})

    def test_shutdown_never_closes_gui(self):
        a = GuiRuntimeAdapter("gui-test", port=9002)
        r = a.shutdown()
        self.assertFalse(r["gui_closed"])
        self.assertEqual(r["action"], "detached_hl_references_only")


if __name__ == "__main__":
    unittest.main()
