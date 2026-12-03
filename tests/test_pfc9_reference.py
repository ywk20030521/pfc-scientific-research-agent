from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = (
    ROOT
    / "skills"
    / "pfc-headless"
    / "references"
    / "pfc3d9_command_pitfalls.md"
)


class Pfc9ReferenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = REFERENCE.read_text(encoding="utf-8")

    def test_bond_activation_requires_contact_method(self) -> None:
        self.assertIn(
            "contact method bond gap 0.0 range contact type 'ball-ball'",
            self.text,
        )
        self.assertIn(
            "`contact cmat apply`",
            self.text,
        )

    def test_api_activity_and_packing_caveats_are_explicit(self) -> None:
        for phrase in (
            "`0 = both sides active`",
            "`2 = neither side active`",
            "`wall.set_vel(value: vec)`",
            "`wall.set_vel((x, y))`",
            "no fixed maximum ball count",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.text)


if __name__ == "__main__":
    unittest.main()
