from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HEADLESS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS))

from standardize.legacy import LegacyDataError, load_legacy_case  # noqa: E402
from standardize.converter import standardize_experiment  # noqa: E402


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _make_case(root: Path, *, ambiguous_wall_vertices: bool) -> Path:
    case_dir = root / "case_0"
    raw = case_dir / "data" / "raw"
    raw.mkdir(parents=True)
    positions = {
        1: [0.0, 0.0, 0.0],
        2: [1.0, 0.0, 0.0],
        3: [1.0, 1.0, 0.0],
        4: [0.0, 0.0, 1.0],
        5: [1.0, 0.0, 1.0],
        6: [1.0, 1.0, 1.0],
    }
    vertices = [
        {"id": vertex_id, "position": positions[vertex_id]}
        for vertex_id in positions
    ]
    if ambiguous_wall_vertices:
        walls = [
            {"id": wall_id, "name": f"wall{wall_id}", "position": [0, 0, 0],
             "vertices": vertices, "facets": []}
            for wall_id in (1, 2)
        ]
    else:
        walls = [
            {
                "id": wall_id,
                "name": f"wall{wall_id}",
                "position": [0, 0, 0],
                "vertices": vertices[(wall_id - 1) * 3 : wall_id * 3],
                "facets": [{
                    "id": wall_id,
                    "position": [2.0 / 3.0, 1.0 / 3.0, float(wall_id - 1)],
                    "normal": [0, 0, 1],
                    "vertex_ids": [
                        vertex["id"]
                        for vertex in vertices[(wall_id - 1) * 3 : wall_id * 3]
                    ],
                }],
            }
            for wall_id in (1, 2)
        ]
    static = {
        "dimension": 3,
        "balls": {
            "count": 1,
            "balls": [{"id": 1, "x": 0.0, "y": 0.0, "z": 0.0, "radius": 0.1}],
        },
        "walls": {"count": len(walls), "walls": walls},
    }
    (case_dir / "data" / "static.json").write_text(
        json.dumps(static), encoding="utf-8"
    )
    frame_rows = [
        [frame, frame, float(frame), 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, "cycle", 1]
        for frame in (1, 2)
    ]
    _write_csv(
        raw / "frame_index.csv",
        [
            "frame_id", "cycle", "mechanical_time_total", "ball_count",
            "wall1_x", "wall1_y", "wall1_z", "wall2_x", "wall2_y", "wall2_z",
            "top_force_magnitude", "bottom_force_magnitude", "callback_calls",
            "sample_mode", "sample_value",
        ],
        frame_rows,
    )
    _write_csv(
        raw / "ball_frames.csv",
        ["frame_id", "ball_id", "x", "y", "z", "radius"],
        [[frame, 1, 0.0, 0.0, 0.0, 0.1] for frame in (1, 2)],
    )
    _write_csv(
        raw / "wall_vertices.csv",
        ["frame_id", "vertex_id", "x", "y", "z"],
        [
            [frame, vertex["id"], *vertex["position"]]
            for frame in (1, 2)
            for vertex in vertices
        ],
    )
    return case_dir


class WallTopologyStandardizationTests(unittest.TestCase):
    def test_ambiguous_static_membership_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            case_dir = _make_case(Path(temp), ambiguous_wall_vertices=True)
            with self.assertRaisesRegex(LegacyDataError, "ambiguous Wall identity"):
                load_legacy_case(case_dir)

    def test_explicit_wall_membership_still_loads(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            case_dir = _make_case(Path(temp), ambiguous_wall_vertices=False)
            legacy = load_legacy_case(case_dir)
        self.assertEqual(legacy["dimension"], 3)
        self.assertEqual(set(legacy["wall_frames"][1]), {1, 2})

    def test_valid_wall_topology_standardizes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_root = root / "input"
            _make_case(input_root, ambiguous_wall_vertices=False)
            output = root / "standardized"
            standardize_experiment(
                input_root, output, experiment_id="wall-topology-test"
            )
            report = json.loads(
                (output / "validation_report.json").read_text(encoding="utf-8")
            )
        self.assertEqual(report["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
