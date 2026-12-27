"""General mechanism tests for HL script compiler, preflight, gates and binding.

All tests are offline: no PFC process is started and no nonce is consumed on
rejected specifications. Rules under test apply to arbitrary host experiment
types rather than a single case.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HEADLESS = ROOT / "skills" / "pfc-headless" / "scripts"
SCRIPTS = ROOT / "scripts"
for p in (str(HEADLESS), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from pfc_headless.common import HeadlessError  # noqa: E402
from pfc_headless.preflight import preflight_config  # noqa: E402
from pfc_headless.model_build import ModelBuildError, compile_spec  # noqa: E402
from pfc_headless.script_compiler import (  # noqa: E402
    ProgramCompileError,
    build_ucs_spec,
    compile_program_spec,
)
from pfc_headless.script_compiler.planner import (  # noqa: E402
    PLAN_CONTRACT,
    build_execution_plan,
    load_execution_plan,
)
import hl_gateway_adapter as adapter  # noqa: E402
from pfc_plugin import process_runner  # noqa: E402
from pfc_plugin.operation_service import complete_operation  # noqa: E402


def _base_cfg(setup, solve="model solve time 0.01"):
    return {"run_id": "r1", "case_id": 0, "setup": setup, "solve": solve}


def _load_capture_case_module(fake_itasca):
    path = HEADLESS / "capture_case.py"
    spec = importlib.util.spec_from_file_location("capture_case_general_test", path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"itasca": fake_itasca}):
        spec.loader.exec_module(module)
    return module


class GeneralSemanticPreflightTests(unittest.TestCase):
    def test_ball_generate_without_number_fails_preflight(self) -> None:
        with self.assertRaises(HeadlessError) as ctx:
            preflight_config(_base_cfg([
                "model new",
                "ball generate radius 0.003 0.004 tries 10000 box -0.02 0.02 -0.02 0.02 0 0.05",
            ]))
        self.assertIn("BALL_GENERATE_NUMBER_MISSING", str(ctx.exception))

    def test_ball_generate_with_number_or_hexagonal_passes(self) -> None:
        for cmd in (
            "ball generate radius 0.003 number 200 tries 10000 box -0.02 0.02 -0.02 0.02 0 0.05",
            "ball generate radius 0.003 hexagonal box -0.02 0.02 -0.02 0.02 0 0.05",
        ):
            report = preflight_config(_base_cfg(["model new", cmd]))
            self.assertIn(report["status"], ("PASS", "PASS_WITH_WARNINGS"))

    def test_proximity_in_property_section_fails_preflight(self) -> None:
        with self.assertRaises(HeadlessError) as ctx:
            preflight_config(_base_cfg([
                "model new",
                "contact cmat default type 'ball-facet' model linearcbond "
                "property kn 1e8 ks 5e7 fric 0.0 proximity 0.006",
            ]))
        self.assertIn("CMAT_PROXIMITY_MISPLACED", str(ctx.exception))

    def test_cmat_level_proximity_positions_pass(self) -> None:
        for line in (
            "contact cmat default type 'ball-facet' model linear proximity 0.006 property kn 1e8",
            "contact cmat proximity 0.006",
        ):
            preflight_config(_base_cfg([
                "model new", line,
                "ball generate radius 0.003 number 50 box -0.02 0.02 -0.02 0.02 0 0.05",
            ]))

    def test_cross_gap_bond_before_post_wall_clean_fails(self) -> None:
        bad_setup = [
            "model new",
            "ball generate radius 0.003 number 100 box -0.01 0.01 -0.01 0.01 0 0.02",
            "model clean",
            "wall generate name 'top' plane position (0,0,0.02) dip 0 0",
            "contact method bond gap 0.005 range contact type 'ball-facet'",
        ]
        # Use a simple polygon-less wall command form to keep test focused on lint.
        bad_setup[3] = "wall generate name 'top' polygon (0,0,0.02) (0.01,0,0.02) (0,0.01,0.02) make-planar"
        with self.assertRaises(HeadlessError) as ctx:
            preflight_config(_base_cfg(bad_setup))
        self.assertIn("BOND_WITHOUT_CONTACT_DETECTION", str(ctx.exception))

        good_setup = [
            bad_setup[0], bad_setup[1], bad_setup[3],
            "model clean", bad_setup[4],
        ]
        preflight_config(_base_cfg(good_setup))

    def test_ball_ball_bond_not_falsely_flagged_by_later_walls(self) -> None:
        cfg = _base_cfg([
            "ball generate radius 0.003 cubic box -0.01 0.01 -0.01 0.01 0 0.02",
            "model clean",
            "wall generate name 'top' polygon (0,0,0.02) (0.01,0,0.02) (0,0.01,0.02) make-planar",
            "contact method bond gap 0 range contact type 'ball-ball'",
        ])
        preflight_config(cfg)

    def test_explicit_lazy_bond_escape_hatch_honored(self) -> None:
        cfg = _base_cfg([
            "ball generate radius 0.003 0.004 number 100 box -0.01 0.01 -0.01 0.01 0 0.02",
            "contact method bond gap 0.001 range contact type 'ball-ball'",
        ])
        cfg["allow_lazy_contact_bond"] = True
        preflight_config(cfg)


class CompilerInvariantTests(unittest.TestCase):
    def test_random_packing_requires_number_at_compile_time(self) -> None:
        spec = build_ucs_spec()
        for st in spec["stages"]:
            if st.get("op") == "ball_packing":
                st["mode"] = "random"
                st.pop("number", None)
        with self.assertRaises((ProgramCompileError, ModelBuildError)) as ctx:
            compile_spec(spec)
        self.assertEqual(ctx.exception.code, "SPEC_BALL_NUMBER_REQUIRED")

    def test_cmat_proximity_field_placement_and_property_rejection(self) -> None:
        with self.assertRaises(ProgramCompileError) as ctx:
            compile_program_spec(_cmat_min_spec(properties={"proximity": 0.01}))
        self.assertEqual(ctx.exception.code, "SPEC_CMAT_PROXIMITY_MISPLACED")

        out = compile_program_spec(_cmat_min_spec(proximity=0.005))
        line = [c for c in out["config_patch"]["setup"] if "contact cmat" in c][0]
        self.assertLess(line.index("proximity 0.005"), line.index("property"))

    def test_boundary_bond_auto_enables_boundary_gate_threshold(self) -> None:
        spec = _cmat_min_spec()
        spec["stages"].append({"op": "bond", "range": "contact type 'ball-facet'", "gap_m": 0.001})
        out = compile_spec(spec)
        pg = out["config_patch"].get("physics_gate") or {}
        self.assertEqual(pg.get("min_boundary_bonded_contacts"), 1)

        spec["execution"]["physics_gate"] = {"min_boundary_bonded_contacts": 7}
        out2 = compile_spec(spec)
        self.assertEqual(
            out2["config_patch"]["physics_gate"]["min_boundary_bonded_contacts"], 7,
        )

    def test_legacy_compile_produces_valid_plan_without_recompiling(self) -> None:
        legacy = {
            "spec_version": "1.0.0", "recipe_id": "bonded_specimen", "dimension": 3, "seed": 42,
            "geometry": {"shape": "cylinder", "radius_m": 0.025, "height_m": 0.05},
            "particles": {"radius_m": 0.0025, "density_kg_m3": 2600.0, "damping": 0.7},
            "contact_model": {"type": "linearpbond", "emod_pa": 1e10, "kratio": 2.0, "friction": 0.5,
                              "pb_tensile_pa": 8e6, "pb_cohesion_pa": 1.5e7, "pb_friction_deg": 30.0},
            "loading": {"axis": "z", "target_strain": 0.01, "duration_s": 0.1},
            "solve": {"settle_cycles": 100, "segment_cycles": 5000, "max_segments": 50},
            "sampling": {"interval_cycles": 5000, "capture_contacts": False, "fracture_observer": True},
        }
        compiled = compile_spec(legacy)
        plan = adapter.plan_from_compiled(legacy, compiled)
        self.assertEqual(plan["contract"], PLAN_CONTRACT)
        verified = load_execution_plan(plan)
        self.assertEqual(verified["plan_hash"], plan["plan_hash"])


def _cmat_min_spec(proximity=None, properties=None) -> dict:
    cmat = {"op": "cmat", "model": "linearcbond", "type_filter": "ball-facet",
            "properties": properties or {"kn": 1e8, "ks": 5e7}}
    if proximity is not None:
        cmat["proximity"] = proximity
    return {
        "schema": "pfc.program_spec/1.0", "program_spec_version": "1.0.0",
        "plan_id": "gen_cmat_check", "experiment_type": "arbitrary_boundary_specimen",
        "dimension": 3, "seed": 3, "parameters": {},
        "stages": [
            {"op": "model_init", "domain": [-1, 1, -1, 1, -1, 1]},
            cmat,
            {"op": "pfc_commands", "commands": ["ball generate radius 0.003 number 20 box -0.01 0.01 -0.01 0.01 0 0.02"]},
            {"op": "solve", "time_s": 0.01},
        ],
        "execution": {"fracture_observer": False},
    }


class PhysicsGateBoundaryTests(unittest.TestCase):
    def _run_gate(self, settings, values):
        fish_values = dict(values)
        fake_fish = types.SimpleNamespace(
            set=lambda k, v: fish_values.__setitem__(k, v),
            call_function=lambda name: None,
            get=lambda k: fish_values[k],
            execute=lambda *a, **kw: None,
        )
        fake_itasca = types.SimpleNamespace(dim=lambda: 3, fish=fake_fish)
        module = _load_capture_case_module(fake_itasca)
        module.sample_cross_section = lambda *a, **kw: {"area0": 0.00125, "area_basis": "test"}
        cfg = {
            "setup": ["contact cmat default model linearcbond property kn 1e8"],
            "solve": "model solve time 0.01",
            "physics_gate": settings,
        }
        return module, module.check_physics_gate(cfg, {"top": 2, "bottom": 1, "axis": "z"}, {"walls": []})

    def test_boundary_bond_threshold_blocks_unbonded_platen(self) -> None:
        vals = {
            "_pfc_gate_top_force": 0.0, "_pfc_gate_bottom_force": 0.0,
            "_pfc_gate_bonded": 1776, "_pfc_gate_zero_stiffness": 0,
            "_pfc_gate_max_penetration": 0.0, "_pfc_gate_min_radius": 0.0024,
            "_pfc_gate_ball_facet": 0, "_pfc_gate_boundary_bonded": 0,
        }
        with self.assertRaises(RuntimeError) as ctx:
            self._run_gate({"min_boundary_bonded_contacts": 1}, vals)
        self.assertIn("BOUNDARY_BONDED_CONTACTS_BELOW_MIN", str(ctx.exception))

        vals_ok = dict(vals, _pfc_gate_ball_facet=40, _pfc_gate_boundary_bonded=40)
        _, metrics = self._run_gate({"min_boundary_bonded_contacts": 1}, vals_ok)
        self.assertEqual(metrics["status"], "PASS")
        self.assertEqual(metrics["boundary_bonded_contacts"], 40)
        self.assertEqual(metrics["ball_facet_contacts"], 40)

    def test_default_unconfigured_gate_preserves_previous_behaviour(self) -> None:
        vals = {
            "_pfc_gate_top_force": 10.0, "_pfc_gate_bottom_force": 10.0,
            "_pfc_gate_bonded": 50, "_pfc_gate_zero_stiffness": 0,
            "_pfc_gate_max_penetration": 0.0, "_pfc_gate_min_radius": 0.002,
            "_pfc_gate_ball_facet": 0, "_pfc_gate_boundary_bonded": 0,
        }
        _, metrics = self._run_gate({}, vals)
        self.assertEqual(metrics["status"], "PASS")


class BuildSpecBindingTests(unittest.TestCase):
    def _model_and_alt_specs(self):
        a = build_ucs_spec()
        a["plan_id"] = "model_a"
        b = json.loads(json.dumps(a))
        for st in b["stages"]:
            if st.get("op") == "solve":
                st["time_s"] = 0.999
        b["plan_id"] = "model_b"
        return a, b

    def test_mismatch_rejected_before_execution_dispatch_and_nonce(self) -> None:
        spec_a, spec_b = self._model_and_alt_specs()
        model_a = compile_spec(spec_a)
        with tempfile.TemporaryDirectory() as td:
            project = Path(td)
            p3 = project / "artifacts" / "P3"
            p3.mkdir(parents=True)
            (p3 / "model.json").write_text(json.dumps(model_a), encoding="utf-8")
            args = argparse.Namespace(
                project=str(project), case_id=0, run_id="r-test", instance_id="pfc3d_9001",
                parameters="{}", build_spec=json.dumps(spec_b), build_spec_file=None,
                model_manifest=None, authorization_credential=str(project / "fake_cred.json"),
            )
            with mock.patch.object(adapter, "execution_dispatch") as disp:
                with self.assertRaises(HeadlessError) as ctx:
                    adapter.prepare_run(args)
                self.assertIn("BUILD_SPEC_MODEL_MISMATCH", str(ctx.exception))
                disp.assert_not_called()

    def test_build_spec_file_execution_plan_single_compile_and_dispatch(self) -> None:
        spec_a, _ = self._model_and_alt_specs()
        model_a = compile_spec(spec_a)
        plan = build_execution_plan(spec_a)
        with tempfile.TemporaryDirectory() as td:
            project = Path(td)
            p3 = project / "artifacts" / "P3"
            p3.mkdir(parents=True)
            (p3 / "model.json").write_text(json.dumps(model_a), encoding="utf-8")
            plan_file = p3 / "plan_large.json"
            plan_file.write_text(json.dumps(plan), encoding="utf-8")
            args = argparse.Namespace(
                project=str(project), case_id=0, run_id="r-test", instance_id="pfc3d_9001",
                parameters="{}", build_spec=None, build_spec_file=str(plan_file),
                model_manifest=None, authorization_credential=str(project / "fake_cred.json"),
            )
            captured = {}

            def fake_dispatch(d_args, execute_fn):
                return execute_fn()

            def fake_prepare(project_obj, **kwargs):
                captured.update(kwargs)
                return {"status": "PREPARED"}

            with mock.patch.object(adapter, "execution_dispatch", side_effect=fake_dispatch), \
                 mock.patch.object(adapter, "prepare_project_case", side_effect=fake_prepare), \
                 mock.patch.object(adapter.Project, "open", return_value=types.SimpleNamespace()), \
                 mock.patch.object(adapter, "compile_spec", wraps=compile_spec) as compile_spy:
                res = adapter.prepare_run(args)
            self.assertEqual(res["status"], "PREPARED")
            self.assertEqual(compile_spy.call_count, 0)
            self.assertEqual(captured["build_spec"]["contract"], PLAN_CONTRACT)


class SideEffectsProtocolTests(unittest.TestCase):
    def test_runner_honors_side_effects_none_and_closes_failed_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "fail_local.py"
            script.write_text(
                "import json,sys\nprint(json.dumps({'status':'FAIL','error':'LOCAL_PRECONDITION',"
                "'error_type':'RuntimeError','side_effects':'NONE'}))\nsys.exit(1)\n",
                encoding="utf-8",
            )
            out = process_runner.run_script(script, [], timeout=20)
            self.assertEqual(out["status"], "FAIL")
            self.assertFalse(out.get("outcome_unknown", False))

            class FakeStore:
                def __init__(self):
                    self.kwargs = None

                def finish(self, receipt_id, **kwargs):
                    self.kwargs = kwargs
                    return {"receipt_id": receipt_id, **kwargs}

            store = FakeStore()
            final = complete_operation(store, "op-test", lambda: out, {"PASS"}, None)
            self.assertEqual(store.kwargs["status"], "FAIL")
            self.assertEqual(store.kwargs["verification_status"], "FAILED")
            self.assertNotIn("next_tool_calls", final)

    def test_unstructured_crash_remains_unknown_for_safety(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "crash.py"
            script.write_text("raise RuntimeError('boom no json')\n", encoding="utf-8")
            out = process_runner.run_script(script, [], timeout=20)
            self.assertTrue(out.get("outcome_unknown"))

    def test_real_re_register_script_emits_clean_json_on_local_failure(self) -> None:
        script = SCRIPTS / "re_register.py"
        missing = r"C:\nonexistent_pfc_re_delivery_xyz"
        res = subprocess.run(
            [sys.executable, str(script),
             "--delivery", missing, "--analysis", missing, "--cv-result", missing + ".json",
             "--task-id", "t-nonexistent", "--ledger", missing + "_ledger.json",
             "--summary", missing + "_summary.json"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(res.returncode, 1)
        data = json.loads(res.stdout)
        self.assertEqual(data["status"], "FAIL")
        self.assertEqual(data["side_effects"], "NONE")
        self.assertFalse(data["outcome_unknown"])
        self.assertFalse(Path(missing + "_ledger.json").exists())


class PrepareBuildSpecTransportTests(unittest.TestCase):
    BASE_ARGS = {
        "task_id": "t-transport",
        "state_dir": "state",
        "project_id": "p1",
        "project": "proj",
        "case_id": 0,
        "run_id": "r1",
        "instance_id": "pfc3d_9001",
        "authorization_credential": "cred.json",
    }

    def test_schema_declares_build_spec_file_and_keeps_inline_object(self) -> None:
        from pfc_plugin.tool_registry import TOOLS, validate_tool_arguments

        tool = next(item for item in TOOLS if item["name"] == "hl_prepare_run")
        properties = tool["inputSchema"]["properties"]
        self.assertEqual(properties["build_spec"], {"type": "object"})
        self.assertEqual(properties["build_spec_file"], {"type": "string"})

        args = {**self.BASE_ARGS, "build_spec_file": "plan.json"}
        self.assertIsNone(validate_tool_arguments("hl_prepare_run", args))
        self.assertEqual(
            validate_tool_arguments(
                "hl_prepare_run", {**args, "build_spec": {"plan_id": "x"}}
            ),
            "MUTUALLY_EXCLUSIVE_ARGUMENTS:build_spec,build_spec_file",
        )
        self.assertEqual(
            validate_tool_arguments(
                "hl_prepare_run", {**self.BASE_ARGS, "build_spec": "plan.json"}
            ),
            "INVALID_ARGUMENT_TYPE:build_spec",
        )

    def test_gateway_rejects_oversize_inline_build_spec_before_action(self) -> None:
        import pfc_gateway

        gateway = pfc_gateway.Gateway()
        oversized = {"payload": "x" * pfc_gateway.MAX_INLINE_BUILD_SPEC_CHARS}
        with mock.patch.object(gateway, "_hl") as action:
            result = gateway.hl_prepare_run({**self.BASE_ARGS, "build_spec": oversized})
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("BUILD_SPEC_INLINE_TOO_LARGE", result["error"])
        self.assertIn("build_spec_file", result["error"])
        action.assert_not_called()

    def test_gateway_rejects_build_spec_file_outside_project_before_action(self) -> None:
        import pfc_gateway

        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "project"
            project.mkdir()
            outside = Path(td) / "outside.json"
            outside.write_text("{}", encoding="utf-8")
            gateway = pfc_gateway.Gateway()
            for candidate in (str(outside), "../outside.json"):
                with mock.patch.object(gateway, "_hl") as action:
                    result = gateway.hl_prepare_run({
                        **self.BASE_ARGS,
                        "project": str(project),
                        "build_spec_file": candidate,
                    })
                self.assertEqual(result["status"], "FAIL")
                self.assertIn("BUILD_SPEC_FILE_OUTSIDE_PROJECT", result["error"])
                action.assert_not_called()

    def test_adapter_prepare_file_input_rejections_happen_before_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "project"
            project.mkdir()
            outside = Path(td) / "outside.json"
            outside.write_text(json.dumps(build_ucs_spec()), encoding="utf-8")
            good = project / "plan.json"
            good.write_text(json.dumps(build_execution_plan(build_ucs_spec())), encoding="utf-8")
            bad = project / "bad.json"
            bad.write_text("{not json", encoding="utf-8")

            cases = [
                (
                    {"build_spec": json.dumps(build_ucs_spec()),
                     "build_spec_file": str(good)},
                    "MUTUALLY_EXCLUSIVE_ARGUMENTS",
                ),
                ({"build_spec": None, "build_spec_file": str(outside)},
                 "BUILD_SPEC_FILE_OUTSIDE_PROJECT"),
                ({"build_spec": None, "build_spec_file": str(bad)},
                 "BUILD_SPEC_FILE_INVALID"),
            ]
            for overrides, expected in cases:
                namespace = {
                    "project": str(project), "case_id": 0, "run_id": "r-test",
                    "instance_id": "pfc3d_9001", "parameters": "{}",
                    "build_spec": None, "build_spec_file": None,
                    "model_manifest": None,
                    "authorization_credential": str(project / "fake_cred.json"),
                }
                namespace.update(overrides)
                args = argparse.Namespace(**namespace)
                with mock.patch.object(adapter, "execution_dispatch") as dispatch:
                    with self.assertRaises(HeadlessError) as ctx:
                        adapter.prepare_run(args)
                    self.assertIn(expected, str(ctx.exception))
                    dispatch.assert_not_called()

    def test_gateway_four_presets_file_transport_within_command_budget(self) -> None:
        import pfc_gateway
        from pfc_headless.script_compiler import build_preset
        from pfc_headless.script_compiler.planner import write_execution_plan
        from pfc_plugin.tool_registry import validate_tool_arguments

        preset_names = (
            "uniaxial_compression",
            "brazilian_tensile_splitting",
            "triaxial_compression",
            "direct_shear",
        )
        for name in preset_names:
            with self.subTest(preset=name), tempfile.TemporaryDirectory() as td:
                project = Path(td) / "project"
                project.mkdir()
                plan = build_execution_plan(build_preset(name))
                paths = write_execution_plan(plan, project / "plans" / name)
                plan_path = paths["plan_json"]
                self.assertGreater(Path(plan_path).stat().st_size, 20000)

                args = {
                    **self.BASE_ARGS,
                    "state_dir": td,
                    "project": str(project),
                    "parameters": {},
                    "build_spec_file": plan_path,
                    "authorization_credential": str(project / "cred.json"),
                }
                self.assertIsNone(validate_tool_arguments("hl_prepare_run", args))

                captured: dict[str, object] = {}

                def fake_run_script(script, cli, **kwargs):
                    captured["script"] = script
                    captured["cli"] = cli
                    return {"status": "AGENT_ACTION_REQUIRED"}

                gateway = pfc_gateway.Gateway()
                with mock.patch.object(
                    gateway,
                    "_guarded_formal_operation",
                    return_value={
                        "status": "PASS",
                        "operation_receipt": {"receipt_id": "op-test"},
                    },
                ), mock.patch(
                    "pfc_gateway.complete_operation",
                    side_effect=lambda store, rid, action, statuses, verifier=None: action(),
                ), mock.patch(
                    "pfc_gateway.OperationReceiptStore"
                ), mock.patch(
                    "pfc_gateway._run_script", side_effect=fake_run_script
                ), mock.patch.object(
                    gateway, "_stage_handoff", return_value=None
                ):
                    result = gateway.hl_prepare_run(args)

                self.assertEqual(result["status"], "AGENT_ACTION_REQUIRED")
                cli = captured["cli"]
                self.assertIn("--build-spec-file", cli)
                self.assertNotIn("--build-spec", cli)
                index = cli.index("--build-spec-file")
                self.assertEqual(cli[index + 1], plan_path)
                # The CLI list plus interpreter/script prefix must fit Windows' ~32k limit.
                command_chars = sum(len(part) + 1 for part in cli) + 400
                self.assertLess(command_chars, 32767)


if __name__ == "__main__":
    unittest.main()
