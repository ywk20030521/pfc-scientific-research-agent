from __future__ import annotations

import ast
import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
HEADLESS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS))

from capture_preflight import (  # noqa: E402
    create_bridge_entry,
    validate_static_topology,
)
from run_case import prepare_run_directory_from_config  # noqa: E402


def _load_capture_module():
    path = HEADLESS / "capture_case.py"
    spec = importlib.util.spec_from_file_location("capture_case_preflight_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class CapturePreflightTests(unittest.TestCase):
    def test_prepare_uses_minimal_bridge_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = {
                "run_id": "run1",
                "case_id": 1,
                "setup": ["model new"],
                "solve": "model solve cycles 10",
                "sample_mode": "cycle",
            }
            launch = prepare_run_directory_from_config(config, root / "run")
            entry = Path(launch["entry_script"])
            capture = Path(launch["capture_script"])
            self.assertEqual(entry.name, "bridge_entry.py")
            self.assertEqual(capture.name, "capture_case.py")
            self.assertTrue(entry.is_file())
            self.assertTrue(capture.is_file())
            self.assertTrue((entry.parent / "capture_preflight.py").is_file())
            source = entry.read_text(encoding="utf-8")
            ast.parse(source)
            self.assertNotIn("from __future__", source)
            self.assertNotIn("import argparse", source)
            self.assertIn("spec_from_file_location", source)
            self.assertIn("sys.dont_write_bytecode = True", source)
            self.assertNotIn("raise SystemExit", source)
            self.assertEqual(Path(launch["command_trace"]).name, "command_trace.jsonl")

    def test_bridge_entry_escapes_windows_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            entry_dir = root / "PFC entry"
            entry_dir.mkdir()
            config = entry_dir / "capture_config.json"
            config.write_text("{}", encoding="utf-8")
            entry = create_bridge_entry(
                entry_dir,
                config,
                root / "command trace.jsonl",
            )
            compile(entry.read_text(encoding="utf-8"), str(entry), "exec")

    def test_static_topology_requires_balls_and_walls_lists(self) -> None:
        missing = validate_static_topology({"balls": {}, "walls": {}})
        self.assertEqual(missing["status"], "FAIL")
        self.assertIn("STATIC_BALLS_LIST_MISSING", missing["errors"])
        self.assertIn("STATIC_WALLS_LIST_MISSING", missing["errors"])
        valid = validate_static_topology({
            "dimension": 3,
            "balls": {
                "count": 1,
                "balls": [{
                    "id": 1,
                    "x": 0.0,
                    "y": 0.0,
                    "z": 0.0,
                    "radius": 0.01,
                }],
            },
            "walls": {
                "count": 1,
                "walls": [{
                    "id": 1,
                    "vertices": [
                        {"id": 10, "position": [0.0, 0.0, 0.0]},
                        {"id": 11, "position": [1.0, 0.0, 0.0]},
                        {"id": 12, "position": [1.0, 1.0, 0.0]},
                    ],
                    "facets": [{
                        "id": 20,
                        "position": [2.0 / 3.0, 1.0 / 3.0, 0.0],
                        "normal": [0.0, 0.0, 1.0],
                        "vertex_ids": [10, 11, 12],
                    }],
                }],
            },
        })
        self.assertEqual(valid["status"], "PASS", valid)

    def test_static_topology_rejects_missing_facets_and_ambiguous_vertices(self) -> None:
        result = validate_static_topology({
            "dimension": 3,
            "balls": {
                "count": 1,
                "balls": [{
                    "id": 1,
                    "x": 0.0,
                    "y": 0.0,
                    "z": 0.0,
                    "radius": 0.01,
                }],
            },
            "walls": {
                "count": 2,
                "walls": [
                    {
                        "id": 1,
                        "vertices": [
                            {"id": 10, "position": [0.0, 0.0, 0.0]},
                            {"id": 11, "position": [1.0, 0.0, 0.0]},
                            {"id": 12, "position": [1.0, 1.0, 0.0]},
                        ],
                        "facets": [],
                    },
                    {
                        "id": 2,
                        "vertices": [
                            {"id": 10, "position": [0.0, 0.0, 0.0]},
                            {"id": 11, "position": [1.0, 0.0, 0.0]},
                            {"id": 12, "position": [1.0, 1.0, 0.0]},
                        ],
                        "facets": [],
                    },
                ],
            },
        })
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("STATIC_WALL_FACETS_MISSING:1", result["errors"])
        self.assertIn("STATIC_WALL_FACETS_MISSING:2", result["errors"])
        self.assertIn("STATIC_WALL_VERTEX_AMBIGUOUS:10:1,2", result["errors"])

    def test_platen_adjustment_closes_the_cubic_packing_gap(self) -> None:
        commands: list[str] = []
        walls = {
            "bottom": types.SimpleNamespace(
                pos=lambda: [0.0, 0.0, 0.0],
                set_pos=lambda value: walls["bottom"].__dict__.update(
                    {"position": list(value)}
                ),
            ),
            "top": types.SimpleNamespace(
                pos=lambda: [0.0, 0.0, 0.1],
                set_pos=lambda value: walls["top"].__dict__.update(
                    {"position": list(value)}
                ),
            ),
        }
        fake_itasca = types.SimpleNamespace(
            command=lambda value: commands.append(value),
            ballarray=types.SimpleNamespace(
                pos=lambda: [[0.0, 0.0, 0.002], [0.0, 0.0, 0.098]],
                radius=lambda: [0.002, 0.002],
            ),
            wall=types.SimpleNamespace(find=lambda name: walls.get(name)),
        )
        with mock.patch.dict(sys.modules, {"itasca": fake_itasca}):
            module = _load_capture_module()
        with tempfile.TemporaryDirectory() as temp:
            module.COMMAND_TRACE_PATH = Path(temp) / "command_trace.jsonl"
            result = module.adjust_platens_to_ball_extents(
                {"build_loading": {"target_strain": 0.02, "duration_s": 100.0}}
            )
        self.assertAlmostEqual(result["actual_height_m"], 0.1)
        self.assertAlmostEqual(result["loading_velocity_m_s"], 2.0e-5)
        self.assertEqual(walls["top"].position[2], 0.1)
        self.assertEqual(
            commands[-1],
            "wall attribute velocity-z -2e-05 range name 'top'",
        )

    def test_failed_command_is_recorded_with_exact_source(self) -> None:
        calls: list[str] = []

        def command(value: str) -> None:
            calls.append(value)
            raise ValueError("Syntax error")

        fake_itasca = types.SimpleNamespace(command=command)
        with mock.patch.dict(sys.modules, {"itasca": fake_itasca}):
            module = _load_capture_module()
        with tempfile.TemporaryDirectory() as temp:
            module.COMMAND_TRACE_PATH = Path(temp) / "command_trace.jsonl"
            with self.assertRaisesRegex(RuntimeError, "PFC_COMMAND_FAILED:fish"):
                module.run_command("fish define bad\nend", label="fish")
            entry = json.loads(
                module.COMMAND_TRACE_PATH.read_text(encoding="utf-8")
            )
        self.assertEqual(entry["status"], "FAIL")
        self.assertEqual(entry["command"], "fish define bad\nend")
        self.assertEqual(entry["error_type"], "ValueError")

    def test_solve_command_list_is_executed_item_by_item(self) -> None:
        calls: list[str] = []
        fake_itasca = types.SimpleNamespace(
            command=lambda value: calls.append(value)
        )
        with mock.patch.dict(sys.modules, {"itasca": fake_itasca}):
            module = _load_capture_module()
        with tempfile.TemporaryDirectory() as temp:
            module.COMMAND_TRACE_PATH = Path(temp) / "command_trace.jsonl"
            result = module.solve_segmented(
                {
                    "solve": [
                        "wall create vertices (0,0,0) (1,0,0) (1,1,0) id=1",
                        "model solve cycle 10",
                    ],
                    "solve_segment_cycles": 0,
                },
                0.0,
            )
        self.assertEqual(calls, [
            "wall create vertices (0,0,0) (1,0,0) (1,1,0) id=1",
            "model solve cycle 10",
        ])
        self.assertEqual(result["reason"], "solve_segment_cycles not set")


if __name__ == "__main__":
    unittest.main()
