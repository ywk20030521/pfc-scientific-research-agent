from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

from pfc_headless.model_build import (  # noqa: E402
    ModelBuildError,
    apply_compiled_build,
    build_brazilian_spec,
    build_direct_shear_spec,
    build_preset,
    build_triaxial_spec,
    build_ucs_spec,
    compile_program,
    compile_spec,
    plan_manual_queries,
    write_script_bundle,
)
from pfc_headless.script_compiler.compiler import PROGRAM_SPEC_SCHEMA  # noqa: E402
from pfc_headless.simulation import preflight_config  # noqa: E402

ADAPTER = ROOT / "scripts" / "hl_gateway_adapter.py"

# Representative real Itasca MCP manual payloads (verified via MCP tools for PFC 9.0).
# Includes both browse-style entries (category+command+doc) and query-style (path+syntax).
OFFICIAL_MANUAL_DOCS_9_0 = [
    {
        "category": "wall",
        "command": "servo",
        "version": "9.0",
        "doc": {
            "syntax": "wall servo keyword ... [range]",
            "command": "servo",
            "keywords": [
                {"name": "activate", "syntax": "activate <b>"},
                {"name": "force", "syntax": "force <v>"},
                {"name": "gain-factor", "syntax": "gain-factor <f>"},
                {"name": "velocity-max", "syntax": "velocity-max <f>"},
            ],
        },
    },
    {
        "category": "ball",
        "command": "generate",
        "version": "9.0",
        "doc": {
            "syntax": "ball generate keyword ... [range]",
            "command": "generate",
            "keywords": [
                {"name": "radius", "syntax": "radius <fradlow>[<fradhi>]"},
                {"name": "cubic", "syntax": "cubic"},
                {"name": "hexagonal", "syntax": "hexagonal"},
                {"name": "box", "syntax": "box <fxmin> <fxmax> ..."},
            ],
        },
    },
    {"path": "contact cmat", "name": "contact cmat", "version": "9.0", "syntax": "contact cmat ..."},
    {"path": "contact method", "name": "contact method", "version": "9.0", "syntax": "contact method ..."},
    {"path": "model new", "version": "9.0", "syntax": "model new"},
    {"path": "model domain", "version": "9.0", "syntax": "model domain extent ..."},
    {"path": "model random", "version": "9.0", "syntax": "model random <i>"},
    {"path": "model large-strain", "version": "9.0", "syntax": "model large-strain ..."},
    {"path": "model clean", "version": "9.0", "syntax": "model clean"},
    {"path": "model solve", "version": "9.0", "syntax": "model solve ..."},
    {"path": "ball attribute", "version": "9.0", "syntax": "ball attribute ..."},
    {"path": "ball delete", "version": "9.0", "syntax": "ball delete ..."},
    {"path": "wall generate", "version": "9.0", "syntax": "wall generate ..."},
    {"path": "wall attribute", "version": "9.0", "syntax": "wall attribute ..."},
    {"path": "cycle", "version": "9.0", "syntax": "cycle <i>"},
    {"path": "pfc command custom", "version": "9.0", "syntax": "custom"},
]


class RnaPresetTests(unittest.TestCase):
    def test_all_presets_compile_and_pass_hl_static_preflight(self) -> None:
        base_cfg = {
            "run_id": "placeholder", "case_id": 0, "setup": [], "solve": "",
            "sample_mode": "cycle", "sample_stride_cycles": 5000,
        }
        for name in (
            "uniaxial_compression", "brazilian_tensile_splitting",
            "triaxial_compression", "direct_shear",
        ):
            program_spec = build_preset(name)
            compiled = compile_spec(program_spec)
            self.assertEqual(compiled["status"], "PASS")
            self.assertEqual(compiled["manifest"]["compiler_role"], "HL_SCRIPT_COMPILER")
            self.assertEqual(compiled["manifest"]["unreferenced_numeric_parameters"], [])
            self.assertEqual(
                compiled["manifest"]["manual_verification_status"], "NOT_VERIFIED_OFFLINE"
            )
            applied = apply_compiled_build(dict(base_cfg), compiled)
            pf = preflight_config(applied)
            self.assertEqual(pf["status"], "PASS", (name, pf))

    def test_presets_are_deterministic_and_hash_consistent(self) -> None:
        for builder in (build_ucs_spec, build_brazilian_spec, build_triaxial_spec, build_direct_shear_spec):
            a = compile_spec(builder())
            b = compile_spec(builder())
            self.assertEqual(a["spec_sha256"], b["spec_sha256"])
            self.assertEqual(a["commands_sha256"], b["commands_sha256"])
            self.assertEqual(a["manifest"]["script_bundle_sha256"], b["manifest"]["script_bundle_sha256"])
            for info in a["bundle"]["scripts"].values():
                if info["language"] != "json":
                    digest = hashlib.sha256(info["content"].encode("utf-8")).hexdigest()
                    self.assertEqual(digest, info["sha256"])


