from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pfc_gateway  # noqa: E402
from pfc_plugin.ask_user import AskUserError, build_host_form, run_ask_user  # noqa: E402
from pfc_plugin.decision_ledger import DecisionLedgerStore  # noqa: E402
from pfc_plugin.host_questions import resolve_host_question_transport  # noqa: E402


Elicitor = Callable[[str, dict[str, Any], int], dict[str, Any]]


def fixed_elicitor(
    action: str,
    content: dict[str, Any] | None = None,
) -> Elicitor:
    def elicit(
        _message: str,
        _schema: dict[str, Any],
        _timeout: int,
    ) -> dict[str, Any]:
        response: dict[str, Any] = {"action": action}
        if content is not None:
            response["content"] = content
        return response

    return elicit


class JsonRpcHost:
    def __init__(
        self,
        state_dir: str,
        capabilities: dict[str, Any] | None = None,
    ) -> None:
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "start_gateway.py")],
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self.request_id = 0
        initialized = self.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": (
                    {"elicitation": {}}
                    if capabilities is None
                    else capabilities
                ),
                "clientInfo": {"name": "native-panel-test", "version": "1.0.0"},
            },
        )
        if initialized.get("error"):
            raise RuntimeError(initialized["error"])
        self.send({
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        })
        self.state_dir = state_dir

    def send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def read(self) -> dict[str, Any]:
        assert self.process.stdout is not None
        line = self.process.stdout.readline()
        if not line:
            stderr = self.process.stderr.read() if self.process.stderr else ""
            raise RuntimeError(f"Gateway closed stdout: {stderr}")
        return json.loads(line)

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.request_id += 1
        request_id = self.request_id
        self.send({
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        })
        response = self.read()
        if response.get("id") != request_id:
            raise AssertionError(f"Unexpected JSON-RPC response: {response}")
        return response

    def call_ask_user(
        self,
        request_id: int,
        title: str,
        *,
        fallback: str | None = None,
    ) -> None:
        arguments = {
            "task_id": f"ask-{request_id}",
            "state_dir": self.state_dir,
            "interaction_id": f"ask-{request_id}",
            "questions": [{
                "id": f"card-{request_id}",
                "title": title,
                "prompt": f"Decide {title}",
                "options": [{"label": "Proceed"}, {"label": "Hold"}],
            }],
            "timeout_seconds": 5,
        }
        if fallback is not None:
            arguments["fallback"] = fallback
        self.send({
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {
                "name": "ask_user",
                "arguments": arguments,
            },
        })

    def close(self) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)
        if self.process.stdout:
            self.process.stdout.close()
        if self.process.stderr:
            self.process.stderr.close()


