from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

from pfc_headless.geometry import sample_cross_section  # noqa: E402


def _ring(wall_id: int, radius: float, z: float, count: int = 126) -> dict:
    return {
        "id": wall_id,
        "position": [0.0, 0.0, z],
        "vertices": [
            {
                "id": index,
                "position": [
                    radius * math.cos(2 * math.pi * index / count),
                    radius * math.sin(2 * math.pi * index / count),
                    z,
                ],
            }
            for index in range(count)
        ],
    }


def _disk(wall_id: int, radius: float, z: float, count: int = 63) -> dict:
    return _ring(wall_id, radius, z, count)


class SampleCrossSectionTests(unittest.TestCase):
    def test_cylindrical_specimen_uses_side_wall_radius(self) -> None:
        walls = [_ring(1, 0.0205, 0.0396), _disk(2, 0.021, 0.0016), _disk(3, 0.021, 0.0776)]
        section = sample_cross_section(walls, top_id=3, bottom_id=2, axis_index=2)
        self.assertIsNotNone(section)
        assert section is not None
        self.assertEqual(section["area_basis"], "side_wall_radius")
        self.assertAlmostEqual(section["area0"], math.pi * 0.0205 ** 2, places=10)
        self.assertAlmostEqual(section["side_wall_radius"], 0.0205, places=10)
        # The old bounding-box basis was ~33% larger on the same geometry.
        box = section["transverse_spans"][0]["extent"] * section["transverse_spans"][1]["extent"]
        self.assertGreater(box, section["area0"])

    def test_rectangular_specimen_falls_back_to_bounding_box(self) -> None:
        side = [
            {
                "id": 1,
                "position": [0.0, 0.0, 0.0396],
                "vertices": [
                    {"id": 0, "position": [-0.02, -0.02, 0.0]},
                    {"id": 1, "position": [0.02, -0.02, 0.0]},
                    {"id": 2, "position": [0.02, 0.02, 0.0]},
                    {"id": 3, "position": [-0.02, 0.02, 0.0]},
                ],
            }
        ]
        top = {
            "id": 3,
            "position": [0.0, 0.0, 0.08],
            "vertices": [
                {"id": 0, "position": [-0.02, -0.02, 0.08]},
                {"id": 1, "position": [0.02, -0.02, 0.08]},
                {"id": 2, "position": [0.02, 0.02, 0.08]},
                {"id": 3, "position": [-0.02, 0.02, 0.08]},
            ],
        }
        bottom = dict(top, id=2, position=[0.0, 0.0, 0.0])
        section = sample_cross_section(side + [top], top_id=3, bottom_id=2, axis_index=2)
        self.assertIsNotNone(section)
        assert section is not None
        self.assertEqual(section["area_basis"], "vertex_bounding_box")
        self.assertAlmostEqual(section["area0"], 0.04 * 0.04, places=10)

    def test_two_dimensional_area_is_unit_thickness_length(self) -> None:
        top = {
            "id": 2,
            "position": [0.0, 0.05, 0.0],
            "vertices": [
                {"id": 0, "position": [-0.02, 0.05, 0.0]},
                {"id": 1, "position": [0.02, 0.05, 0.0]},
            ],
        }
        bottom = {
            "id": 1,
            "position": [0.0, -0.05, 0.0],
            "vertices": [
                {"id": 0, "position": [-0.02, -0.05, 0.0]},
                {"id": 1, "position": [0.02, -0.05, 0.0]},
            ],
        }
        section = sample_cross_section(
            [bottom, top], top_id=2, bottom_id=1, axis_index=1, dimension=2
        )
        self.assertIsNotNone(section)
        assert section is not None
        self.assertAlmostEqual(section["area0"], 0.04, places=10)
        self.assertEqual(section["area_kind"], "unit_thickness_length")


if __name__ == "__main__":
    unittest.main()
