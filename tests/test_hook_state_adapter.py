from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

from pfc_plugin.runtime import WorkflowStore  # noqa: E402
import _host  # noqa: E402
import bridge_probe  # noqa: E402
import prompt_gate  # noqa: E402
import stop_guard  # noqa: E402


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

    def test_legacy_task_view_cannot_shadow_signed_workflow(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        legacy = state_dir / "state" / "workflow.json"
        legacy.parent.mkdir()
        legacy.write_text(
            json.dumps({
                "task": {
                    "current_stage": "P4",
                    "stage_status": {"P4": "BLOCKED"},
                    "decisions": [],
                }
            }),
            encoding="utf-8",
        )
        os.environ["PFC_WORKFLOW_DIR"] = str(state_dir)
        payload = _host.load_workflow_payload()
        self.assertEqual(payload["task"]["canonical_state"], "PROJECT_READY")
        self.assertEqual(payload["task"]["current_stage"], "P1")

    def test_blocked_state_does_not_enter_p4_plot_gate(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        store.advance("BLOCKED")
        with mock.patch.object(bridge_probe, "pending_connections", return_value=[]):
            question = stop_guard.compute_block(state_dir)
        self.assertIsNone(question)

    def test_canonical_state_merges_decisions_from_it_ledger(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        store = WorkflowStore(state_dir, project_id="p1", root=ROOT)
        store.create()
        store.advance("BLOCKED")
        ledger = state_dir / "p1_decisions.json"
        ledger.write_text(
            json.dumps({
                "research_task": {
                    "decisions": [{
                        "topic": "P4.绘图授权",
                        "status": "CONFIRMED",
                        "user_response": {
                            "content": "不授权绘图",
                            "confirmed": True,
                        },
                    }]
                }
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        payload = _host.load_workflow_payload(state_dir)
        self.assertEqual(
            payload["task"]["decisions"][0]["topic"],
            "P4.绘图授权",
        )
        self.assertEqual(
            Path(payload["task"]["decision_ledger"]).resolve(),
            ledger.resolve(),
        )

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

    def test_non_research_prompt_skips_workflow_discovery(self) -> None:
        output = io.StringIO()
        with mock.patch.object(
            prompt_gate._host,
            "workflow_dir",
            side_effect=AssertionError("workflow discovery must stay lazy"),
        ), mock.patch.object(
            prompt_gate._host,
            "marker",
            side_effect=AssertionError("log marker must stay lazy"),
        ), mock.patch(
            "sys.stdin",
            io.StringIO('{"user_prompt":"你好"}'),
        ), redirect_stdout(output):
            self.assertEqual(prompt_gate.main(), 0)
        self.assertEqual(json.loads(output.getvalue()), {"decision": "allow"})

    def test_research_prompt_resolves_workflow_directory_once(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        output = io.StringIO()
        with mock.patch.object(
            prompt_gate._host,
            "workflow_dir",
            return_value=state_dir,
        ) as workflow_dir, mock.patch.object(
            prompt_gate._host,
            "load_workflow_payload",
            return_value=None,
        ), mock.patch.object(
            prompt_gate._host,
            "marker",
            return_value=state_dir / "prompt_gate.log",
        ), mock.patch(
            "sys.stdin",
            io.StringIO('{"user_prompt":"PFC 建模"}'),
        ), redirect_stdout(output):
            self.assertEqual(prompt_gate.main(), 0)
        workflow_dir.assert_called_once_with()
        result = json.loads(output.getvalue())
        self.assertIn("PFC_PROMPT_GATE", result["systemMessage"])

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
