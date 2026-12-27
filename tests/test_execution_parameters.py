from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.execution_parameters import (  # noqa: E402
    assess_run_loading,
    ledger_loading_issues,
    report_loading_issues,
    velocity_token,
)


def _write_run(root: Path, *, commanded: float = -0.0048, observed_speed: float = 0.0048) -> Path:
    run_dir = root / "project" / "runs" / "run-1"
    (run_dir / "data" / "metadata").mkdir(parents=True)
    (run_dir / "data" / "raw").mkdir(parents=True)
    result = {
        "status": "COMPLETE",
        "config": {
            "load_axis": "x",
            "build_provenance": {
                "loading": {
                    "axis": "x",
                    "top_velocity_m_s": 0.005,
                    "target_strain": 0.01,
                    "duration_s": 0.1,
                    "characteristic_length_m": 0.05,
                }
            },
        },
        "build_adjustment": {
            "axis": "x",
            "top_position": 0.0242,
            "bottom_position": -0.0238,
            "actual_length_m": 0.048,
            "loading_velocity_m_s": 0.0048,
        },
    }
    (run_dir / "data" / "metadata" / "result.json").write_text(
        json.dumps(result), encoding="utf-8"
    )
    trace = [
        {"status": "PASS", "label": "setup_15", "command": "wall attribute velocity-x -0.005 range name 'top'"},
        {"status": "PASS", "label": "build_reapply_loading_velocity",
         "command": "wall attribute velocity-x %g range name 'top'" % commanded},
    ]
    (run_dir / "command_trace.jsonl").write_text(
        "\n".join(json.dumps(item) for item in trace) + "\n", encoding="utf-8"
    )
    t0, t1 = 0.001, 0.101
    start = 0.0242
    end = start - observed_speed * (t1 - t0)
    rows = [
        "frame_id,cycle,mechanical_time_total,ball_count,wall1_x,wall1_y,wall1_z,wall2_x,wall2_y,wall2_z",
        "1,1000,%r,10,%r,0,0,-0.0238,0,0" % (t0, start),
        "2,2000,%r,10,%r,0,0,-0.0238,0,0" % (t1, end),
    ]
    (run_dir / "data" / "raw" / "frame_index.csv").write_text(
        "\n".join(rows) + "\n", encoding="utf-8"
    )
    return run_dir


class ExecutionParameterTests(unittest.TestCase):
    def test_design_executed_and_observed_loading_are_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run_dir = _write_run(Path(temp))
            assessment = assess_run_loading(run_dir)
        self.assertEqual(assessment["status"], "PASS", assessment)
        self.assertAlmostEqual(
            assessment["executed"]["velocity_magnitude_m_s"], 0.0048
        )
        self.assertAlmostEqual(
            assessment["observed"]["velocity_magnitude_m_s"], 0.0048
        )
        self.assertAlmostEqual(
            assessment["design"]["top_velocity_m_s"], 0.005
        )
        self.assertTrue(all(value is True for value in assessment["checks"].values()))

    def test_command_or_observed_mismatch_is_a_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run_dir = _write_run(Path(temp), commanded=-0.0040)
            assessment = assess_run_loading(run_dir)
            self.assertEqual(assessment["status"], "CONFLICT")
            self.assertIn("command_matches_executed", assessment["issues"])
        with tempfile.TemporaryDirectory() as temp:
            run_dir = _write_run(Path(temp), observed_speed=0.0040)
            assessment = assess_run_loading(run_dir)
            self.assertEqual(assessment["status"], "CONFLICT")
            self.assertIn("observed_matches_executed", assessment["issues"])

    def test_report_and_ledger_must_use_executed_speed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            assessment = assess_run_loading(_write_run(Path(temp)))
        token = velocity_token(assessment["executed"]["velocity_magnitude_m_s"])
        self.assertEqual(token, "0.0048 m/s")
        good_report = "- 最终执行加载速度：0.0048 m/s；设计 5 mm/s。\n"
        self.assertEqual(report_loading_issues(good_report, assessment), [])
        self.assertIn(
            "REPORT_EXECUTED_VELOCITY_MISSING:0.0048 m/s",
            report_loading_issues("- 加载速度 0.005 m/s\n", assessment),
        )
        ledger = {
            "objects": {
                "exp": {
                    "object_type": "Experiment",
                    "conditions": {
                        "loading_execution": {
                            "velocity_magnitude_m_s": 0.0048,
                            "actual_length_m": 0.048,
                        }
                    },
                }
            }
        }
        self.assertEqual(ledger_loading_issues(ledger, assessment), [])
        ledger["objects"]["exp"]["conditions"]["loading_execution"] = {
            "velocity_magnitude_m_s": 0.005,
            "actual_length_m": 0.05,
        }
        issues = ledger_loading_issues(ledger, assessment)
        self.assertIn("LEDGER_LOADING_VELOCITY_MISMATCH", issues)
        self.assertIn("LEDGER_LOADING_LENGTH_MISMATCH", issues)