class RnaProjectSnapshotTests(unittest.TestCase):
    def test_new_run_snapshot_records_compiler_provenance(self) -> None:
        from pfc_headless.contracts import make_case, make_project
        from pfc_headless.project import Project

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            case_dir = root / "cases" / "case_0"
            case_dir.mkdir(parents=True)
            config = {
                "run_id": "placeholder", "case_id": 0, "setup": [], "solve": "",
                "sample_mode": "cycle", "sample_stride_cycles": 500,
            }
            (case_dir / "case_config.json").write_text(json.dumps(config), encoding="utf-8")
            case = make_case(case_id=0, case_name="case0", engine_dimension=3, config_path="cases/case_0/case_config.json")
            (case_dir / "case.json").write_text(json.dumps(case), encoding="utf-8")
            document = make_project(project_id="p_compiler", project_name="compiler_project", project_root=str(root))
            document["cases"] = [{"case_id": 0, "path": "cases/case_0/case.json"}]
            (root / "project.json").write_text(json.dumps(document), encoding="utf-8")

            compiled = compile_spec(build_triaxial_spec())
            project = Project.open(root)
            created = project.new_run(
                0, run_id="tri_run_1",
                build_patch=compiled["config_patch"], build_manifest=compiled["manifest"],
            )
            self.assertEqual(created["config"]["setup"], compiled["config_patch"]["setup"])
            self.assertEqual(created["config"]["solve"], "model solve time 0.1")
            self.assertEqual(created["config"]["build_provenance"]["compiler_role"], "HL_SCRIPT_COMPILER")
            self.assertTrue((created["run_root"] / "input" / "build_manifest.json").is_file())


