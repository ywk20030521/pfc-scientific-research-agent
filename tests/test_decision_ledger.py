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
from pfc_plugin.decision_ledger import DecisionLedgerError, DecisionLedgerStore  # noqa: E402
from pfc_plugin.workflow_integrity import sign_record  # noqa: E402
import _host  # noqa: E402


class DecisionLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "pfc_workflow"
        self.state_dir.mkdir()
        self.key_file = self.root / "workflow-state.key"
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(self.key_file)
        WorkflowStore(self.state_dir, project_id="p1", root=ROOT).create()
        self.store = DecisionLedgerStore(self.state_dir, "p1")

    def tearDown(self) -> None:
        os.environ.pop("PFC_WORKFLOW_INTEGRITY_KEY_FILE", None)
        os.environ.pop("PFC_WORKFLOW_DIR", None)

    def test_signed_answer_is_loaded_by_hook_and_bound_to_workflow(self) -> None:
        proposed = self.store.propose(
            topic="P1.研究对象",
            question="选择研究载体",
            options=["PFC3D 单轴", "PFC2D 单轴"],
            recommendation="PFC3D 单轴",
            interaction_id="i-material",
        )
        self.assertEqual(proposed["decision"]["status"], "OPEN")
        answered = self.store.answer(
            interaction_id="i-material",
            response="PFC3D 单轴",
            source="USER_INPUT",
        )
        self.assertEqual(answered["decision"]["status"], "CONFIRMED")
        payload = json.loads(self.store.path.read_text(encoding="utf-8"))
        self.assertIn("integrity", payload)
        os.environ["PFC_WORKFLOW_DIR"] = str(self.state_dir)
        context = _host.load_workflow_payload()
        self.assertEqual(context["task"]["decision_ledger_integrity"], "PASS")
        self.assertEqual(context["task"]["decisions"][0]["topic"], "P1.研究对象")
        workflow = WorkflowStore(
            self.state_dir,
            project_id="p1",
            root=ROOT,
        ).status()
        ledger = workflow["objects"]["decision_ledger"]
        self.assertTrue(ledger["verified"])
        self.assertEqual(
            Path(ledger["resolved_path"]).resolve(),
            self.store.path.resolve(),
        )

    def test_answer_requires_real_user_source_and_existing_interaction(self) -> None:
        with self.assertRaisesRegex(DecisionLedgerError, "NOT_FOUND"):
            self.store.answer(
                interaction_id="missing",
                response="answer",
                source="USER_INPUT",
            )
        self.store.propose(
            topic="topic",
            question="question",
            interaction_id="i1",
        )
        with self.assertRaisesRegex(DecisionLedgerError, "USER_INPUT"):
            self.store.answer(
                interaction_id="i1",
                response="fabricated",
                source="AGENT",
            )

    def test_repeated_answer_is_idempotent(self) -> None:
        self.store.propose(
            topic="topic",
            question="question",
            interaction_id="i1",
        )
        first = self.store.answer(
            interaction_id="i1",
            response="approved",
        )
        second = self.store.answer(
            interaction_id="i1",
            response="approved",
        )
        self.assertFalse(first["idempotent"])
        self.assertTrue(second["idempotent"])

    def test_unsigned_ledger_is_rejected_until_migration(self) -> None:
        self.store.path.parent.mkdir(parents=True)
        self.store.path.write_text(
            json.dumps({
                "schema_version": "1.0.0",
                "project_id": "p1",
                "research_task": {
                    "research_task_id": "p1",
                    "decisions": [{
                        "interaction_id": "legacy",
                        "topic": "legacy",
                        "status": "CONFIRMED",
                        "user_response": {"content": "yes"},
                    }],
                },
            }),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(DecisionLedgerError, "UNSIGNED"):
            self.store.load()
        migrated = self.store.migrate()
        self.assertEqual(migrated["status"], "PASS")
        self.assertEqual(self.store.status()["confirmed_count"], 1)

    def test_signed_legacy_decision_id_is_accepted(self) -> None:
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(
            json.dumps(sign_record({
                "schema_version": "1.1.0",
                "project_id": "p1",
                "research_task": {
                    "research_task_id": "p1",
                    "decisions": [{
                        "decision_id": "legacy-decision",
                        "topic": "P3.执行授权",
                        "status": "CONFIRMED",
                        "user_response": {
                            "content": "yes",
                            "confirmed": True,
                            "source": "USER_INPUT",
                        },
                    }],
                },
            })),
            encoding="utf-8",
        )
        decisions = self.store.load()["research_task"]["decisions"]
        self.assertEqual(decisions[0]["interaction_id"], "legacy-decision")

    def test_cli_propose_and_answer(self) -> None:
        cli = ROOT / "skills" / "pfc-interaction" / "scripts" / "decision_cli.py"
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "cp1252"
        env["PYTHONUTF8"] = "0"
        base = [
            sys.executable,
            str(cli),
            "--state-dir", str(self.state_dir),
            "--project-id", "p1",
        ]
        proposed = subprocess.run(
            [
                *base,
                "propose",
                "--interaction-id", "cli-1",
                "--topic", "模型维度",
                "--question", "选择 PFC2D 或 PFC3D",
                "--option", "PFC3D",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=20,
        )
        self.assertEqual(proposed.returncode, 0, proposed.stderr)
        answered = subprocess.run(
            [
                *base,
                "answer",
                "--interaction-id", "cli-1",
                "--response", "PFC3D",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=20,
        )
        self.assertEqual(answered.returncode, 0, answered.stderr)
        result = self.store.status()
        self.assertEqual(result["confirmed_count"], 1)


if __name__ == "__main__":
    unittest.main()
