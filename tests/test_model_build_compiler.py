from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADLESS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS))

from pfc_headless.contracts import make_case, make_project  # noqa: E402
from pfc_headless.model_build import (  # noqa: E402
    ModelBuildError,
    apply_compiled_build,
    compile_spec,
)
from pfc_headless.project import Project  # noqa: E402
from pfc_headless.simulation import _build_dimension_mismatch  # noqa: E402


def _spec(**updates):
    spec = {
        "spec_version": "1.0.0",
        "recipe_id": "bonded_specimen",
        "dimension": 3,
        "seed": 10001,
        "geometry": {
            "shape": "cylinder",
            "radius_m": 0.025,
            "height_m": 0.100,
        },
        "particles": {
            "radius_m": 0.002,
            "density_kg_m3": 2600.0,
            "damping": 0.7,
        },
        "contact_model": {
            "type": "linearpbond",
            "emod_pa": 1.0e10,
            "kratio": 2.5,
            "friction": 0.5,
            "pb_tensile_pa": 4.0e6,
            "pb_cohesion_pa": 4.0e7,
            "pb_friction_deg": 30.0,
        },
        "loading": {
            "axis": "z",
            "target_strain": 0.02,
            "duration_s": 100.0,
        },
        "solve": {
            "settle_cycles": 1000,
            "segment_cycles": 5000,
            "max_segments": 10000,
        },
        "sampling": {
            "interval_cycles": 5000,
            "capture_contacts": False,
            "fracture_observer": True,
        },
    }
    spec.update(updates)
    return spec


def _spec_2d(**updates):
    spec = _spec(
        recipe_id="bonded_specimen_2d",
        dimension=2,
        geometry={
            "shape": "rectangle",
            "width_m": 0.05,
            "height_m": 0.10,
        },
        loading={"axis": "y", "target_strain": 0.02, "duration_s": 100.0},
    )
    spec.update(updates)
    return spec


