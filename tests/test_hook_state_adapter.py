from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

from pfc_plugin.runtime import WorkflowStore  # noqa: E402
import _host  # noqa: E402
import bridge_probe  # noqa: E402


class HookStateAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
            Path(self.key_temp.name) / "workflow-state.key"
        )

    def tearDown(self) -> None:
        os.environ.pop("PFC_WORKFLOW_DIR", None)
        os.environ.pop("PFC_PROJECT_ROOTS", None)
        os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
        self.key_temp.cleanup()

    def test_canonical_workflow_is_visible_to_hooks(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        os.environ["PFC_WORKFLOW_DIR"] = str(state_dir)
        payload = _host.load_workflow_payload()
        self.assertIsNotNone(payload)
        self.assertEqual(payload["task"]["current_stage"], "P1")
        self.assertEqual(payload["task"]["canonical_state"], "PROJECT_READY")

    def test_bridge_probe_scans_configured_external_project(self) -> None:
        workspace = Path(tempfile.mkdtemp())
        project = workspace / "p1"
        instance = project / "instances" / "pfc3d_9001"
        instance.mkdir(parents=True)
        (instance / "instance.json").write_text(
            json.dumps({"state": "READY", "pid": 1}),
            encoding="utf-8",
        )
        os.environ["PFC_PROJECT_ROOTS"] = str(workspace)
        pending = bridge_probe.pending_connections()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["instance_id"], "pfc3d_9001")

    def test_unsigned_completed_workflow_is_rejected(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        workflows = state_dir / "workflows"
        workflows.mkdir()
        (workflows / "evil.json").write_text(
            json.dumps({
                "schema_version": "1.0.0",
                "project_id": "attacker",
                "state": "REPORT_READY",
                "objects": {},
                "assertions": {},
                "history": [],
            }),
            encoding="utf-8",
        )
        os.environ["PFC_WORKFLOW_DIR"] = str(state_dir)
        with self.assertRaisesRegex(Exception, "integrity"):
            _host.load_workflow_payload()

    def test_stop_hook_fails_closed_on_unsigned_state(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        workflows = state_dir / "workflows"
        workflows.mkdir()
        (workflows / "evil.json").write_text(
            json.dumps({
                "schema_version": "1.0.0",
                "project_id": "attacker",
                "state": "REPORT_READY",
                "objects": {},
                "assertions": {},
                "history": [],
            }),
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["PFC_WORKFLOW_DIR"] = str(state_dir)
        process = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "hooks" / "stop_guard.py")],
            input="{}",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            cwd=str(state_dir),
            env=env,
            timeout=20,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["decision"], "block")
        self.assertIn("完整性校验失败", result["reason"])


if __name__ == "__main__":
    unittest.main()
