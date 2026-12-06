from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-scientific-visualization" / "scripts"))

from charts.static_render import compose_figure, render_chart_spec  # noqa: E402


def _line_spec() -> dict:
    return {
        "id": "case_0:stress_strain",
        "case_id": 0,
        "type": "line",
        "title": "stress-strain",
        "x": {"name": "strain", "unit": "1", "data": [0.0, 0.001, 0.002, 0.003]},
        "y": {"name": "stress", "unit": "Pa", "data": [0.0, 1.0e6, 2.0e6, 3.0e6]},
    }


class StaticRenderTests(unittest.TestCase):
    def test_line_chart_renders_polyline(self) -> None:
        svg = render_chart_spec(_line_spec())
        self.assertIsNotNone(svg)
        assert svg is not None
        self.assertIn("<polyline", svg)
        self.assertIn("stress-strain", svg)
        self.assertNotIn("nan", svg.lower())

    def test_histogram_renders_bars(self) -> None:
        svg = render_chart_spec({
            "id": "case_0:hist",
            "type": "histogram",
            "title": "hist",
            "counts": [2, 4, 1],
            "edges": [0.0, 0.5, 1.0, 1.5],
        })
        self.assertIsNotNone(svg)
        assert svg is not None
        self.assertEqual(svg.count('fill-opacity="0.65"'), 3)

    def test_compose_writes_figure(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "figure_1.svg"
            result = compose_figure([_line_spec()], path)
            self.assertEqual(result["status"], "GENERATED")
            self.assertEqual(result["panel_count"], 1)
            self.assertTrue(path.is_file())
            self.assertIn("<svg", path.read_text(encoding="utf-8"))

    def test_unsupported_chart_is_reported_not_invented(self) -> None:
        result = compose_figure(
            [{"id": "case_0:unknown", "type": "violin", "title": "x"}],
            Path(tempfile.mkdtemp()) / "figure.svg",
        )
        self.assertEqual(result["status"], "NOT_GENERATED")
        self.assertEqual(result["skipped"][0]["reason"], "UNSUPPORTED_OR_EMPTY_CHART")


if __name__ == "__main__":
    unittest.main()
