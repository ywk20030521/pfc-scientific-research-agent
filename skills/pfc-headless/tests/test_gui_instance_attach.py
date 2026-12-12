from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

import pfc_headless.instance as instance_module  # noqa: E402
from pfc_headless.controlled_execution import policy_execution_scope  # noqa: E402
from pfc_headless.instance import (  # noqa: E402
    attach_gui_instance,
    instance_dir,
    runtime_for,
    stop_instance,
)
from pfc_headless.project import init_project  # noqa: E402


class GuiInstanceAttachTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.project = init_project(
            self.base / "project",
            name="GUI attach",
            project_id="p1",
        )
        self.probe = self.base / "probe.json"
        self.probe.write_text(json.dumps({
            "pid": 4242,
            "executable": "D:/Itasca/PFC2D/exe64/pfc2d900_gui.exe",
            "cwd": "D:/work",
            "dimension": 2,
            "version_sources": {"model_version_command": "PFC 9.00.123"},
            "python": "3.10.0",
        }), encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_attach_registers_real_gui_probe_without_launching_console(self) -> None:
        health = {
            "status": "REACHABLE",
            "health": {
                "status": "ok",
                "version": "1.0",
                "runtime_mode": "gui",
            },
        }
        with mock.patch.object(
            instance_module,
            "probe_bridge_health",
            return_value=health,
        ):
            record = attach_gui_instance(
                self.project,
                instance_id="pfc2d_gui_9002",
                dimension=2,
                port=9002,
                probe_file=self.probe,
            )

        self.assertEqual(record["engine_type"], "PFC2D_GUI")
        self.assertEqual(record["pid"], 4242)
        self.assertEqual(record["mode"], "gui")
        self.assertTrue(record["identity_verified"])
        self.assertTrue(record["health_verified"])
        self.assertFalse(record["mcp_verified"])
        stored = instance_dir(self.project, "pfc2d_gui_9002") / "instance.json"
        self.assertTrue(stored.is_file())

    def test_dimension_mismatch_is_rejected_before_registration(self) -> None:
        with self.assertRaisesRegex(Exception, "GUI_PROBE_DIMENSION_MISMATCH"):
            attach_gui_instance(
                self.project,
                instance_id="pfc3d_gui_9002",
                dimension=3,
                port=9002,
                probe_file=self.probe,
            )

    def test_stop_detaches_gui_without_closing_it(self) -> None:
        health = {
            "status": "REACHABLE",
            "health": {"runtime_mode": "gui"},
        }
        with mock.patch.object(
            instance_module,
            "probe_bridge_health",
            return_value=health,
        ):
            attach_gui_instance(
                self.project,
                instance_id="pfc2d_gui_9002",
                dimension=2,
                port=9002,
                probe_file=self.probe,
            )
        runtime, _ = runtime_for(self.project, "pfc2d_gui_9002")
        self.assertEqual(runtime.preflight()["mode"], "gui")
        with policy_execution_scope("instance.stop"):
            result = stop_instance(self.project, "pfc2d_gui_9002")
        self.assertEqual(result["status"], "DETACHED")
        self.assertFalse(result["gui_closed"])


if __name__ == "__main__":
    unittest.main()