class RnaCentralDogmaTests(unittest.TestCase):
    def test_open_experiment_types_are_never_whitelist_rejected(self) -> None:
        for label in (
            "triaxial_compression", "direct_shear", "uniaxial_creep_test",
            "freeze_thaw_coupled_custom", "point_load_brazilian_variant", "冻融循环耦合试验",
        ):
            program_spec = {
                "schema": PROGRAM_SPEC_SCHEMA, "plan_id": "p_" + label, "experiment_type": label,
                "dimension": 3, "seed": 42,
                "parameters": {"vel": -0.003, "dur": 0.2},
                "stages": [
                    {"op": "model_init", "domain": [-1, 1, -1, 1, 0, 2]},
                    {"op": "pfc_commands", "commands": ["ball generate radius 0.02 box -0.1 0.1 -0.1 0.1 0 0.2"]},
                    {"op": "wall_velocity", "axis": "z", "velocity_m_s": "${vel}", "range": "name 'top'"},
                    {"op": "solve", "time_s": "${dur}"},
                ],
                "execution": {"fracture_observer": False, "segment_cycles": 5000},
            }
            compiled = compile_spec(program_spec)
            self.assertEqual(compiled["manifest"]["recipe_id"], label)
            self.assertEqual(compiled["config_patch"]["solve"], "model solve time 0.2")
            # No hidden solver duration or wall adjustment was injected.
            self.assertFalse(compiled["config_patch"]["build_adjust_walls"])

    def test_legacy_unknown_recipe_still_rejected(self) -> None:
        legacy = {
            "spec_version": "1.0.0", "recipe_id": "not_a_real_legacy_recipe",
            "dimension": 3, "seed": 1,
            "geometry": {"shape": "cylinder", "radius_m": 0.025, "height_m": 0.05},
            "particles": {"radius_m": 0.002, "density_kg_m3": 2600.0, "damping": 0.7},
            "contact_model": {"type": "linear", "emod_pa": 1e10, "kratio": 2.0, "friction": 0.5},
            "loading": {"axis": "z", "target_strain": 0.01, "duration_s": 0.1},
            "solve": {"settle_cycles": 100, "segment_cycles": 100, "max_segments": 10},
            "sampling": {"interval_cycles": 100, "capture_contacts": False, "fracture_observer": False},
        }
        with self.assertRaises(ModelBuildError) as ctx:
            compile_spec(legacy)
        self.assertEqual(ctx.exception.code, "MODEL_RECIPE_UNKNOWN")

    def test_no_hidden_physical_default_overrides_wall_friction(self) -> None:
        program_spec = build_ucs_spec(wall_friction=0.07, friction=0.63)
        setup = compile_spec(program_spec)["config_patch"]["setup"]
        default_cmat = next(s for s in setup if s.startswith("contact cmat default"))
        add_cmat = next(s for s in setup if s.startswith("contact cmat add"))
        self.assertIn("model linear", default_cmat)
        self.assertIn("property fric 0.07", default_cmat)
        self.assertIn("model linearpbond", add_cmat)
        self.assertIn("property fric 0.63", add_cmat)
        self.assertTrue(add_cmat.endswith("range contact type 'ball-ball'"))

    def test_missing_parameter_reference_rejected_and_unused_reported(self) -> None:
        program_spec = {
            "schema": PROGRAM_SPEC_SCHEMA, "plan_id": "missing_ref", "dimension": 2, "seed": 1,
            "parameters": {"a": 1.5, "unused_n": 99},
            "stages": [
                {"op": "pfc_commands", "commands": ["ball generate radius ${missing_key}"]},
                {"op": "solve", "time_s": "${a}"},
            ],
        }
        with self.assertRaises(ModelBuildError) as ctx:
            compile_spec(program_spec)
        self.assertEqual(ctx.exception.code, "SPEC_PARAMETER_REFERENCE_MISSING")

        program_spec["parameters"] = {"a": 1.5, "unused_n": 99}
        program_spec["stages"] = [
            {"op": "pfc_commands", "commands": ["ball generate radius ${a}"]},
            {"op": "solve", "time_s": "${a}"},
        ]
        program_spec["execution"] = {"fracture_observer": False}
        out = compile_spec(program_spec)
        self.assertEqual(out["manifest"]["unreferenced_numeric_parameters"], ["parameters.unused_n"])

    def test_stage_order_preserved_across_multiple_solve_stages(self) -> None:
        # Consolidation solve THEN shear velocity THEN shear solve: HL runs setup first
        # and solve second, so transcriber must place stage 0 solve before stage 2 command.
        program_spec = {
            "schema": PROGRAM_SPEC_SCHEMA, "plan_id": "ordered_stages", "dimension": 3, "seed": 5,
            "parameters": {},
            "stages": [
                {"op": "pfc_commands", "commands": ["wall attribute velocity-z 0.0 range name top"]},
                {"op": "solve", "cycles": 200},
                {"op": "pfc_commands", "commands": ["MARKER_AFTER_CONSOLIDATION"]},
                {"op": "solve", "time_s": 0.5},
            ],
        }
        # Remove model solve check; fracture observer off.
        program_spec["execution"] = {"fracture_observer": False}
        compiled = compile_spec(program_spec)
        setup = compiled["config_patch"]["setup"]
        self.assertIn("model solve cycles 200", setup)
        idx_solve1 = setup.index("model solve cycles 200")
        idx_marker = next(i for i, s in enumerate(setup) if "MARKER_AFTER_CONSOLIDATION" in s)
        self.assertLess(idx_solve1, idx_marker)
        self.assertEqual(compiled["config_patch"]["solve"], "model solve time 0.5")

    def test_fish_function_and_python_driver_are_well_formed(self) -> None:
        program_spec = {
            "schema": PROGRAM_SPEC_SCHEMA, "plan_id": "fish_test", "dimension": 3, "seed": 3,
            "parameters": {"gain": 2.0},
            "stages": [
                {"op": "fish_function", "name": "scale_gain", "args": ["x"],
                 "body": ["scale_gain := x"]},
                {"op": "solve", "time_s": 0.1},
            ],
            "execution": {"fracture_observer": False},
        }
        out = compile_spec(program_spec)
        fish_blocks = [s for s in out["config_patch"]["setup"] if s.startswith("fish define")]
        self.assertEqual(len(fish_blocks), 1)
        self.assertIn("fish define scale_gain(x)", fish_blocks[0])
        self.assertTrue(fish_blocks[0].rstrip().endswith("end"))
        py_text = out["bundle"]["scripts"]["experiment_driver.py"]["content"]
        # Syntax-compile the generated Python script_bundle artifact without executing it.
        compile(py_text, "experiment_driver.py", "exec")
        dat_text = out["bundle"]["scripts"]["experiment.dat"]["content"]
        self.assertIn("fish define scale_gain(x)", dat_text)
        self.assertIn("model solve time 0.1", dat_text)

        with tempfile.TemporaryDirectory() as tmp:
            paths = write_script_bundle(out, tmp)
            self.assertEqual(len(paths), 3)
            for p in paths.values():
                self.assertTrue(Path(p).is_file())
                self.assertGreater(Path(p).stat().st_size, 0)


