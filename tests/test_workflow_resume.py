from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pfc_gateway  # noqa: E402
from pfc_plugin.discovery import (  # noqa: E402
    DiscoveryError,
    REF_FILENAME,
    resolve_workflow,
)


@contextmanager
def isolated_environment(temp: str):
    keys = {
        "PFC_WORKFLOW_INTEGRITY_KEY_FILE": str(Path(temp) / "workflow.key"),
        "PFC_WORKFLOW_DIR": "",
        "PFC_PROJECT_ROOTS": str(Path(temp) / "project_roots"),
        "CODEBUDDY_PROJECT_DIR": "",
        "CLAUDE_PROJECT_DIR": "",
        "CODEX_PROJECT_DIR": "",
        "WORKSPACE": "",
        "CD": str(Path(temp) / "cwd"),
    }
    with mock.patch.dict(os.environ, keys, clear=False):
        yield


class WorkflowResumeTests(unittest.TestCase):
    def test_create_writes_pointer_and_resume_discovers_it(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            state_dir = Path(temp) / "pfc_workflow"
            gateway = pfc_gateway.Gateway()
            created = gateway.workflow_create({
                "state_dir": str(state_dir),
                "project_id": "p1",
            })
            self.assertEqual(created["status"], "PASS")
            pointer = Path(temp) / REF_FILENAME
            self.assertTrue(pointer.is_file())
            self.assertEqual(
                json.loads(pointer.read_text(encoding="utf-8"))[
                    "workflow_dir"
                ],
                str(state_dir.resolve()),
            )

            resumed = gateway.workflow_resume({
                "workspace_dir": temp,
            })
            self.assertEqual(resumed["status"], "PASS")
            self.assertEqual(resumed["discovery"]["project_id"], "p1")
            self.assertEqual(
                resumed["discovery"]["state_dir"],
                str(state_dir.resolve()),
            )
            self.assertTrue(
                resumed["discovery"]["source"].startswith(
                    "workspace-pointer:"
                )
            )
            self.assertEqual(
                resumed["workflow"]["state"],
                "PROJECT_READY",
            )
            self.assertIn("stage_handoff", resumed)

    def test_multiple_projects_require_an_explicit_choice(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            state_dir = Path(temp) / "pfc_workflow"
            gateway = pfc_gateway.Gateway()
            for project_id in ("p1", "p2"):
                gateway.workflow_create({
                    "state_dir": str(state_dir),
                    "project_id": project_id,
                })
            ambiguous = gateway.workflow_resume({"workspace_dir": temp})
            self.assertEqual(ambiguous["status"], "FAIL")
            self.assertEqual(
                ambiguous["error"],
                "WORKFLOW_PROJECT_AMBIGUOUS",
            )
            self.assertEqual(ambiguous["project_ids"], ["p1", "p2"])

            selected = gateway.workflow_resume({
                "workspace_dir": temp,
                "project_id": "p2",
            })
            self.assertEqual(selected["status"], "PASS")
            self.assertEqual(selected["discovery"]["project_id"], "p2")

            missing = gateway.workflow_resume({
                "workspace_dir": temp,
                "project_id": "p3",
            })
            self.assertEqual(missing["error"], "WORKFLOW_PROJECT_NOT_FOUND")

    def test_plugin_root_state_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            with self.assertRaises(DiscoveryError) as caught:
                resolve_workflow(state_dir=str(ROOT / "workflow-state"))
            self.assertEqual(
                caught.exception.code,
                "WORKFLOW_DIR_INSIDE_PLUGIN_ROOT",
            )

    def test_unsigned_record_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            state_dir = Path(temp) / "state"
            (state_dir / "workflows").mkdir(parents=True)
            (state_dir / "workflows" / "p1.json").write_text(
                json.dumps({"project_id": "p1", "state": "PROJECT_READY"}),
                encoding="utf-8",
            )
            with self.assertRaises(DiscoveryError) as caught:
                resolve_workflow(state_dir=str(state_dir), project_id="p1")
            self.assertEqual(
                caught.exception.code,
                "WORKFLOW_RECORD_UNTRUSTED",
            )

    def test_invalid_environment_override_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp, isolated_environment(temp):
            os.environ["PFC_WORKFLOW_DIR"] = str(Path(temp) / "missing")
            with self.assertRaises(DiscoveryError) as caught:
                resolve_workflow()
            self.assertEqual(
                caught.exception.code,
                "PFC_WORKFLOW_DIR_INVALID",
            )


if __name__ == "__main__":
    unittest.main()
