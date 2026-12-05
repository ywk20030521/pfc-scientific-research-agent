from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

from standardize.converter import _entity_change_report  # noqa: E402


class EntityChangeReportTests(unittest.TestCase):
    def test_added_removed_and_radius_changes(self) -> None:
        arrays = {
            "frame_offsets": np.array([0, 3, 6, 9], dtype=np.int64),
            "cycle": np.array([0, 10, 20], dtype=np.int64),
            "mechanical_time_total": np.array([0.0, 1.0, 2.0]),
            "ball_id": np.array([1, 2, 3, 1, 3, 4, 1, 3, 4], dtype=np.int64),
            "ball_radius": np.array(
                [0.1, 0.1, 0.1, 0.1, 0.2, 0.1, 0.1, 0.2, 0.2]
            ),
        }
        report = _entity_change_report(arrays)
        self.assertEqual(report["added_id_count"], 1)
        self.assertEqual(report["removed_id_count"], 1)
        self.assertEqual(report["frames"][1]["added_ids"], [4])
        self.assertEqual(report["frames"][1]["removed_ids"], [2])
        self.assertEqual(
            report["frames"][1]["radius_changes"],
            {"3": {"before": 0.1, "after": 0.2}},
        )
        self.assertEqual(
            report["frames"][2]["radius_changes"],
            {"4": {"before": 0.1, "after": 0.2}},
        )

    def test_first_frame_has_no_changes(self) -> None:
        arrays = {
            "frame_offsets": np.array([0, 2], dtype=np.int64),
            "cycle": np.array([0], dtype=np.int64),
            "mechanical_time_total": np.array([0.0]),
            "ball_id": np.array([2, 1], dtype=np.int64),
            "ball_radius": np.array([0.2, 0.1]),
        }
        report = _entity_change_report(arrays)
        self.assertEqual(report["frames"][0]["added_ids"], [])
        self.assertEqual(report["frames"][0]["removed_ids"], [])
        self.assertEqual(report["frames"][0]["radius_changes"], {})


if __name__ == "__main__":
    unittest.main()
