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
import prompt_gate  # noqa: E402
import scope_gate  # noqa: E402
import session_start  # noqa: E402
import stop_guard  # noqa: E402


class ScopeGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(
            Path(self.key_temp.name) / "workflow-state.key"
        )
        self.sessions = []

    def tearDown(self) -> None:
        for session in self.sessions:
            scope_gate.deactivate_scope(session)
        os.environ.pop("PFC_WORKFLOW_DIR", None)
        os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
        self.key_temp.cleanup()

    def _session(self, session_id: str) -> dict:
        session = {"session_id": session_id}
        self.sessions.append(session)
        return session

    def test_generic_questions_do_not_enter_pfc_scope(self) -> None:
        prompts = (
            "控制地压和支护方法是否是一个问题",
            "我的模型有问题吗",
            "这个参数怎么调",
            "实验结果是什么",
            "岩石力学中的强度理论",
            "帮我写个周报",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertFalse(scope_gate.is_pfc_scope(prompt))
                self.assertIsNone(
                    prompt_gate.build_gate_message(
                        prompt,
                        workflow_directory=Path(tempfile.mkdtemp()),
                    )
                )

    def test_pfc_anchors_enter_scope(self) -> None:
        prompts = (
            "用 PFC2D 做单轴压缩标定",
            "PFC 仿真继续执行",
            "颗粒流模拟参数",
            "离散元试样参数标定",
            "itasca-mcp 启动失败怎么办",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertTrue(scope_gate.is_pfc_scope(prompt))

    def test_session_start_is_content_blind_and_neutral(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        WorkflowStore(state_dir, project_id="p1", root=ROOT).create()
        self.assertEqual(session_start.build_context(state_dir), "")
        env = os.environ.copy()
        env["PFC_WORKFLOW_DIR"] = str(state_dir)
        process = subprocess.run(
            [sys.executable, str(ROOT / "hooks" / "session_start.py")],
            input="{}",
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        payload = json.loads(process.stdout)
        self.assertEqual(
            payload["hookSpecificOutput"]["hookEventName"],
            "SessionStart",
        )
        self.assertEqual(
            payload["hookSpecificOutput"]["additionalContext"],
            "",
        )

    def test_gate_does_not_discover_workflow_for_screenshot_prompt(self) -> None:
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
            io.StringIO(json.dumps({
                "user_prompt": "控制地压和支护方法是否是一个问题",
                "session_id": "lazy-check",
            }, ensure_ascii=False)),
        ), redirect_stdout(output):
            self.assertEqual(prompt_gate.main(), 0)
        self.assertEqual(json.loads(output.getvalue()), {"decision": "allow"})

    def test_scope_binds_stop_hook_until_unrelated_prompt(self) -> None:
        state_dir = Path(tempfile.mkdtemp())
        WorkflowStore(state_dir, project_id="p1", root=ROOT).create()
        session = self._session("scope-stop-test")
        self.assertEqual(
            prompt_gate.classify_prompt({
                "user_prompt": "PFC 建模",
                **session,
            }),
            "PFC 建模",
        )
        self.assertTrue(scope_gate.is_scope_active(session))
        self.assertIsNotNone(stop_guard.block_for_hook(session, state_dir))

        self.assertIsNone(
            prompt_gate.classify_prompt({
                "user_prompt": "帮我写个周报",
                **session,
            })
        )
        self.assertFalse(scope_gate.is_scope_active(session))
        self.assertIsNone(stop_guard.block_for_hook(session, state_dir))

    def test_exit_request_deactivates_scope(self) -> None:
        session = self._session("scope-exit-test")
        prompt_gate.classify_prompt({"user_prompt": "PFC 建模", **session})
        self.assertTrue(scope_gate.is_scope_active(session))
        self.assertTrue(scope_gate.is_exit_request("退出 PFC 工作流"))
        self.assertFalse(scope_gate.is_pfc_scope("退出 PFC 工作流"))
        self.assertIsNone(
            prompt_gate.classify_prompt({
                "user_prompt": "退出 PFC 工作流",
                **session,
            })
        )
        self.assertFalse(scope_gate.is_scope_active(session))

    def test_gemini_before_agent_uses_scope_gate(self) -> None:
        env = os.environ.copy()
        env["PFC_WORKFLOW_DIR"] = str(Path(tempfile.mkdtemp()) / "no-workflow")
        script = ROOT / "hooks" / "gemini" / "before_agent.py"
        session_id = "gemini-scope-test"
        self.sessions.append({"session_id": session_id})

        neutral = subprocess.run(
            [sys.executable, "-X", "utf8", str(script)],
            input=json.dumps({"prompt": "你好", "session_id": session_id}),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        self.assertEqual(json.loads(neutral.stdout), {})

        scoped = subprocess.run(
            [sys.executable, "-X", "utf8", str(script)],
            input=json.dumps({"prompt": "PFC 建模", "session_id": session_id}),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        payload = json.loads(scoped.stdout)
        self.assertIn(
            "PFC_PROMPT_GATE",
            payload["hookSpecificOutput"]["additionalContext"],
        )


if __name__ == "__main__":
    unittest.main()
