from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

from pfc_plugin.runtime import WorkflowStore, file_sha256  # noqa: E402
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

    def test_concurrent_proposals_and_answers_preserve_both_decisions(self) -> None:
        barrier = threading.Barrier(2, timeout=10)

        def write(i):
            store = DecisionLedgerStore(self.state_dir, "p1")
            barrier.wait()
            store.propose(topic=i, question="选择方案", interaction_id=i)
            barrier.wait()
            store.answer(interaction_id=i, response=i)

        with ThreadPoolExecutor(2) as pool:
            list(pool.map(write, ("first", "second")))
        decisions = self.store.load()["research_task"]["decisions"]
        self.assertCountEqual(
            [d["user_response"]["content"] for d in decisions], ["first", "second"]
        )
        bound = self.store.workflow.status()["objects"]["decision_ledger"]
        self.assertEqual(bound["content_hash"], file_sha256(self.store.path))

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

    def test_authorize_requires_confirmed_user_decision(self) -> None:
        self.store.propose(
            topic="P3.执行授权",
            question="授权？",
            interaction_id="auth-i",
            decision_kind="OPERATION_PERMIT",
        )
        kwargs = dict(
            interaction_id="auth-i",
            operation="hl_execute_run",
            target="pfc3d_console",
            scope="methodology_demo",
            project_id="p1",
            project_path=str(self.root),
            experiment_id="exp1",
            model_ref="model.json",
            model_hash="sha256:" + "a" * 64,
            parameter_set_ref="params.json",
            parameter_set_hash="sha256:" + "b" * 64,
            run_config_hash="sha256:" + "c" * 64,
        )
        with self.assertRaisesRegex(DecisionLedgerError, "NOT_CONFIRMED"):
            self.store.authorize(**kwargs)
        self.store.answer(interaction_id="auth-i", response="批准", source="USER_INPUT")
        result = self.store.authorize(**kwargs)
        auth = result["authorization"]
        self.assertEqual(auth["decision_kind"], "operation_permit")
        self.assertEqual(auth["research_task_id"], "p1")
        self.assertEqual(auth["stage_id"], "P3")
        self.assertEqual(auth["status"] if "status" in auth else "PASS", "PASS")
        self.assertTrue(auth["nonce"])
        self.assertTrue(auth["expires_utc"])
        payload = json.loads(self.store.path.read_text(encoding="utf-8"))
        self.assertEqual(payload["research_task"]["authorizations"][0], auth)
        self.assertIn("integrity", payload)

    def test_operation_permit_is_single_use(self) -> None:
        self.store.propose(
            topic="P3.执行授权",
            question="授权？",
            interaction_id="once-i",
            decision_kind="OPERATION_PERMIT",
        )
        self.store.answer(interaction_id="once-i", response="批准")
        kwargs = dict(
            interaction_id="once-i",
            operation="run.execute",
            target="pfc3d_console",
            scope="methodology_demo",
            project_id="p1",
            project_path=str(self.root),
            experiment_id="exp1",
            model_ref="model.json",
            model_hash="sha256:" + "a" * 64,
            parameter_set_ref="params.json",
            parameter_set_hash="sha256:" + "b" * 64,
            run_config_hash="sha256:" + "c" * 64,
        )
        self.store.authorize(**kwargs)
        with self.assertRaisesRegex(
            DecisionLedgerError,
            "EXECUTION_DECISION_ALREADY_CONSUMED",
        ):
            self.store.authorize(**kwargs)

    def test_authorization_expiry_is_capped(self) -> None:
        self.store.propose(
            topic="P3.执行授权",
            question="授权？",
            interaction_id="expiry-i",
            decision_kind="OPERATION_PERMIT",
        )
        self.store.answer(interaction_id="expiry-i", response="批准")
        with self.assertRaisesRegex(
            DecisionLedgerError,
            "EXECUTION_EXPIRY_TOO_LONG",
        ):
            self.store.authorize(
                interaction_id="expiry-i",
                operation="run.execute",
                target="pfc3d_console",
                scope="methodology_demo",
                project_id="p1",
                project_path=str(self.root),
                experiment_id="exp1",
                model_ref="model.json",
                model_hash="sha256:" + "a" * 64,
                parameter_set_ref="params.json",
                parameter_set_hash="sha256:" + "b" * 64,
                run_config_hash="sha256:" + "c" * 64,
                expires_in_seconds=86400,
            )

    def test_authorization_intent_cannot_create_an_operation_permit(self) -> None:
        self.store.propose(
            topic="P3.执行授权",
            question="进入 P3 后授权",
            interaction_id="intent-i",
            decision_kind="AUTHORIZATION_INTENT",
        )
        self.store.answer(
            interaction_id="intent-i",
            response="可以准备执行，但尚未确认具体范围",
        )
        with self.assertRaisesRegex(
            DecisionLedgerError,
            "EXECUTION_DECISION_KIND_NOT_OPERATION_PERMIT",
        ):
            self.store.authorize(
                interaction_id="intent-i",
                operation="hl_execute_run",
                target="pfc3d_console",
                scope="methodology_demo",
                project_id="p1",
                project_path=str(self.root),
                experiment_id="exp1",
                model_ref="model.json",
                model_hash="sha256:" + "a" * 64,
                parameter_set_ref="params.json",
                parameter_set_hash="sha256:" + "b" * 64,
                run_config_hash="sha256:" + "c" * 64,
            )

    def test_decision_kind_is_preserved_and_invalid_kind_is_rejected(self) -> None:
        proposed = self.store.propose(
            topic="参数方案",
            question="批准参数方案？",
            interaction_id="approval-i",
            decision_kind="SCIENTIFIC_APPROVAL",
        )
        self.assertEqual(
            proposed["decision"]["decision_kind"],
            "SCIENTIFIC_APPROVAL",
        )
        with self.assertRaisesRegex(DecisionLedgerError, "DECISION_KIND_INVALID"):
            self.store.propose(
                topic="参数方案",
                question="批准参数方案？",
                interaction_id="approval-bad",
                decision_kind="APPROVED",
            )
        with self.assertRaisesRegex(DecisionLedgerError, "DECISION_KIND_RESERVED"):
            self.store.propose(
                topic="旧迁移",
                question="伪造迁移分类？",
                interaction_id="approval-legacy",
                decision_kind="LEGACY_UNCLASSIFIED",
            )

    def test_superseding_decision_requires_an_existing_reference(self) -> None:
        original = self.store.propose(
            topic="参数方案",
            question="原参数方案？",
            interaction_id="old-plan",
        )["decision"]
        updated = self.store.propose(
            topic="参数方案",
            question="修订参数方案？",
            interaction_id="new-plan",
            supersedes=original["decision_id"],
        )["decision"]
        self.assertEqual(updated["supersedes"], original["decision_id"])
        with self.assertRaisesRegex(
            DecisionLedgerError,
            "DECISION_SUPERSEDES_NOT_FOUND",
        ):
            self.store.propose(
                topic="参数方案",
                question="错误引用？",
                interaction_id="bad-supersede",
                supersedes="missing",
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
        status = self.store.status()
        self.assertEqual(status["confirmed_count"], 1)
        self.assertEqual(
            status["decisions"][0]["decision_kind"],
            "LEGACY_UNCLASSIFIED",
        )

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
