from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "pfc-scientific-visualization" / "scripts"))

import pfc_gateway  # noqa: E402
from analysis.intelligence import (  # noqa: E402
    _apply_selection,
    _unselected_entries,
)
from analysis.recommend import build_chart_plan  # noqa: E402
from pfc_plugin.decision_ledger import DecisionLedgerStore  # noqa: E402


def _chart(chart_id: str, title: str, goal: str) -> dict:
    return {
        "chart_id": chart_id,
        "id": chart_id,
        "title": title,
        "chart_type": "line",
        "analysis_goal": goal,
        "source_variables": ["mechanical_time_total", "axial_stress_pa"],
        "unit": "MPa",
        "decision": {"score": 0.9, "alternatives": []},
        "data_quality": {"finite_count": 94},
        "publication_priority": "HIGH",
    }


class ChartPlanTests(unittest.TestCase):
    def test_plan_lists_only_data_supported_charts(self) -> None:
        plan = build_chart_plan(
            {
                "charts": [
                    _chart("case_0:stress_strain", "轴向应力–应变", "mechanical_response_path")
                ],
                "rejected": [
                    {
                        "chart_id": "case_0:fracture_rose",
                        "status": "NOT_CAPTURED",
                        "reason": "No captured fracture normals.",
                        "source_variables": ["fracture.orientation"],
                    }
                ],
            }
        )
        self.assertEqual(plan["status"], "READY_FOR_USER_SELECTION")
        self.assertEqual(plan["chart_count"], 1)
        self.assertEqual(plan["groups"][0]["group_id"], "mechanical_response_path")
        self.assertEqual(plan["unsupported"][0]["chart_id"], "case_0:fracture_rose")
        self.assertTrue(plan["selection_contract"]["agent_may_not_choose"])
        self.assertEqual(plan["recommended_default"], ["case_0:stress_strain"])

    def test_no_supported_chart_is_explicit(self) -> None:
        plan = build_chart_plan({"charts": [], "rejected": []})
        self.assertEqual(plan["status"], "NO_SUPPORTED_CHART")
        self.assertEqual(plan["question_panels"], [])

    def test_question_panels_respect_option_and_question_limits(self) -> None:
        charts = [
            _chart("case_0:c%d" % index, "图 %d" % index, "temporal_trend")
            for index in range(12)
        ]
        plan = build_chart_plan({"charts": charts, "rejected": []})
        self.assertTrue(plan["question_panels"])
        labels = []
        for panel in plan["question_panels"]:
            self.assertLessEqual(len(panel["questions"]), 3)
            for question in panel["questions"]:
                self.assertGreaterEqual(len(question["options"]), 2)
                self.assertLessEqual(len(question["options"]), 4)
                self.assertTrue(question["multiSelect"])
                labels.extend(option["label"] for option in question["options"])
        # Labels are the only handle the card returns, so they must be unique.
        self.assertEqual(len(labels), len(set(labels)))

    def test_single_chart_groups_still_produce_answerable_cards(self) -> None:
        charts = [
            _chart("case_0:a", "A", "mechanical_response_path"),
            _chart("case_0:b", "B", "distribution"),
            _chart("case_0:c", "C", "multivariate_association"),
        ]
        plan = build_chart_plan({"charts": charts, "rejected": []})
        questions = [
            question
            for panel in plan["question_panels"]
            for question in panel["questions"]
        ]
        self.assertEqual(len(questions), 1)
        self.assertEqual(len(questions[0]["options"]), 3)

    def test_single_chart_plan_asks_include_or_not(self) -> None:
        plan = build_chart_plan(
            {"charts": [_chart("case_0:a", "A", "temporal_trend")], "rejected": []}
        )
        questions = plan["question_panels"][0]["questions"]
        self.assertEqual(len(questions), 1)
        self.assertFalse(questions[0]["multiSelect"])
        self.assertEqual(len(questions[0]["options"]), 2)

    def test_deselected_charts_are_recorded_with_a_reason(self) -> None:
        charts = [
            _chart("case_0:a", "A", "temporal_trend"),
            _chart("case_0:b", "B", "temporal_trend"),
        ]
        kept, dropped = _apply_selection(charts, ["case_0:a"])
        self.assertEqual([chart["chart_id"] for chart in kept], ["case_0:a"])
        self.assertEqual(kept[0]["decision"]["selection"], "USER_CONFIRMED")
        entries = _unselected_entries(dropped)
        self.assertEqual(entries[0]["status"], "NOT_SELECTED")
        self.assertIn("did not select", entries[0]["reason"])
        self.assertEqual(entries[0]["id"], "case_0:b")


class ChartSelectionGateTests(unittest.TestCase):
    def _record(self, state_dir: str, chart_ids: list[str], status: str = "CONFIRMED") -> str:
        store = DecisionLedgerStore(state_dir, "p1")
        proposed = store.propose(
            topic="可视化图表选择",
            question="哪些图应出现在可视化界面上？",
            options=list(chart_ids),
        )
        interaction_id = proposed["decision"]["interaction_id"]
        store.answer(
            interaction_id=interaction_id,
            response=json.dumps(chart_ids, ensure_ascii=False),
            decision_status=status,
            channel="native_panel:test",
        )
        return interaction_id

    def test_user_confirmed_selection_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            interaction_id = self._record(temp, ["case_0:a"])
            result = pfc_gateway.Gateway()._verified_chart_selection(
                {"state_dir": temp, "project_id": "p1"},
                {"decision_id": interaction_id, "chart_ids": ["case_0:a"]},
            )
            self.assertEqual(result["status"], "PASS", result)

    def test_agent_invented_chart_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            interaction_id = self._record(temp, ["case_0:a"])
            result = pfc_gateway.Gateway()._verified_chart_selection(
                {"state_dir": temp, "project_id": "p1"},
                {"decision_id": interaction_id, "chart_ids": ["case_0:a", "case_0:b"]},
            )
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["error"], "CHART_SELECTION_MISMATCH")
            self.assertTrue(result["user_notice"]["must_relay_to_user"])

    def test_deferred_decision_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            interaction_id = self._record(temp, ["case_0:a"], status="DEFERRED")
            result = pfc_gateway.Gateway()._verified_chart_selection(
                {"state_dir": temp, "project_id": "p1"},
                {"decision_id": interaction_id, "chart_ids": ["case_0:a"]},
            )
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["error"], "CHART_SELECTION_NOT_CONFIRMED")
            self.assertTrue(result["user_notice"]["must_relay_to_user"])

    def test_missing_decision_is_rejected_with_a_notice(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            result = pfc_gateway.Gateway()._verified_chart_selection(
                {"state_dir": temp, "project_id": "p1"},
                {"decision_id": "interaction-missing", "chart_ids": ["case_0:a"]},
            )
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["error"], "CHART_SELECTION_DECISION_NOT_FOUND")
            self.assertEqual(result["user_notice"]["severity"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
