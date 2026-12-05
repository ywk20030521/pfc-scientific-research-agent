"""Regression tests for installation/runtime evidence separation."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pfc_headless.common import HeadlessError  # noqa: E402
from pfc_headless.environment import environment_diagnose  # noqa: E402
from pfc_headless.runtime.pfc_runtime_bootstrap import (  # noqa: E402
    default_install_root,
    discover_consoles,
)


class EnvironmentDiagnosisTests(unittest.TestCase):
    def test_bridge_down_keeps_installation_pass(self) -> None:
        environment = {
            "engines": [{
                "status": "PASS",
                "engine_type": "PFC2D_CONSOLE",
            }],
            "mcp": {"status": "PASS"},
        }
        runtime = {
            "status": "NOT_RUNNING",
            "reason_code": "PORT_NOT_LISTENING",
        }
        with mock.patch(
            "pfc_headless.environment.environment_report",
            return_value=environment,
        ), mock.patch(
            "pfc_headless.environment.runtime_observation",
            return_value=runtime,
        ):
            report = environment_diagnose(2, port=9001)
        self.assertEqual(report["installation"]["status"], "PASS")
        self.assertEqual(report["engine_environment"]["status"], "PASS")
        self.assertEqual(report["runtime"]["status"], "NOT_RUNNING")
        self.assertEqual(report["conclusion"], "INSTALLED_RUNTIME_UNAVAILABLE")
        self.assertNotIn("PFC_NOT_INSTALLED", str(report))

    def test_unknown_install_is_not_reported_as_definitive_absence(self) -> None:
        with mock.patch(
            "pfc_headless.environment.environment_report",
            side_effect=HeadlessError("No verified PFC Console executable found"),
        ), mock.patch(
            "pfc_headless.environment.runtime_observation",
            return_value={"status": "NOT_RUNNING"},
        ):
            report = environment_diagnose(2)
        self.assertEqual(
            report["installation"]["status"],
            "NOT_FOUND_UNDER_SEARCHED_ROOTS",
        )
        self.assertEqual(
            report["conclusion"],
            "NOT_FOUND_UNDER_SEARCHED_ROOTS",
        )

    def test_runtime_bootstrap_uses_content_verified_console(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "PFC900"
            exe_dir = root / "exe64"
            exe_dir.mkdir(parents=True)
            console = exe_dir / "pfc2d9_console.exe"
            console.write_bytes(b"PFC2D Console Terminal")
            found = discover_consoles(root)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["dimension"], 2)
        self.assertEqual(found[0]["name"], "pfc2d9_console.exe")

    def test_runtime_bootstrap_honors_install_root_override(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            previous = os.environ.get("PFC_INSTALL_ROOT")
            os.environ["PFC_INSTALL_ROOT"] = temp
            try:
                self.assertEqual(default_install_root(), Path(temp))
            finally:
                if previous is None:
                    os.environ.pop("PFC_INSTALL_ROOT", None)
                else:
                    os.environ["PFC_INSTALL_ROOT"] = previous


if __name__ == "__main__":
    unittest.main()
