from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

from pfc_headless.common import HeadlessError  # noqa: E402
from pfc_headless.policy_authorization import authorize  # noqa: E402


class ExecutionBoundaryPolicyTests(unittest.TestCase):
    def test_json_and_yaml_policy_are_semantically_equal(self) -> None:
        from pfc_headless.policy_authorization import _load_policy

        _, _, _ = _load_policy()

    def test_run_start_is_inside_the_standing_boundary(self) -> None:
        policy = json.loads(
            (ROOT / "config" / "policies" / "execution_boundary.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertIn("run.start", policy["allowed_internal_operations"])
        self.assertNotIn("requirements", policy)
        self.assertNotIn("operations", policy.get("authorized") or {})

    def test_run_start_authorizes_under_an_explicit_project_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            previous = os.environ.get("PFC_PROJECT_ROOTS")
            os.environ["PFC_PROJECT_ROOTS"] = temp
            try:
                grant = authorize(
                    SimpleNamespace(
                        domain="run",
                        command="start",
                        project=str(project),
                        instance_id=None,
                    )
                )
            finally:
                if previous is None:
                    os.environ.pop("PFC_PROJECT_ROOTS", None)
                else:
                    os.environ["PFC_PROJECT_ROOTS"] = previous
        self.assertEqual(grant["operation"], "run.start")

    def test_workflow_dir_alone_does_not_authorize_a_project(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            previous_roots = os.environ.get("PFC_PROJECT_ROOTS")
            previous_workflow = os.environ.get("PFC_WORKFLOW_DIR")
            os.environ.pop("PFC_PROJECT_ROOTS", None)
            os.environ["PFC_WORKFLOW_DIR"] = str(project / "workflow")
            try:
                with self.assertRaisesRegex(
                    HeadlessError,
                    "outside configured roots",
                ):
                    authorize(
                        SimpleNamespace(
                            domain="run",
                            command="start",
                            project=str(project),
                            instance_id=None,
                        )
                    )
            finally:
                if previous_roots is None:
                    os.environ.pop("PFC_PROJECT_ROOTS", None)
                else:
                    os.environ["PFC_PROJECT_ROOTS"] = previous_roots
                if previous_workflow is None:
                    os.environ.pop("PFC_WORKFLOW_DIR", None)
                else:
                    os.environ["PFC_WORKFLOW_DIR"] = previous_workflow


if __name__ == "__main__":
    unittest.main()
