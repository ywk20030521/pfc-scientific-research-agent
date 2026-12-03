from __future__ import annotations

import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


class CiWorkflowTests(unittest.TestCase):
    def test_ci_uses_current_actions_and_builds_tests_self_contained(self) -> None:
        workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        steps = workflow["jobs"]["test"]["steps"]
        uses = [step.get("uses") for step in steps if step.get("uses")]
        self.assertIn("actions/checkout@v7", uses)
        self.assertIn("actions/setup-python@v7", uses)
        names = [step.get("name") for step in steps]
        self.assertLess(
            names.index("Check committed build manifest"),
            names.index("Run root tests"),
        )
        self.assertLess(
            names.index("Build plugin package"),
            names.index("Verify built distribution manifest"),
        )
        commands = {
            step.get("name"): step.get("run")
            for step in steps
            if step.get("name") and step.get("run")
        }
        self.assertIn("--check-manifest", commands["Check committed build manifest"])
        self.assertIn("--verify-output", commands["Verify built distribution manifest"])


if __name__ == "__main__":
    unittest.main()
