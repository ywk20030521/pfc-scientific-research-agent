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
from pfc_headless.common import HeadlessError  # noqa: E402
from pfc_headless.preflight import preflight_config  # noqa: E402
from run_case import prepare_run_directory_from_config  # noqa: E402


def _load_capture_module():
    path = HEADLESS / "capture_case.py"
    spec = importlib.util.spec_from_file_location("capture_case_preflight_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class CapturePreflightTests(unittest.TestCase):
    def test_bond_model_without_pb_kn_is_rejected(self) -> None:
        with self.assertRaises(HeadlessError) as caught:
            preflight_config({
                "setup": [
                    "contact cmat default model linearpbond "
                    "method deformability emod 1.0e10 kratio 2.5"
                ],
            })
        self.assertIn("BOND_STIFFNESS_NOT_SET", str(caught.exception))

    def test_explicit_pb_kn_passes_bond_check(self) -> None:
        report = preflight_config({
            "setup": [
                "contact cmat default model linearpbond "
                "method deformability emod 1.0e10 kratio 2.5 "
                "property pb_kn 2.5e7 pb_ks 1.0e7"
            ],
        })
        self.assertIn(report["status"], {"PASS", "PASS_WITH_WARNINGS"})

    def test_prepare_uses_minimal_bridge_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = {
                "run_id": "run1",
                "case_id": 1,
                "setup": [],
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
            self.assertTrue((entry.parent / "geometry.py").is_file())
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
