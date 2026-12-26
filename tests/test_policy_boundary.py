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



class ParallelRuntimeBoundaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_boundary = os.environ.pop("PFC_EXECUTION_BOUNDARY", None)
        self._old_roots = os.environ.get("PFC_PROJECT_ROOTS")
        self.temp = tempfile.TemporaryDirectory()
        os.environ["PFC_PROJECT_ROOTS"] = self.temp.name

    def tearDown(self) -> None:
        if self._old_boundary is not None:
            os.environ["PFC_EXECUTION_BOUNDARY"] = self._old_boundary
        if self._old_roots is None:
            os.environ.pop("PFC_PROJECT_ROOTS", None)
        else:
            os.environ["PFC_PROJECT_ROOTS"] = self._old_roots
        self.temp.cleanup()

    def _args(self, instance_id, **extra):
        return SimpleNamespace(
            domain=extra.pop("domain", "instance"),
            command=extra.pop("command", "start"),
            project=self.temp.name,
            instance_id=instance_id,
            **extra,
        )

    def test_parallel_default_runtime_ids_accepted(self) -> None:
        for port in (9001, 9002, 9003, 9004, 9011, 9999):
            for prefix in ("pfc3d_", "pfc2d_"):
                iid = f"{prefix}{port}"
                grant = authorize(self._args(iid, port=port))
                self.assertEqual(grant["instance_id"], iid)
                self.assertEqual(grant["port"], port)

    def test_out_of_range_and_malformed_runtime_ids_denied(self) -> None:
        for iid in (
            "pfc3d_8999",
            "pfc3d_10000",
            "pfc3d_0",
            "pfc3d_9001_extra",
            "pfc3d_abc",
            "pfc3d_9002x",
            "pfc4d_9002",
            "pfc3d_9002/evil",
            "random_instance",
        ):
            with self.assertRaisesRegex(HeadlessError, "POLICY_DENIED"):
                authorize(self._args(iid, port=9002))

    def test_port_mismatch_between_ranged_id_and_port_denied(self) -> None:
        with self.assertRaisesRegex(HeadlessError, "does not match --port"):
            authorize(self._args("pfc3d_9002", port=9003))
        with self.assertRaisesRegex(HeadlessError, "invalid --port"):
            authorize(self._args("pfc3d_9002", port=70000))

    def test_instance_start_without_instance_id_still_denied(self) -> None:
        with self.assertRaisesRegex(HeadlessError, "requires an authorized --instance-id"):
            authorize(self._args(None, port=9002))

    def test_project_root_and_plugin_root_checks_unchanged(self) -> None:
        with self.assertRaisesRegex(HeadlessError, "outside configured roots"):
            args = self._args("pfc3d_9002", port=9002)
            args.project = tempfile.mkdtemp()
            authorize(args)

    def test_yaml_and_json_mirrors_have_parallel_rules(self) -> None:
        import yaml

        data = json.loads(
            (ROOT / "config" / "policies" / "execution_boundary.json").read_text(encoding="utf-8")
        )
        mirror = yaml.safe_load(
            (ROOT / "config" / "policies" / "execution_boundary.yaml").read_text(encoding="utf-8")
        )
        self.assertEqual(data, mirror)
        self.assertEqual(len(data["authorized"]["pfc_runtime_port_ranges"]), 2)

if __name__ == "__main__":
    unittest.main()