class ModelBuildCompilerTests(unittest.TestCase):
    def test_cylinder_compiles_to_executable_commands(self) -> None:
        compiled = compile_spec(_spec())
        commands = compiled["config_patch"]["setup"]
        self.assertIn("model new", commands)
        self.assertIn(
            "ball delete range cylinder end-1 0 0 0 end-2 0 0 0.1 radius 0.025 not",
            commands,
        )
        self.assertIn(
            "contact method bond gap 0.0 range contact type 'ball-ball'",
            commands,
        )
        self.assertTrue(
            any(command.startswith("wall generate name 'bottom' polygon") for command in commands)
        )
        self.assertTrue(
            any(command.startswith("wall generate name 'top' polygon") for command in commands)
        )
        self.assertEqual(compiled["config_patch"]["solve"], "model solve time 100")
        for wall, z in (("bottom", "-0.002"), ("top", "0.102")):
            line = next(c for c in commands if c.startswith(f"wall generate name '{wall}'"))
            self.assertEqual(line.count(f",{z})"), 4)
        self.assertEqual(compiled["config_patch"]["solve_segment_cycles"], 5000)
        self.assertEqual(compiled["config_patch"]["capture_engine"], "python")
        self.assertEqual(compiled["manifest"]["status"], "COMPILED")
        self.assertGreater(compiled["manifest"]["estimated_ball_count"], 0)

    def test_bonded_recipe_sets_parallel_bond_stiffness(self) -> None:
        # PFC3D 9.0's `method deformability` only derives the LINEAR contact
        # stiffness; without an explicit pb_kn/pb_ks the bonds are created with
        # zero stiffness and carry no load (verified on a live PFC3D 9.0 run).
        compiled = compile_spec(_spec())
        commands = compiled["config_patch"]["setup"]
        cmat = next(
            command
            for command in commands
            if command.startswith("contact cmat default model linearpbond")
        )
        self.assertIn("pb_kn ", cmat)
        self.assertIn("pb_ks ", cmat)
        stiffness = compiled["manifest"]["bond_stiffness"]
        self.assertAlmostEqual(
            stiffness["pb_kn_pa_per_m"], 1.0e10 / (2 * 0.002)
        )
        self.assertAlmostEqual(
            stiffness["pb_ks_pa_per_m"], stiffness["pb_kn_pa_per_m"] / 2.5
        )
        self.assertIn("%g" % stiffness["pb_kn_pa_per_m"], cmat)

    def test_disc_bonds_touching_neighbours_despite_roundoff(self) -> None:
        spec = _spec(recipe_id="brazilian_disc")
        spec["particles"]["radius_m"] = 0.0012
        spec["geometry"]["height_m"] = 0.025
        spec["loading"]["axis"] = "x"
        setup = compile_spec(spec)["config_patch"]["setup"]
        cmat = next(s for s in setup if "property pb_kn" in s)
        self.assertIn("pb_kn 4.16667e+12", cmat)
        proximity = next(s for s in setup if s.startswith("contact cmat proximity"))
        gap = float(proximity.split()[-1])
        self.assertGreater(gap, 1.31e-18)
        self.assertLessEqual(gap, 1.2e-15)
        self.assertLess(setup.index(proximity), setup.index("model clean"))
        self.assertIn("contact method bond gap %g range contact type 'ball-ball'" % gap, setup)

    def test_box_geometry_has_no_cylinder_trim(self) -> None:
        spec = _spec(
            geometry={
                "shape": "box",
                "width_m": 0.05,
                "depth_m": 0.05,
                "height_m": 0.1,
            }
        )
        commands = compile_spec(spec)["config_patch"]["setup"]
        self.assertFalse(any("ball delete" in command for command in commands))

    def test_2d_rectangle_compiles_to_executable_commands(self) -> None:
        compiled = compile_spec(_spec_2d())
        commands = compiled["config_patch"]["setup"]
        self.assertEqual(compiled["recipe_id"], "bonded_specimen_2d")
        self.assertEqual(compiled["config_patch"]["load_axis"], "y")
        self.assertIn("model domain extent -0.0625 0.0625 -0.01 0.12", commands)
        self.assertIn(
            "ball generate radius 0.002 cubic box -0.025 0.025 0 0.1",
            commands,
        )
        self.assertIn(
            "wall generate name 'bottom' plane position (0,0) dip 0", commands
        )
        self.assertIn(
            "wall generate name 'top' plane position (0,0.1) dip 0", commands
        )
        self.assertIn(
            "wall attribute velocity (0,0) range name 'bottom'", commands
        )
        self.assertIn(
            "wall attribute velocity-y -2e-05 range name 'top'", commands
        )
        self.assertFalse(any("polygon" in command for command in commands))
        self.assertFalse(any("ball delete" in command for command in commands))
        self.assertEqual(compiled["manifest"]["engine"], "pfc2d")
        self.assertEqual(compiled["manifest"]["dimension"], 2)
        self.assertEqual(compiled["manifest"]["estimated_ball_count"], 300)
        self.assertEqual(
            compiled["manifest"]["loading"]["characteristic_length_m"], 0.1
        )

    def test_2d_bond_stiffness_uses_stress_per_displacement(self) -> None:
        compiled = compile_spec(_spec_2d())
        cmat = next(
            command
            for command in compiled["config_patch"]["setup"]
            if command.startswith("contact cmat default model linearpbond")
        )
        stiffness = compiled["manifest"]["bond_stiffness"]
        self.assertAlmostEqual(stiffness["pb_kn_pa_per_m"], 2.5e12)
        self.assertAlmostEqual(stiffness["pb_ks_pa_per_m"], 1.0e12)
        self.assertIn("pb_kn 2.5e+12", cmat)
        self.assertIn("E/L", stiffness["basis"])

    def test_2d_recipe_rejects_non_rectangle_geometry(self) -> None:
        spec = _spec_2d(
            geometry={"shape": "cylinder", "radius_m": 0.025, "height_m": 0.1}
        )
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(spec)
        self.assertEqual(caught.exception.code, "MODEL_GEOMETRY_INVALID")

    def test_rectangle_geometry_is_rejected_for_pfc3d_recipe(self) -> None:
        spec = _spec(
            geometry={"shape": "rectangle", "width_m": 0.05, "height_m": 0.1}
        )
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(spec)
        self.assertEqual(caught.exception.code, "MODEL_GEOMETRY_INVALID")

    def test_dimension_must_match_the_recipe(self) -> None:
        spec = _spec_2d(dimension=3)
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(spec)
        self.assertEqual(
            caught.exception.code, "MODEL_RECIPE_UNSUPPORTED_DIMENSION"
        )

    def test_2d_recipe_loads_only_along_y(self) -> None:
        spec = _spec_2d(
            loading={"axis": "z", "target_strain": 0.02, "duration_s": 100.0}
        )
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(spec)
        self.assertEqual(caught.exception.code, "MODEL_RECIPE_UNSUPPORTED_AXIS")

    def test_build_dimension_mismatch_is_reported(self) -> None:
        self.assertIsNone(_build_dimension_mismatch(2, "PFC2D_CONSOLE", 2))
        self.assertIn(
            "instance engine",
            str(_build_dimension_mismatch(2, "PFC3D_CONSOLE", 2)),
        )
        self.assertIn(
            "case is PFC3D",
            str(_build_dimension_mismatch(2, "PFC2D_CONSOLE", 3)),
        )
        self.assertIn(
            "cannot determine",
            str(_build_dimension_mismatch(2, "UNKNOWN", 2)),
        )

    def test_compilation_is_deterministic(self) -> None:
        first = compile_spec(_spec())
        second = compile_spec(_spec())
        self.assertEqual(first["spec_sha256"], second["spec_sha256"])
        self.assertEqual(first["commands_sha256"], second["commands_sha256"])
        changed = compile_spec(_spec(seed=10002))
        self.assertNotEqual(first["commands_sha256"], changed["commands_sha256"])

    def test_unknown_field_is_rejected(self) -> None:
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(_spec(unexpected=True))
        self.assertEqual(caught.exception.code, "MODEL_SPEC_UNKNOWN_FIELD")

    def test_undersized_cylinder_is_rejected(self) -> None:
        spec = _spec()
        spec["geometry"]["radius_m"] = 0.005
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(spec)
        self.assertEqual(caught.exception.code, "MODEL_GEOMETRY_INVALID")

    def test_non_z_axis_is_rejected_for_this_recipe(self) -> None:
        spec = _spec()
        spec["loading"]["axis"] = "x"
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(spec)
        self.assertEqual(caught.exception.code, "MODEL_RECIPE_UNSUPPORTED_AXIS")

    def test_bond_fracture_observer_with_linear_is_rejected(self) -> None:
        spec = _spec()
        spec["contact_model"] = {
            "type": "linear",
            "emod_pa": 1.0e10,
            "kratio": 2.5,
            "friction": 0.5,
        }
        with self.assertRaises(ModelBuildError) as caught:
            compile_spec(spec)
        self.assertEqual(caught.exception.code, "MODEL_SAMPLING_INVALID")

    def test_linear_model_compiles_without_bond_command(self) -> None:
        spec = _spec()
        spec["contact_model"] = {
            "type": "linear",
            "emod_pa": 1.0e10,
            "kratio": 2.5,
            "friction": 0.5,
        }
        spec["sampling"]["fracture_observer"] = False
        commands = compile_spec(spec)["config_patch"]["setup"]
        self.assertTrue(
            any(command.startswith("contact cmat default model linear ") for command in commands)
        )
        self.assertFalse(any("contact method bond" in command for command in commands))

    def test_apply_compiled_build_replaces_legacy_empty_setup(self) -> None:
        compiled = compile_spec(_spec())
        applied = apply_compiled_build(
            {"setup": [], "solve": "", "run_id": "legacy"},
            compiled,
        )
        self.assertEqual(applied["setup"], compiled["config_patch"]["setup"])
        self.assertEqual(applied["solve"], "model solve time 100")
        self.assertEqual(applied["build_provenance"]["spec_sha256"], compiled["spec_sha256"])


