from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(
    0, str(ROOT / "skills" / "pfc-scientific-visualization" / "scripts")
)

from charts.publication import (  # noqa: E402
    compose_publication_svg,
    write_publication_plan,
)


def _spec(chart_id: str, score: float = 0.5) -> dict:
    return {
        "id": chart_id,
        "title": chart_id.split(":", 1)[-1],
        "case_id": 0,
        "decision": {"score": score},
    }


def _write_svg(directory: Path, chart_id: str) -> Path:
    path = directory / ("%s.svg" % chart_id.split(":", 1)[-1])
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="450" '
        'viewBox="0 0 800 450" data-pfc-chart-id="%s">'
        "<text>%s</text></svg>" % (chart_id, chart_id),
        encoding="utf-8",
    )
    return path


class PublicationPlanTests(unittest.TestCase):
    def test_uncapped_plan_keeps_every_user_selected_chart(self) -> None:
        specs = [_spec("case_0:c%d" % index) for index in range(7)]
        with tempfile.TemporaryDirectory() as temp:
            plan = write_publication_plan(
                specs,
                Path(temp) / "figure_plan.json",
                max_panels_per_figure=None,
            )
        self.assertEqual(plan["selected_chart_count"], 7)
        self.assertEqual(plan["omitted_chart_ids"], [])
        self.assertIsNone(plan["max_panels_per_figure"])
        self.assertEqual(
            plan["selection_policy"], "ALL_USER_SELECTED_CHARTS_PER_CASE"
        )

    def test_capped_plan_still_reports_omissions(self) -> None:
        specs = [_spec("case_0:c%d" % index, score=index / 10) for index in range(7)]
        with tempfile.TemporaryDirectory() as temp:
            plan = write_publication_plan(
                specs,
                Path(temp) / "figure_plan.json",
                max_panels_per_figure=6,
            )
        self.assertEqual(plan["selected_chart_count"], 6)
        self.assertEqual(len(plan["omitted_chart_ids"]), 1)
        self.assertEqual(plan["omitted_chart_ids"], ["case_0:c0"])

    def test_composition_excludes_charts_outside_the_plan(self) -> None:
        specs = [_spec("case_0:c%d" % index) for index in range(7)]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            svg_dir = root / "panels"
            svg_dir.mkdir()
            for spec in specs:
                _write_svg(svg_dir, spec["id"])
            result = compose_publication_svg(
                specs,
                svg_dir,
                root / "composed_figure.svg",
                chart_ids=[spec["id"] for spec in specs[:6]],
            )
        self.assertEqual(result["panel_count"], 6)
        self.assertEqual(result["excluded_export_count"], 1)
        self.assertEqual(result["excluded_exports"], ["c6.svg"])
        self.assertEqual(len(result["requested_chart_ids"]), 6)

    def test_plan_and_composition_report_the_same_panel_count(self) -> None:
        specs = [_spec("case_0:c%d" % index, score=index / 10) for index in range(7)]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            svg_dir = root / "panels"
            svg_dir.mkdir()
            for spec in specs:
                _write_svg(svg_dir, spec["id"])
            plan = write_publication_plan(
                specs,
                root / "figure_plan.json",
                max_panels_per_figure=None,
            )
            planned_ids = [
                panel["chart_id"]
                for figure in plan["figures"]
                for panel in figure["panels"]
            ]
            result = compose_publication_svg(
                specs,
                svg_dir,
                root / "composed_figure.svg",
                chart_ids=planned_ids,
            )
            composed_plan = json.loads(
                (root / "composed_figure.plan.json").read_text(encoding="utf-8")
            )
        self.assertEqual(plan["selected_chart_count"], 7)
        self.assertEqual(result["panel_count"], 7)
        self.assertEqual(composed_plan["layout"]["panel_count"], 7)


if __name__ == "__main__":
    unittest.main()