def _write_explicit_tension_run(root: Path, *, commanded: float = 0.01, actual_speed: float = 0.01) -> Path:
    run_dir = root / "project" / "runs" / "tension-1"
    (run_dir / "data" / "metadata").mkdir(parents=True)
    (run_dir / "data" / "raw").mkdir(parents=True)
    result = {
        "status": "COMPLETE",
        "config": {
            "load_axis": "z",
            "build_adjust_walls": False,
            "build_provenance": {
                "loading": {
                    "axis": "z",
                    "top_velocity_m_s": 0.01,
                    "target_strain": 0.004,
                    "duration_s": 0.04,
                    "characteristic_length_m": 0.1,
                }
            },
        },
    }
    (run_dir / "data" / "metadata" / "result.json").write_text(
        json.dumps(result), encoding="utf-8"
    )
    static = {
        "wall_roles": {"top": 2, "bottom": 1, "axis": "z"},
        "walls": {
            "count": 2,
            "walls": [
                {"id": 1, "name": "bottom", "position": [0.0, 0.0, 0.0]},
                {"id": 2, "name": "top", "position": [0.0, 0.0, 0.1]},
            ],
        },
    }
    (run_dir / "data" / "static.json").write_text(json.dumps(static), encoding="utf-8")
    trace = [{"status": "PASS", "label": "setup_20",
              "command": f"wall attribute velocity-z {commanded} range name 'top'"}]
    (run_dir / "command_trace.jsonl").write_text(
        "\n".join(json.dumps(item) for item in trace) + "\n", encoding="utf-8"
    )
    t0, t1 = 0.001, 0.041
    z0 = 0.1
    z1 = z0 + actual_speed * (t1 - t0)
    rows = [
        "frame_id,cycle,mechanical_time_total,ball_count,wall1_z,wall2_z",
        f"1,1000,{t0!r},100,{z0!r},0.0",
        f"2,2000,{t1!r},100,{z1!r},0.0",
    ]
    (run_dir / "data" / "raw" / "frame_index.csv").write_text(
        "\n".join(rows) + "\n", encoding="utf-8"
    )
    return run_dir


class ExplicitTensionLoadingTests(unittest.TestCase):
    def test_tension_without_build_adjustment_passes_from_static_initial_length(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run_dir = _write_explicit_tension_run(Path(temp))
            assessment = assess_run_loading(run_dir)
        self.assertEqual(assessment["status"], "PASS", assessment)
        self.assertTrue(all(v is True for v in assessment["checks"].values()), assessment["checks"])
        self.assertAlmostEqual(assessment["executed"]["actual_length_m"], 0.1)
        self.assertEqual(assessment["executed"]["actual_length_source"], "data/static.json initial platen separation")
        self.assertAlmostEqual(assessment["observed"]["velocity_signed_m_s"], 0.01, places=6)

    def test_tension_wrong_velocity_still_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            assessment = assess_run_loading(_write_explicit_tension_run(Path(temp), commanded=0.02, actual_speed=0.02))
        self.assertEqual(assessment["status"], "CONFLICT")
        self.assertIn("expected_from_actual_length_matches_executed", assessment["issues"])

    def test_missing_static_and_adjustment_does_not_fabricate_length(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run_dir = _write_explicit_tension_run(Path(temp))
            (run_dir / "data" / "static.json").unlink()
            assessment = assess_run_loading(run_dir)
        self.assertEqual(assessment["status"], "CONFLICT")
        self.assertIsNone(assessment["executed"]["actual_length_m"])
        self.assertIn("expected_from_actual_length_matches_executed", assessment["issues"])

    def test_compression_with_build_adjustment_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run_dir = _write_run(Path(temp))
            (run_dir / "data" / "static.json").write_text("not valid json {", encoding="utf-8")
            assessment = assess_run_loading(run_dir)
        self.assertEqual(assessment["status"], "PASS", assessment)
        self.assertEqual(assessment["executed"]["actual_length_source"], "result.json build_adjustment")


if __name__ == "__main__":
    unittest.main()