class AskUserNativePanelTests(unittest.TestCase):
    def test_every_bundled_skill_uses_the_shared_native_tool(self) -> None:
        surfaces = [
            ROOT / "SKILL.md",
            *[
                ROOT / "skills" / name / "SKILL.md"
                for name in (
                    "pfc-interaction",
                    "pfc-headless",
                    "pfc-research-evidence",
                    "pfc-calibration-validation",
                    "pfc-scientific-visualization",
                )
            ],
        ]
        for surface in surfaces:
            with self.subTest(surface=str(surface)):
                text = surface.read_text(encoding="utf-8")
                self.assertIn("ask_user", text)
                self.assertIn("native", text.lower())

    def test_factory_builds_native_form_and_round_trips_card_value(self) -> None:
        form = build_host_form({
            "factory": "hl_launch_path",
            "factory_args": {},
        })
        schema = form["requestedSchema"]
        self.assertEqual(
            schema["properties"]["q0"]["enum"],
            ["Console 无头启动", "GUI 手动启动"],
        )
        self.assertEqual(
            form["metadata"][0]["option_map"]["Console 无头启动"],
            "console",
        )

        with tempfile.TemporaryDirectory() as temp:
            result = run_ask_user(
                {
                    "factory": "hl_launch_path",
                    "interaction_id": "native-panel-01",
                    "state_dir": temp,
                    "timeout_seconds": 10,
                },
                elicitor=fixed_elicitor(
                    "accept",
                    {"q0": "Console 无头启动"},
                ),
            )
            persisted = Path(result["result_path"])
            self.assertTrue(persisted.is_file())
            persisted_payload = json.loads(
                persisted.read_text(encoding="utf-8")
            )
        self.assertEqual(result["outcome"], "completed")
        self.assertEqual(result["panel"]["transport"], "mcp-elicitation")
        self.assertEqual(result["panel"]["tool"], "host-elicitation")
        self.assertEqual(
            result["answers_by_card_id"]["hl_launch_path"],
            "console",
        )
        self.assertEqual(
            persisted_payload["answers_by_card_id"]["hl_launch_path"],
            "console",
        )

    def test_custom_text_is_returned_verbatim(self) -> None:
        result = run_ask_user(
            {
                "questions": [{
                    "id": "custom",
                    "title": "Custom",
                    "prompt": "Choose or enter a condition",
                    "options": [{"label": "A"}, {"label": "B"}],
                }],
            },
            elicitor=fixed_elicitor(
                "accept",
                {"q0": "A", "q0_other": "采用用户自己的工况"},
            ),
        )
        self.assertEqual(
            result["answers"][0]["value"],
            "采用用户自己的工况",
        )
        self.assertEqual(
            result["answers_by_card_id"]["custom"],
            "采用用户自己的工况",
        )

    def test_multi_select_maps_boolean_fields_to_values(self) -> None:
        result = run_ask_user(
            {
                "questions": [{
                    "id": "channels",
                    "title": "Channels",
                    "prompt": "Select measured channels",
                    "multiSelect": True,
                    "options": [
                        {"label": "Stress", "value": "stress"},
                        {"label": "Strain", "value": "strain"},
                    ],
                }],
            },
            elicitor=fixed_elicitor(
                "accept",
                {"q0_option_0": False, "q0_option_1": True},
            ),
        )
        answer = result["answers"][0]
        self.assertEqual(answer["selected_options"], ["Strain"])
        self.assertEqual(answer["value"], ["strain"])
        self.assertEqual(
            result["answers_by_card_id"]["channels"],
            ["strain"],
        )

    def test_decline_and_cancel_remain_distinct(self) -> None:
        request = {
            "questions": [{
                "id": "confirm",
                "title": "Confirm",
                "prompt": "Proceed?",
                "options": [{"label": "Yes"}, {"label": "No"}],
            }],
        }
        declined = run_ask_user(
            request,
            elicitor=fixed_elicitor("decline"),
        )
        cancelled = run_ask_user(
            request,
            elicitor=fixed_elicitor("cancel"),
        )
        self.assertEqual(declined["outcome"], "rejected")
        self.assertEqual(cancelled["outcome"], "cancelled")
        self.assertEqual(declined["answers_by_card_id"], {})
        self.assertEqual(cancelled["answers_by_card_id"], {})

    def test_gateway_uses_injected_native_elicitor(self) -> None:
        gateway = pfc_gateway.Gateway()
        gateway.elicitor = fixed_elicitor("accept", {"q0": "Proceed"})
        result = gateway.call_tool("ask_user", {
            "task_id": "ask-user-test",
            "questions": [{
                "id": "confirm",
                "title": "Confirm",
                "prompt": "Proceed with the metric run?",
                "options": [
                    {"label": "Proceed", "description": "Start"},
                    {"label": "Hold", "description": "Do not start"},
                ],
            }],
            "timeout_seconds": 10,
        })
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(
            result["result"]["answers"][0]["selected_option"],
            "Proceed",
        )
        self.assertEqual(
            result["result"]["panel"]["transport"],
            "mcp-elicitation",
        )

    def test_json_rpc_host_round_trip_and_concurrent_agent_panels(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            host = JsonRpcHost(temp)
            try:
                host.call_ask_user(2, "Agent A")
                host.call_ask_user(3, "Agent B")
                first = host.read()
                second = host.read()
                panels = {
                    str(message["id"]): message
                    for message in (first, second)
                }
                self.assertEqual(len(panels), 2)
                for request_id, message in panels.items():
                    self.assertTrue(request_id.startswith("srv-"))
                    self.assertEqual(message["method"], "elicitation/create")
                    self.assertEqual(message["params"]["mode"], "form")
                    host.send({
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "action": "accept",
                            "content": {"q0": "Proceed"},
                        },
                    })
                responses = [host.read(), host.read()]
                by_request = {
                    response["id"]: response for response in responses
                }
                self.assertEqual(set(by_request), {2, 3})
                for response in by_request.values():
                    structured = response["result"]["structuredContent"]
                    self.assertEqual(structured["status"], "PASS")
                    self.assertEqual(
                        structured["result"]["outcome"],
                        "completed",
                    )
            finally:
                host.close()

    def test_json_rpc_host_without_elicitation_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            host = JsonRpcHost(temp, capabilities={})
            try:
                host.call_ask_user(2, "Unsupported host", fallback="fail")
                response = host.read()
                structured = response["result"]["structuredContent"]
                self.assertEqual(response["result"]["isError"], True)
                self.assertEqual(structured["status"], "FAIL")
                self.assertEqual(
                    structured["result"]["error"],
                    "ASK_USER_HOST_UNSUPPORTED",
                )
            finally:
                host.close()

    def test_json_rpc_host_without_elicitation_returns_agent_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            host = JsonRpcHost(temp, capabilities={})
            try:
                host.call_ask_user(2, "Host fallback")
                response = host.read()
                envelope = response["result"]["structuredContent"]
                result = envelope["result"]
                self.assertEqual(response["result"]["isError"], False)
                self.assertEqual(envelope["status"], "PASS")
                self.assertEqual(result["status"], "PASS")
                self.assertEqual(result["outcome"], "host_handoff")
                self.assertFalse(result["panel"]["native_panel_opened"])
                self.assertEqual(result["panel"]["transport"], "chat")
                self.assertIsNone(result["host_handoff"]["host_action"])
                self.assertFalse(result["decision_recorded"])
                self.assertEqual(result["answers"], [])
                self.assertEqual(result["answers_by_card_id"], {})
                self.assertTrue(Path(result["pending_path"]).is_file())
                self.assertFalse(
                    (Path(temp) / "ask_user_results" / "ask-2.json").exists()
                )
                self.assertFalse(
                    (Path(temp) / "state" / "decision_ledger.json").exists()
                )
            finally:
                host.close()

    def test_host_error_is_not_silently_converted_to_agent_handoff(self) -> None:
        def failing_elicitor(
            _message: str,
            _schema: dict[str, Any],
            _timeout: int,
        ) -> dict[str, Any]:
            raise AskUserError("ASK_USER_HOST_ERROR", "host policy failed")

        with self.assertRaisesRegex(AskUserError, "host policy failed"):
            run_ask_user(
                {
                    "questions": [{
                        "id": "confirm",
                        "title": "Confirm",
                        "prompt": "Proceed?",
                        "options": [{"label": "Yes"}, {"label": "No"}],
                    }],
                },
                elicitor=failing_elicitor,
            )

    def test_agent_fallback_bypasses_elicitation(self) -> None:
        called = False

        def should_not_run(
            _message: str,
            _schema: dict[str, Any],
            _timeout: int,
        ) -> dict[str, Any]:
            nonlocal called
            called = True
            return {"action": "cancel"}

        result = run_ask_user(
            {
                "fallback": "agent",
                "questions": [{
                    "id": "confirm",
                    "title": "Confirm",
                    "prompt": "Proceed?",
                    "options": [{"label": "Yes"}, {"label": "No"}],
                }],
            },
            elicitor=should_not_run,
        )
        self.assertFalse(called)
        self.assertEqual(result["outcome"], "host_handoff")
        self.assertFalse(result["panel"]["native_panel_opened"])

    def test_claude_handoff_builds_native_ask_user_question_payload(self) -> None:
        result = run_ask_user(
            {
                "fallback": "agent",
                "questions": [{
                    "id": "launch",
                    "title": "P3 启动路径选择",
                    "prompt": "下一步应如何连接 PFC？",
                    "stage_id": "P3",
                    "options": [
                        {"label": "Console 无头启动", "value": "console"},
                        {"label": "GUI 手动启动", "value": "gui"},
                    ],
                }],
            },
            elicitor=None,
            host_context={
                "client_info": {"name": "claude-code", "version": "2.0.0"},
                "capability_keys": [],
            },
        )
        self.assertEqual(result["panel"]["transport"], "agent-handoff")
        self.assertEqual(result["panel"]["host_tool"], "AskUserQuestion")
        action = result["host_handoff"]["host_action"]
        self.assertIsNotNone(action)
        self.assertEqual(action["tool"], "AskUserQuestion")
        shaped = action["arguments"]["questions"][0]
        self.assertEqual(shaped["header"], "P3")
        self.assertEqual(shaped["question"], "下一步应如何连接 PFC？")
        self.assertEqual(
            [option["label"] for option in shaped["options"]],
            ["Console 无头启动", "GUI 手动启动"],
        )
        self.assertIn("workflow_decide", result["host_handoff"]["instruction"])

    def test_option_overflow_routes_to_chat_instead_of_truncating(self) -> None:
        result = run_ask_user(
            {
                "fallback": "agent",
                "questions": [{
                    "id": "many",
                    "title": "Too many options",
                    "prompt": "Pick one",
                    "options": [
                        {"label": "A"}, {"label": "B"},
                        {"label": "C"}, {"label": "D"}, {"label": "E"},
                    ],
                }],
            },
            elicitor=None,
            host_context={
                "client_info": {"name": "claude-code"},
                "capability_keys": [],
            },
        )
        self.assertEqual(result["panel"]["transport"], "chat")
        self.assertIsNone(result["host_handoff"]["host_action"])
        self.assertEqual(
            result["host_handoff"]["host_action_error"],
            "ASK_USER_OPTIONS_OVERFLOW",
        )

    def test_vendor_elicitation_capability_key_is_recognized(self) -> None:
        resolution = resolve_host_question_transport({
            "client_info": {"name": "workbuddy"},
            "capability_keys": ["mcpServerOpenaiFormElicitation"],
        })
        self.assertEqual(resolution["transport"], "mcp-elicitation")
        self.assertEqual(resolution["host_id"], "workbuddy")

    def test_unknown_host_without_agent_tool_uses_chat(self) -> None:
        result = run_ask_user(
            {
                "fallback": "agent",
                "questions": [{
                    "title": "Confirm",
                    "prompt": "Proceed?",
                    "options": [{"label": "Yes"}, {"label": "No"}],
                }],
            },
            elicitor=None,
            host_context={
                "client_info": {"name": "unknown-terminal"},
                "capability_keys": [],
            },
        )
        self.assertEqual(result["panel"]["transport"], "chat")
        self.assertIsNone(result["host_handoff"]["host_action"])

    def test_ask_user_opens_the_pending_decision_it_returns(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            result = run_ask_user(
                {
                    "fallback": "agent",
                    "state_dir": temp,
                    "project_id": "p1",
                    "topic": "P1.研究对象",
                    "interaction_id": "pending-01",
                    "questions": [{
                        "id": "subject",
                        "title": "研究对象",
                        "prompt": "选择研究载体",
                        "options": [{"label": "岩样 A"}, {"label": "岩样 B"}],
                    }],
                },
                elicitor=None,
            )
            self.assertTrue(result["decision_pending"])
            store = DecisionLedgerStore(temp, "p1")
            ledger = store.load()
            decision = ledger["research_task"]["decisions"][0]
            self.assertEqual(decision["interaction_id"], "pending-01")
            self.assertEqual(decision["status"], "OPEN")
            answered = store.answer(
                interaction_id="pending-01",
                response="岩样 A",
            )
            self.assertEqual(answered["decision"]["status"], "CONFIRMED")

    def test_invalid_fallback_mode_is_rejected(self) -> None:
        self.assertEqual(
            pfc_gateway.validate_tool_arguments(
                "ask_user",
                {
                    "task_id": "x",
                    "questions": [{"prompt": "x"}],
                    "fallback": "browser",
                },
            ),
            "ASK_USER_FALLBACK_INVALID",
        )

    def test_one_question_source_is_required(self) -> None:
        with self.assertRaisesRegex(
            AskUserError,
            "Provide questions, cards, or factory",
        ):
            run_ask_user({}, elicitor=fixed_elicitor("cancel"))
        self.assertEqual(
            pfc_gateway.validate_tool_arguments(
                "ask_user",
                {"task_id": "x"},
            ),
            "ASK_USER_ONE_SOURCE_REQUIRED",
        )

    def test_question_card_batch_limit_is_three(self) -> None:
        with self.assertRaisesRegex(
            AskUserError,
            "at most 3 related questions",
        ):
            build_host_form({
                "questions": [
                    {
                        "title": f"Question {index}",
                        "prompt": f"Choose {index}",
                        "options": [{"label": "A"}, {"label": "B"}],
                    }
                    for index in range(4)
                ],
            })

    def test_raw_question_is_validated_like_a_card(self) -> None:
        with self.assertRaisesRegex(AskUserError, "标题超过20汉字"):
            build_host_form({
                "questions": [{
                    "title": "这是一个超过二十个汉字的问题标题用于验证提问卡片质量约束",
                    "prompt": "请选择",
                    "options": [{"label": "A"}, {"label": "B"}],
                }],
            })

    def test_raw_question_rejects_duplicate_option_labels(self) -> None:
        with self.assertRaisesRegex(AskUserError, "unique"):
            build_host_form({
                "questions": [{
                    "title": "重复选项",
                    "prompt": "请选择",
                    "options": [{"label": "A"}, {"label": "A"}],
                }],
            })

    def test_host_adapter_never_exceeds_three_related_questions(self) -> None:
        from pfc_plugin.host_questions import build_agent_question_action

        questions = [
            {
                "title": f"Q{index}",
                "prompt": f"Choose {index}",
                "options": [{"label": "A"}, {"label": "B"}],
                "multiSelect": False,
                "stage_id": "P1",
            }
            for index in range(4)
        ]
        metadata = [
            {"card_id": f"q{index}", "title": f"Q{index}", "stage_id": "P1"}
            for index in range(4)
        ]
        action, error = build_agent_question_action(
            questions,
            metadata,
            {
                "agent": {
                    "tool": "AskUserQuestion",
                    "max_questions": 4,
                    "max_options": 4,
                }
            },
        )
        self.assertIsNone(action)
        self.assertEqual(error, "ASK_USER_TOO_MANY_QUESTIONS")

    def test_three_related_raw_questions_are_allowed(self) -> None:
        form = build_host_form({
            "questions": [
                {
                    "title": f"Question {index}",
                    "prompt": f"Choose {index}",
                    "options": [{"label": "A"}, {"label": "B"}],
                }
                for index in range(3)
            ],
        })
        self.assertEqual(len(form["questions"]), 3)


if __name__ == "__main__":
    unittest.main()