class ProjectBuildIntegrationTests(unittest.TestCase):
    def test_new_run_records_build_provenance_and_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            case_dir = root / "cases" / "case_0"
            case_dir.mkdir(parents=True)
            config = {
                "run_id": "placeholder",
                "case_id": 0,
                "setup": [],
                "solve": "",
                "sample_mode": "cycle",
                "sample_stride_cycles": 500,
            }
            (case_dir / "case_config.json").write_text(
                json.dumps(config), encoding="utf-8"
            )
            case = make_case(
                case_id=0,
                case_name="case0",
                engine_dimension=3,
                config_path="cases/case_0/case_config.json",
            )
            (case_dir / "case.json").write_text(
                json.dumps(case), encoding="utf-8"
            )
            document = make_project(
                project_id="p1",
                project_name="project",
                project_root=str(root),
            )
            document["cases"] = [
                {"case_id": 0, "path": "cases/case_0/case.json"}
            ]
            (root / "project.json").write_text(
                json.dumps(document), encoding="utf-8"
            )
            compiled = compile_spec(_spec())
            project = Project.open(root)
            created = project.new_run(
                0,
                run_id="run1",
                build_patch=compiled["config_patch"],
                build_manifest=compiled["manifest"],
            )
            rendered = created["config"]
            self.assertEqual(
                rendered["setup"], compiled["config_patch"]["setup"]
            )
            self.assertEqual(rendered["solve"], "model solve time 100")
            self.assertEqual(
                rendered["build_provenance"]["commands_sha256"],
                compiled["commands_sha256"],
            )
            self.assertTrue(
                (created["run_root"] / "input" / "build_manifest.json").is_file()
            )
            manifest = json.loads(
                (created["run_root"] / "input" / "snapshot_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            kinds = {item["kind"] for item in manifest["files"]}
            self.assertIn("build_manifest", kinds)


if __name__ == "__main__":
    unittest.main()