class RnaManualOffloadTests(unittest.TestCase):
    def test_plan_manual_queries_targets_itasca_mcp_pfc_9(self) -> None:
        queries = plan_manual_queries(build_triaxial_spec())
        cmds = [q["arguments"]["path"] for q in queries]
        self.assertIn("wall servo", cmds)
        self.assertIn("ball generate", cmds)
        for q in queries:
            self.assertEqual(q["service"], "itasca-mcp")
            self.assertEqual(q["tool"], "itasca_browse_doc")
            self.assertEqual(q["arguments"]["source"], "commands")
            self.assertEqual(q["arguments"]["software"], "pfc")
            self.assertEqual(q["arguments"]["version"], "9.0")
        legacy = plan_manual_queries(build_triaxial_spec(), tool_surface="legacy")
        legacy_cmds = [q["arguments"]["command"] for q in legacy]
        self.assertIn("wall servo", legacy_cmds)
        for q in legacy:
            self.assertEqual(q["tool"], "itasca_browse_commands")
            self.assertEqual(q["arguments"]["version"], "9.0")

    def test_manual_evidence_pass_and_partial_never_fake_pass(self) -> None:
        tri = build_triaxial_spec()
        tri["manual_evidence"] = OFFICIAL_MANUAL_DOCS_9_0
        out = compile_spec(tri)
        mv = out["bundle"]["manual_verification"]
        # All commands in triaxial preset are in OFFICIAL_MANUAL_DOCS_9_0.
        self.assertEqual(mv["status"], "PASS_AGAINST_ITASCA_MCP_MANUAL", mv)
        self.assertEqual(mv["unverified"], [])
        self.assertEqual(out["manifest"]["manual_verification_status"], mv["status"])

        # Remove `wall servo` evidence -> must NOT claim full PASS.
        partial_docs = [d for d in OFFICIAL_MANUAL_DOCS_9_0 if (d.get("doc") or {}).get("command") != "servo"]
        tri2 = build_triaxial_spec()
        tri2["manual_evidence"] = partial_docs
        out2 = compile_spec(tri2)
        mv2 = out2["bundle"]["manual_verification"]
        self.assertIn("wall servo", mv2["unverified"])
        self.assertNotEqual(mv2["status"], "PASS_AGAINST_ITASCA_MCP_MANUAL")
        self.assertTrue(mv2["suggested_queries"])

        # Strict mode -> hard block when evidence missing.
        with self.assertRaises(ModelBuildError) as ctx:
            compile_spec(tri2, strict_manual=True)
        self.assertEqual(ctx.exception.code, "SPEC_MANUAL_INCOMPLETE")

    def test_wrong_manual_version_rejected(self) -> None:
        tri = build_ucs_spec()
        old_docs = [
            {"path": "model new", "version": "7.0"},
        ]
        tri["manual_evidence"] = old_docs
        out = compile_spec(tri)
        mv = out["bundle"]["manual_verification"]
        self.assertTrue(mv["rejected"])
        self.assertEqual(mv["status"], "REJECTED_BY_MANUAL_EVIDENCE")
        with self.assertRaises(ModelBuildError) as ctx:
            compile_spec(tri, strict_manual=True)
        self.assertEqual(ctx.exception.code, "SPEC_MANUAL_REJECTED")

    def test_live_manual_lookup_callback_and_raw_mcp_envelope(self) -> None:
        def lookup(head: str, version: str):
            self.assertEqual(version, "9.0")
            return {"path": head, "version": "9.0"}

        out = compile_spec(build_ucs_spec(), manual_lookup=lookup)
        self.assertEqual(out["bundle"]["manual_verification"]["status"], "PASS_AGAINST_ITASCA_MCP_MANUAL")

        raw_envelope = {
            "ok": True,
            "data": {"entries": OFFICIAL_MANUAL_DOCS_9_0, "summary": {"version": "9.0", "software": "pfc"}},
        }
        tri = build_triaxial_spec()
        tri["manual_evidence"] = raw_envelope
        out2 = compile_spec(tri)
        self.assertEqual(out2["bundle"]["manual_verification"]["status"], "PASS_AGAINST_ITASCA_MCP_MANUAL")


