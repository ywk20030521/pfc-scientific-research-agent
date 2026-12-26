from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL_SCRIPTS = ROOT / "skills" / "pfc-scientific-visualization" / "scripts"
sys.path.insert(0, str(SKILL_SCRIPTS))

from run_pipeline import resume_pipeline  # noqa: E402


def _specs() -> list[dict]:
    return [
        {
            "id": "case_0:line_a",
            "case_id": 0,
            "type": "line",
            "title": "Line A",
            "x": {"name": "Cycle", "unit": "cycle", "data": [0, 1, 2]},
            "y": {"name": "Value", "unit": "m", "data": [0.0, 0.2, 0.4]},
        },
        {
            "id": "case_0:line_b",
            "case_id": 0,
            "type": "line",
            "title": "Line B",
            "x": {"name": "Cycle", "unit": "cycle", "data": [0, 1, 2]},
            "y": {"name": "Value", "unit": "m", "data": [0.4, 0.2, 0.0]},
        },
        {
            "id": "case_0:line_c",
            "case_id": 0,
            "type": "area",
            "title": "Line C",
            "x": {"name": "Cycle", "unit": "cycle", "data": [0, 1, 2]},
            "y": {"name": "Value", "unit": "m", "data": [0.0, 0.5, 0.9]},
        },
    ]


def _seed_output(root: Path) -> Path:
    output = root / "analysis"
    (output / "03_analysis").mkdir(parents=True)
    (output / "07_metadata").mkdir(parents=True)
    specs = _specs()
    (output / "03_analysis" / "chart_specs.json").write_text(
        json.dumps(specs), encoding="utf-8"
    )
    (output / "03_analysis" / "analysis.json").write_text(
        json.dumps({
            "status": "GENERATED",
            "data_boundary": "REAL_PFC",
            "generated_utc": "2026-12-23T00:00:00+00:00",
            "charts": [{"id": item["id"], "title": item["title"]} for item in specs],
        }),
        encoding="utf-8",
    )
    (output / "03_analysis" / "chart_decisions.json").write_text(
        json.dumps({"rejected": []}), encoding="utf-8"
    )
    (output / "07_metadata" / "experiment_capabilities.json").write_text(
        json.dumps({"common": {"ball_position": "SUPPORTED"}}), encoding="utf-8"
    )
    return output


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PostprocessingRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.input = self.root / "project" / "deliveries" / "run-1"
        self.input.mkdir(parents=True)
        (self.input / "raw_marker.txt").write_text("immutable raw capture", encoding="utf-8")
        self.output = _seed_output(self.root)
        self.source_contract = {
            "contract": {"name": "pfc.standardized-experiment", "version": "1.0.0"},
            "manifest_sha256": "sha256:" + "a" * 64,
        }
        self.experiment = {"title": "Recovery Drill", "data_boundary": "REAL_PFC"}

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _resume(self):
        return resume_pipeline(
            self.input,
            self.output,
            source_contract=self.source_contract,
            experiment=self.experiment,
            title=self.experiment["title"],
        )

    def test_interrupted_charts_are_completed_without_changing_reused_files(self) -> None:
        first = self._resume()
        self.assertEqual(len(first["regenerated_charts"]), 3)
        self.assertTrue(first["report_regenerated"])
        rendered = self.output / "06_publication_figures" / "rendered"
        chart_a = rendered / "case_0_line_a.svg"
        chart_b = rendered / "case_0_line_b.svg"
        chart_c = rendered / "case_0_line_c.svg"
        hash_a_before = _hash(chart_a)
        raw_before = _hash(self.input / "raw_marker.txt")
        # Interruption after the first chart: only the other two are missing.
        chart_b.unlink()
        chart_c.unlink()
        second = self._resume()
        self.assertEqual(second["reused_charts"], ["case_0:line_a"])
        self.assertEqual(
            second["regenerated_charts"], ["case_0:line_b", "case_0:line_c"]
        )
        self.assertFalse(second["report_regenerated"])
        self.assertEqual(_hash(chart_a), hash_a_before)
        self.assertTrue(chart_b.is_file() and chart_b.stat().st_size > 0)
        self.assertTrue(chart_c.is_file() and chart_c.stat().st_size > 0)
        self.assertEqual(_hash(self.input / "raw_marker.txt"), raw_before)
        self.assertEqual(second["solve_submissions"], 0)

    def test_blank_or_deleted_chart_is_detected_and_regenerated(self) -> None:
        self._resume()
        rendered = self.output / "06_publication_figures" / "rendered"
        chart_b = rendered / "case_0_line_b.svg"
        original = chart_b.read_text(encoding="utf-8")
        chart_b.write_text("<svg/>", encoding="utf-8")
        repaired = self._resume()
        self.assertIn("case_0:line_b", repaired["regenerated_charts"])
        self.assertNotEqual(chart_b.read_text(encoding="utf-8"), "<svg/>")
        self.assertEqual(chart_b.read_text(encoding="utf-8"), original)
        chart_b.unlink()
        restored = self._resume()
        self.assertIn("case_0:line_b", restored["regenerated_charts"])
        self.assertTrue(chart_b.is_file())

    def test_truncated_report_is_regenerated_and_figures_embed(self) -> None:
        self._resume()
        report = self.output / "report" / "experiment_report.md"
        full = report.read_text(encoding="utf-8")
        report.write_text(full[: len(full) // 2], encoding="utf-8")
        chart_hashes = {
            path.name: _hash(path)
            for path in (self.output / "06_publication_figures" / "rendered").glob("*.svg")
        }
        resumed = self._resume()
        self.assertTrue(resumed["report_regenerated"])
        text = report.read_text(encoding="utf-8")
        self.assertIn("<!-- pfc-sv-report:COMPLETE -->", text)
        self.assertIn("![Line A](../06_publication_figures/rendered/case_0_line_a.svg)", text)
        self.assertEqual(
            chart_hashes,
            {
                path.name: _hash(path)
                for path in (self.output / "06_publication_figures" / "rendered").glob("*.svg")
            },
        )


if __name__ == "__main__":
    unittest.main()
