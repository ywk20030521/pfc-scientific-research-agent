from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "pfc-headless" / "scripts" / "specimen_builder.py"
SPEC = importlib.util.spec_from_file_location("specimen_builder", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
SPECIMEN_BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SPECIMEN_BUILDER)


class SpecimenBuilderTests(unittest.TestCase):
    def test_linearpbond_script_activates_bonds_after_cmat_apply(self) -> None:
        result = SPECIMEN_BUILDER.build({
            "geometry": "cylinder",
            "radius_m": 0.025,
            "height_m": 0.1,
            "ball_radius_m": 0.002,
            "contact_model": "linearpbond",
        })
        self.assertEqual(result["errors"], [])
        lines = result["script"].splitlines()
        commands = [line.split("#", 1)[0].strip() for line in lines]
        apply_index = commands.index("contact cmat apply")
        bond_command = (
            "contact method bond gap 0.0 "
            "range contact type 'ball-ball'"
        )
        self.assertIn(bond_command, commands)
        bond_index = commands.index(bond_command)
        pb_deformability = (
            "contact method pb_deformability emod 1e+10 kratio 2.5 "
            "range contact type 'ball-ball'"
        )
        self.assertIn(pb_deformability, commands)
        self.assertLess(bond_index, commands.index(pb_deformability))
        cycle_index = next(
            index
            for index, line in enumerate(lines)
            if line.startswith("cycle ")
        )
        self.assertLess(apply_index, bond_index)
        self.assertLess(bond_index, cycle_index)


if __name__ == "__main__":
    unittest.main()
