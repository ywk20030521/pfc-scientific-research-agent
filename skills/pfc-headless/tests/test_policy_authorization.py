from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

from pfc_headless.policy_authorization import authorize  # noqa: E402


class PolicyAuthorizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_boundary = os.environ.get("PFC_EXECUTION_BOUNDARY")
        self._old_roots = os.environ.get("PFC_PROJECT_ROOTS")
        os.environ["PFC_EXECUTION_BOUNDARY"] = str(
            ROOT / "config" / "policies" / "execution_boundary.json"
        )

    def tearDown(self) -> None:
        for name, old in (
            ("PFC_EXECUTION_BOUNDARY", self._old_boundary),
            ("PFC_PROJECT_ROOTS", self._old_roots),
        ):
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old

    def test_external_project_requires_explicit_root(self) -> None:
        project = Path(tempfile.mkdtemp())
        args = SimpleNamespace(
            domain="run",
            command="prepare",
            project=str(project),
            instance_id="pfc3d_9001",
            run_id="r1",
        )
        with self.assertRaisesRegex(Exception, "PFC_PROJECT_ROOTS"):
            authorize(args)

        os.environ["PFC_PROJECT_ROOTS"] = str(project.parent)
        grant = authorize(args)
        self.assertEqual(grant["instance_id"], "pfc3d_9001")

    def test_plugin_directory_is_not_a_project_root(self) -> None:
        os.environ["PFC_PROJECT_ROOTS"] = str(ROOT)
        args = SimpleNamespace(
            domain="run",
            command="prepare",
            project=str(ROOT),
            instance_id="pfc3d_9001",
            run_id="r1",
        )
        with self.assertRaisesRegex(Exception, "POLICY_DENIED"):
            authorize(args)


if __name__ == "__main__":
    unittest.main()
