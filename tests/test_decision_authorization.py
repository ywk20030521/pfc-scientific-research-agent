from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-interaction" / "scripts"))

from core.v50_context import ResearchTask  # noqa: E402
from core.v50_decisions import DecisionManager  # noqa: E402


class DecisionAuthorizationTests(unittest.TestCase):
    def _manager(self) -> tuple[DecisionManager, str]:
        task = ResearchTask(
            research_task_id="p1",
            title="authorization test",
        )
        manager = DecisionManager(task)
        decision = manager.propose(
            "P3.执行授权",
            "run once",
            "explicit operation permit",
        )
        manager.confirm(decision.decision_id, "授权执行")
        return manager, decision.decision_id

    def _authorize(self, manager: DecisionManager, decision_id: str):
        return manager.authorize(
            decision_id,
            operation="pilot_run",
            target="PFC3D run r1",
            scope="project/p1/r1",
            model_version="m1",
            parameter_version="pv1",
            matrix_version="mx1",
            project_id="p1",
            project_path="D:/WorkBuddy/p1",
            experiment_id="exp1",
            model_ref="model.dat",
            model_hash="sha256:" + "1" * 64,
            parameter_set_ref="parameters.json",
            parameter_set_hash="sha256:" + "2" * 64,
            run_config={"run_id": "r1"},
        )

    def test_formal_authorization_requires_version_and_hash_binding(self) -> None:
        manager, decision_id = self._manager()
        with self.assertRaisesRegex(ValueError, "缺少版本/对象绑定"):
            manager.authorize(
                decision_id,
                operation="pilot_run",
                target="PFC3D run r1",
                scope="project/p1/r1",
                model_version="m1",
                parameter_version="pv1",
                matrix_version="mx1",
            )

    def test_context_change_invalidates_existing_authorization(self) -> None:
        manager, decision_id = self._manager()
        auth = self._authorize(manager, decision_id)
        manager.task.bump_version("model changed")
        valid, issues = manager.validate_authorization(
            auth.authorization_id,
            operation="pilot_run",
            target="PFC3D run r1",
            scope="project/p1/r1",
            model_version="m1",
            parameter_version="pv1",
            matrix_version="mx1",
            project_id="p1",
            experiment_id="exp1",
            model_ref="model.dat",
            model_hash="sha256:" + "1" * 64,
            parameter_set_ref="parameters.json",
            parameter_set_hash="sha256:" + "2" * 64,
            run_config_hash=auth.run_config_hash,
        )
        self.assertFalse(valid)
        self.assertTrue(any("上下文版本变化" in issue for issue in issues))


if __name__ == "__main__":
    unittest.main()
