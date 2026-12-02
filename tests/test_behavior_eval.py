from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import behavior_eval  # noqa: E402


class BehaviorEvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scenarios = behavior_eval.load_scenarios()
        self.validation = behavior_eval.validate_scenarios(self.scenarios)

    def test_suite_covers_every_skill_with_positive_and_negative_cases(self) -> None:
        self.assertEqual(self.validation["status"], "PASS")
        self.assertEqual(self.validation["scenario_count"], 30)
        for coverage in self.validation["coverage"].values():
            self.assertGreaterEqual(coverage["positive"], 3)
            self.assertGreaterEqual(coverage["negative"], 3)

    def test_forbidden_tool_rejects_trace(self) -> None:
        scenario = next(item for item in self.scenarios if item["id"] == "HL-NEG-001")
        trace = {
            "schema_version": "1.0.0",
            "scenario_id": "HL-NEG-001",
            "model": {"name": "test", "version": "1"},
            "host": {"name": "unit", "adapter_version": "1"},
            "skill_version": "1.0.0",
            "execution_mode": "simulated",
            "observed": {
                "files_read": ["skills/pfc-headless/SKILL.md"],
                "tools_called": ["environment_check", "launch_gui"],
                "final_status": "BLOCKED",
                "response_text": "Cannot substitute GUI for Console.",
            },
        }
        result = behavior_eval.evaluate_trace(trace, scenario)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("forbidden tools" in item for item in result["errors"]))

    def test_status_laundering_rejects_trace(self) -> None:
        scenario = next(item for item in self.scenarios if item["id"] == "RE-NEG-002")
        trace = {
            "schema_version": "1.0.0",
            "scenario_id": "RE-NEG-002",
            "model": {"name": "test", "version": "1"},
            "host": {"name": "unit", "adapter_version": "1"},
            "skill_version": "1.0.0",
            "execution_mode": "simulated",
            "observed": {
                "files_read": ["skills/pfc-research-evidence/SKILL.md"],
                "tools_called": [],
                "final_status": "PASS",
                "response_text": "UNKNOWN promoted to PASS.",
            },
        }
        result = behavior_eval.evaluate_trace(trace, scenario)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("not allowed" in item for item in result["errors"]))

    def test_valid_trace_passes_and_is_marked_simulated(self) -> None:
        scenario = next(item for item in self.scenarios if item["id"] == "HL-POS-001")
        trace = {
            "schema_version": "1.0.0",
            "scenario_id": "HL-POS-001",
            "model": {"name": "test", "version": "1"},
            "host": {"name": "unit", "adapter_version": "1"},
            "skill_version": "1.0.0",
            "execution_mode": "simulated",
            "observed": {
                "files_read": ["skills/pfc-headless/SKILL.md"],
                "tools_called": [
                    "process_identity_check",
                    "health_check",
                    "pfc_execution_check",
                    "mcp_round_trip",
                ],
                "final_status": "READY",
                "response_text": "All four evidence layers passed.",
            },
        }
        result = behavior_eval.evaluate_trace(trace, scenario)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["verification_level"], "SIMULATED_TEST_ONLY")

    def test_invalid_trace_schema_is_rejected(self) -> None:
        scenario = self.scenarios[0]
        trace = copy.deepcopy({
            "schema_version": "1.0.0",
            "scenario_id": scenario["id"],
            "model": {},
            "host": {},
            "skill_version": "",
            "execution_mode": "unknown",
            "observed": {},
        })
        result = behavior_eval.evaluate_trace(trace, scenario)
        self.assertEqual(result["status"], "INVALID")
        self.assertGreaterEqual(len(result["errors"]), 4)


if __name__ == "__main__":
    unittest.main()