class RnaAdapterCliTests(unittest.TestCase):
    def test_hl_gateway_adapter_compile_cli_supports_program_spec(self) -> None:
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "model.json"
            program_spec = build_triaxial_spec()
            cmd = [
                sys.executable, str(ADAPTER), "compile",
                "--spec", json.dumps(program_spec, ensure_ascii=False),
                "--output", str(out_file),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
            saved = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "PASS")
            self.assertEqual(saved["manifest"]["compiler_role"], "HL_SCRIPT_COMPILER")
            self.assertIn("experiment_driver.py", saved["bundle"]["scripts"])


class RnaCompilerModuleCliTests(unittest.TestCase):
    """Public `python -m pfc_headless.script_compiler` entry over spec files."""

    PRESETS = (
        "uniaxial_compression",
        "brazilian_tensile_splitting",
        "triaxial_compression",
        "direct_shear",
    )

    def _run(self, *args: str):
        import os
        import subprocess

        env = dict(os.environ)
        headless_scripts = ROOT / "skills" / "pfc-headless" / "scripts"
        env["PYTHONPATH"] = str(headless_scripts) + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, "-m", "pfc_headless.script_compiler", *args],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
        )

    def _write_spec(self, path: Path, spec: dict) -> Path:
        path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return path

    def test_plan_spec_file_roundtrip_for_all_four_presets(self) -> None:
        for name in self.PRESETS:
            with self.subTest(preset=name), tempfile.TemporaryDirectory() as tmp:
                spec_file = self._write_spec(Path(tmp) / "spec.json", build_preset(name))
                out_dir = Path(tmp) / "out"
                proc = self._run("plan", "--spec-file", str(spec_file), "--out-dir", str(out_dir))
                self.assertEqual(proc.returncode, 0, proc.stderr[-600:])
                info = json.loads(proc.stdout)
                self.assertEqual(info["status"], "PASS")
                self.assertEqual(info["preflight"], "PASS")
                self.assertTrue(Path(info["files"]["plan_json"]).is_file())

                verify = self._run("verify-plan", "--plan", info["files"]["plan_json"])
                self.assertEqual(verify.returncode, 0, verify.stderr[-600:])
                vinfo = json.loads(verify.stdout)
                self.assertFalse(vinfo["recompiled"])
                self.assertEqual(vinfo["plan_hash"], info["plan_hash"])

    def test_plan_alias_matches_spec_file_and_bad_inputs_fail_without_residue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec_file = self._write_spec(
                Path(tmp) / "spec.json", build_preset("uniaxial_compression")
            )
            out_spec = Path(tmp) / "out_spec"
            out_alias = Path(tmp) / "out_alias"
            p_spec = self._run("plan", "--spec-file", str(spec_file), "--out-dir", str(out_spec))
            p_alias = self._run(
                "plan", "--program_spec-file", str(spec_file), "--out-dir", str(out_alias)
            )
            self.assertEqual(p_spec.returncode, 0, p_spec.stderr[-600:])
            self.assertEqual(p_alias.returncode, 0, p_alias.stderr[-600:])
            self.assertEqual(
                json.loads(p_spec.stdout)["plan_hash"], json.loads(p_alias.stdout)["plan_hash"]
            )

            out_missing = Path(tmp) / "out_missing"
            p_missing = self._run("plan", "--out-dir", str(out_missing))
            self.assertNotEqual(p_missing.returncode, 0)
            self.assertFalse(out_missing.exists())

            other_file = self._write_spec(
                Path(tmp) / "other.json", build_preset("direct_shear")
            )
            out_conflict = Path(tmp) / "out_conflict"
            p_conflict = self._run(
                "plan", "--spec-file", str(spec_file), "--program_spec-file", str(other_file),
                "--out-dir", str(out_conflict),
            )
            self.assertNotEqual(p_conflict.returncode, 0)
            self.assertFalse(out_conflict.exists())

            bad_file = Path(tmp) / "bad.json"
            bad_file.write_text("{not json", encoding="utf-8")
            out_bad = Path(tmp) / "out_bad"
            p_bad = self._run("plan", "--spec-file", str(bad_file), "--out-dir", str(out_bad))
            self.assertNotEqual(p_bad.returncode, 0)
            self.assertNotIn("PASS", p_bad.stdout)
            self.assertFalse(out_bad.exists())


if __name__ == "__main__":
    unittest.main()
