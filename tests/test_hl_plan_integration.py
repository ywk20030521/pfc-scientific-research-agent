"""Integration tests for HL-embedded script_bundle package and single-compile ExecutionPlan.

All tests run offline without starting PFC: real Project/Run snapshots are written
to temporary directories, while instance lookup and the MCP submission step in
prepare_project_case are mocked out.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HEADLESS_SCRIPTS = ROOT / "skills" / "pfc-headless" / "scripts"
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(HEADLESS_SCRIPTS))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from pfc_headless.common import HeadlessError  # noqa: E402
from pfc_headless.contracts import make_case, make_project  # noqa: E402
from pfc_headless.project import Project  # noqa: E402
from pfc_headless.simulation import compile_spec, prepare_project_case  # noqa: E402
from pfc_headless import script_compiler as hl_compiler  # noqa: E402
from pfc_headless.script_compiler.planner import (  # noqa: E402
    PLAN_CONTRACT,
    build_execution_plan,
    load_execution_plan,
    verify_execution_plan,
    write_execution_plan,
)
import hl_gateway_adapter as adapter  # noqa: E402


def _make_temp_project(tmp: str) -> tuple[Project, Path]:
    root = Path(tmp) / "project"
    case_dir = root / "cases" / "case_0"
    case_dir.mkdir(parents=True)
    config = {
        "run_id": "placeholder", "case_id": 0, "setup": [], "solve": "",
        "sample_mode": "cycle", "sample_stride_cycles": 5000,
    }
    (case_dir / "case_config.json").write_text(json.dumps(config), encoding="utf-8")
    case = make_case(
        case_id=0, case_name="case0", engine_dimension=3,
        config_path="cases/case_0/case_config.json",
    )
    (case_dir / "case.json").write_text(json.dumps(case), encoding="utf-8")
    doc = make_project(project_id="p_hl_plan", project_name="hl_plan_proj", project_root=str(root))
    doc["cases"] = [{"case_id": 0, "path": "cases/case_0/case.json"}]
    (root / "project.json").write_text(json.dumps(doc), encoding="utf-8")
    return Project.open(root), root


def _prepared_runs(project: Project) -> int:
    runs_root = project.root / "runs"
    return len(list(runs_root.glob("run-*"))) if runs_root.is_dir() else 0


class PackageConsolidationTests(unittest.TestCase):
    def test_compiler_package_lives_under_pfc_headless(self) -> None:
        self.assertIn("pfc_headless", hl_compiler.__file__)
        self.assertTrue(Path(hl_compiler.__file__).parent.name == "script_compiler")


class SingleCompilationTests(unittest.TestCase):
    def test_prepare_with_execution_plan_never_recompiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project, _ = _make_temp_project(tmp)
            plan = build_execution_plan(sample_program_spec())

            fake_instance = {
                "instance_id": "pfc3d_9001", "state": "READY",
                "engine_type": "PFC3D_CONSOLE",
            }
            with mock.patch("pfc_headless.simulation.load_instance", return_value=fake_instance), \
                 mock.patch("pfc_headless.simulation.prepare_planned_run",
                            side_effect=lambda proj, rid: {"status": "PASS", "run": proj.get_run(rid)}), \
                 mock.patch("pfc_headless.simulation.compile_spec",
                            side_effect=AssertionError("compile_spec must not run for ExecutionPlan")) as spy:
                out = prepare_project_case(
                    project, case_id=0, run_id="tri_plan_run_1",
                    instance_id="pfc3d_9001", build_spec=plan,
                )
                self.assertEqual(spy.call_count, 0)

            self.assertEqual(out["status"], "PASS")
            cfg_path = project.run_root("tri_plan_run_1") / "input" / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg["setup"], plan["compiled"]["config_patch"]["setup"])
            self.assertEqual(cfg["solve"], plan["compiled"]["config_patch"]["solve"])
            prov = cfg["build_provenance"]
            self.assertEqual(prov["plan_hash"], plan["plan_hash"])
            self.assertEqual(prov["compiler_role"], "HL_SCRIPT_COMPILER")
            self.assertEqual(plan["compiler_role"], "HL_SCRIPT_COMPILER")
            self.assertEqual(prov["measurement_contract"]["mode"], "triaxial_compression")
            self.assertIn("loading_control", prov)

            manifest_on_disk = json.loads(
                (project.run_root("tri_plan_run_1") / "input" / "build_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest_on_disk["plan_hash"], plan["plan_hash"])

    def test_prepare_with_raw_spec_compiles_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project, _ = _make_temp_project(tmp)
            fake_instance = {"instance_id": "pfc3d_9001", "state": "READY", "engine_type": "PFC3D_CONSOLE"}
            with mock.patch("pfc_headless.simulation.load_instance", return_value=fake_instance), \
                 mock.patch("pfc_headless.simulation.prepare_planned_run",
                            side_effect=lambda proj, rid: {"status": "PASS", "run": proj.get_run(rid)}), \
                 mock.patch("pfc_headless.simulation.compile_spec", wraps=compile_spec) as spy:
                prepare_project_case(
                    project, case_id=0, run_id="spec_direct_run",
                    instance_id="pfc3d_9001", build_spec=sample_program_spec(),
                )
                self.assertEqual(spy.call_count, 1)

    def test_tampered_plan_rejected_before_creating_run_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project, _ = _make_temp_project(tmp)
            plan = build_execution_plan(sample_program_spec())
            tampered = copy.deepcopy(plan)
            tampered["compiled"]["config_patch"]["solve"] = "model solve time 999"
            before = _prepared_runs(project)

            fake_instance = {"instance_id": "pfc3d_9001", "state": "READY", "engine_type": "PFC3D_CONSOLE"}
            with mock.patch("pfc_headless.simulation.load_instance", return_value=fake_instance):
                with self.assertRaises(HeadlessError) as ctx:
                    prepare_project_case(
                        project, case_id=0, run_id="tampered_run",
                        instance_id="pfc3d_9001", build_spec=tampered,
                    )
            self.assertIn("HL_PLAN_INTEGRITY_MISMATCH", str(ctx.exception))
            self.assertEqual(_prepared_runs(project), before)


def sample_program_spec():
    program_spec = hl_compiler.build_triaxial_spec()
    return program_spec


class PlanIntegrityAndCliTests(unittest.TestCase):
    def test_write_and_reload_plan_and_script_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plan = build_execution_plan(hl_compiler.build_ucs_spec())
            self.assertEqual(plan["contract"], PLAN_CONTRACT)
            paths = write_execution_plan(plan, tmp)
            self.assertTrue(Path(paths["plan_json"]).is_file())
            loaded = load_execution_plan(paths["plan_json"])
            self.assertEqual(loaded["plan_hash"], plan["plan_hash"])
            verify_execution_plan(loaded)

            # Tamper an embedded script text -> integrity mismatch.
            bad = copy.deepcopy(loaded)
            bad["compiled"]["bundle"]["scripts"]["experiment.dat"]["content"] += "\n; injected\n"
            with self.assertRaises(hl_compiler.ProgramCompileError):
                load_execution_plan(bad)

    def test_loading_control_owner_is_explicit(self) -> None:
        seated = build_execution_plan(hl_compiler.build_ucs_spec(build_adjust_walls=True))
        lc1 = seated["compiled"]["manifest"]["loading_control"]
        self.assertEqual(lc1["control_owner"], "HL_PLATEN_SEATING")
        self.assertTrue(lc1["runner_reapplies_velocity"])

        explicit = build_execution_plan(hl_compiler.build_ucs_spec(build_adjust_walls=False))
        lc2 = explicit["compiled"]["manifest"]["loading_control"]
        self.assertEqual(lc2["control_owner"], "EXPLICIT_SPEC_COMMANDS")
        self.assertFalse(lc2["runner_reapplies_velocity"])

    def test_module_cli_preset_and_verify_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["PYTHONPATH"] = str(HEADLESS_SCRIPTS) + os.pathsep + env.get("PYTHONPATH", "")
            p1 = subprocess.run(
                [sys.executable, "-m", "pfc_headless.script_compiler", "preset",
                 "--name", "triaxial_compression", "--out-dir", tmp],
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=60,
            )
            self.assertEqual(p1.returncode, 0, p1.stderr[-600:])
            info = json.loads(p1.stdout)
            self.assertEqual(info["status"], "PASS")
            self.assertTrue(Path(info["files"]["plan_json"]).is_file())

            p2 = subprocess.run(
                [sys.executable, "-m", "pfc_headless.script_compiler", "verify-plan",
                 "--plan", str(Path(tmp) / "plan.json")],
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=60,
            )
            self.assertEqual(p2.returncode, 0, p2.stderr[-600:])
            vinfo = json.loads(p2.stdout)
            self.assertEqual(vinfo["recompiled"], False)
            self.assertEqual(vinfo["plan_hash"], info["plan_hash"])


class PlanCliInputTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = dict(os.environ)
        self.env["PYTHONPATH"] = str(HEADLESS_SCRIPTS) + os.pathsep + self.env.get("PYTHONPATH", "")

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "pfc_headless.script_compiler", *args],
            capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=60,
        )

    def _write_spec(self, path: Path, spec: dict) -> Path:
        path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return path

    def test_plan_cli_spec_file_and_alias_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = self._write_spec(Path(tmp) / "spec.json", hl_compiler.build_ucs_spec())
            out_a = Path(tmp) / "out_spec_file"
            p1 = self._run("plan", "--spec-file", str(spec_path), "--out-dir", str(out_a))
            self.assertEqual(p1.returncode, 0, p1.stderr[-600:])
            info = json.loads(p1.stdout)
            self.assertEqual(info["status"], "PASS")
            self.assertTrue(Path(info["files"]["plan_json"]).is_file())

            verify = self._run("verify-plan", "--plan", info["files"]["plan_json"])
            self.assertEqual(verify.returncode, 0, verify.stderr[-600:])
            vinfo = json.loads(verify.stdout)
            self.assertEqual(vinfo["recompiled"], False)
            self.assertEqual(vinfo["plan_hash"], info["plan_hash"])

            out_b = Path(tmp) / "out_alias"
            p2 = self._run(
                "plan", "--program_spec-file", str(spec_path), "--out-dir", str(out_b)
            )
            self.assertEqual(p2.returncode, 0, p2.stderr[-600:])
            self.assertEqual(json.loads(p2.stdout)["plan_hash"], info["plan_hash"])

    def test_plan_cli_missing_and_conflicting_spec_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out_none"
            p_missing = self._run("plan", "--out-dir", str(out))
            self.assertNotEqual(p_missing.returncode, 0)
            self.assertFalse(out.exists())

            spec_a = self._write_spec(
                Path(tmp) / "a.json", hl_compiler.build_ucs_spec(plan_id="cli_a")
            )
            spec_b = self._write_spec(
                Path(tmp) / "b.json", hl_compiler.build_ucs_spec(plan_id="cli_b")
            )
            out_conflict = Path(tmp) / "out_conflict"
            p_conflict = self._run(
                "plan", "--spec-file", str(spec_a), "--program_spec-file", str(spec_b),
                "--out-dir", str(out_conflict),
            )
            self.assertNotEqual(p_conflict.returncode, 0)
            self.assertFalse(out_conflict.exists())

            out_same = Path(tmp) / "out_same"
            p_same = self._run(
                "plan", "--spec-file", str(spec_a), "--program_spec-file", str(spec_a),
                "--out-dir", str(out_same),
            )
            self.assertEqual(p_same.returncode, 0, p_same.stderr[-600:])
            self.assertTrue(out_same.exists())

    def test_plan_cli_invalid_inputs_leave_no_residue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not json", encoding="utf-8")
            non_object = Path(tmp) / "list.json"
            non_object.write_text("[1, 2, 3]", encoding="utf-8")
            for idx, spec_path in enumerate(
                [bad_json, non_object, Path(tmp) / "missing.json"]
            ):
                out = Path(tmp) / f"out_{idx}"
                proc = self._run(
                    "plan", "--spec-file", str(spec_path), "--out-dir", str(out)
                )
                self.assertNotEqual(proc.returncode, 0, spec_path)
                self.assertNotIn("PASS", proc.stdout)
                self.assertFalse(out.exists(), spec_path)

    def test_plan_cli_verify_tampered_plan_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = self._write_spec(Path(tmp) / "spec.json", hl_compiler.build_ucs_spec())
            out = Path(tmp) / "out"
            proc = self._run("plan", "--spec-file", str(spec_path), "--out-dir", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr[-600:])
            plan_path = Path(json.loads(proc.stdout)["files"]["plan_json"])
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["compiled"]["bundle"]["scripts"]["experiment.dat"]["content"] += "\n; injected\n"
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            verify = self._run("verify-plan", "--plan", str(plan_path))
            self.assertNotEqual(verify.returncode, 0)
            self.assertNotIn('"status": "PASS"', verify.stdout)


class PrepareCompileAndRejectionMatrixTests(unittest.TestCase):
    def _project_dir(self, td: str) -> Path:
        project = Path(td) / "project"
        (project / "cases" / "case_0").mkdir(parents=True, exist_ok=True)
        (project / "cases" / "case_0" / "case_config.json").write_text(
            json.dumps({
                "run_id": "placeholder", "case_id": 0, "setup": [], "solve": "",
                "sample_mode": "cycle", "sample_stride_cycles": 5000,
            }),
            encoding="utf-8",
        )
        return project

    def _args(self, project: Path, **overrides):
        base = {
            "project": str(project), "case_id": 0, "run_id": "r-test",
            "instance_id": "pfc3d_9001", "parameters": "{}",
            "build_spec": None, "build_spec_file": None, "model_manifest": None,
            "require_plan": False,
            "authorization_credential": str(project / "cred.json"),
        }
        base.update(overrides)
        return argparse.Namespace(**base)

    def test_raw_program_spec_file_compiles_once_and_dispatches_plan(self) -> None:
        spec = hl_compiler.build_ucs_spec()
        with tempfile.TemporaryDirectory() as td:
            project = self._project_dir(td)
            spec_file = project / "spec.json"
            spec_file.write_text(json.dumps(spec), encoding="utf-8")
            captured: dict = {}
            with mock.patch.object(
                adapter, "execution_dispatch", side_effect=lambda a, fn: fn()
            ), mock.patch.object(
                adapter, "prepare_project_case",
                side_effect=lambda p, **kw: captured.update(kw) or {"status": "PREPARED"},
            ), mock.patch.object(
                adapter.Project, "open", return_value=types.SimpleNamespace()
            ), mock.patch(
                "pfc_headless.script_compiler.planner.compile_program_spec",
                wraps=hl_compiler.compile_program_spec,
            ) as compile_spy:
                res = adapter.prepare_run(
                    self._args(project, build_spec_file=str(spec_file))
                )
            self.assertEqual(res["status"], "PREPARED")
            self.assertEqual(compile_spy.call_count, 1)
            self.assertEqual(captured["build_spec"]["contract"], PLAN_CONTRACT)

    def test_tampered_plan_file_rejected_before_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project = self._project_dir(td)
            plan = build_execution_plan(hl_compiler.build_ucs_spec())
            plan["compiled"]["config_patch"]["solve"] = "model solve time 999"
            plan_file = project / "tampered.json"
            plan_file.write_text(json.dumps(plan), encoding="utf-8")
            with mock.patch.object(adapter, "execution_dispatch") as dispatch:
                with self.assertRaises(Exception) as ctx:
                    adapter.prepare_run(
                        self._args(project, build_spec_file=str(plan_file))
                    )
            self.assertIn("HL_PLAN_INTEGRITY_MISMATCH", str(ctx.exception))
            dispatch.assert_not_called()

    def test_missing_parameter_reference_rejected_before_dispatch(self) -> None:
        spec = hl_compiler.build_ucs_spec()
        spec["parameters"].pop("emod_pa")
        with tempfile.TemporaryDirectory() as td:
            project = self._project_dir(td)
            spec_file = project / "missing_param.json"
            spec_file.write_text(json.dumps(spec), encoding="utf-8")
            with mock.patch.object(adapter, "execution_dispatch") as dispatch:
                with self.assertRaises(Exception) as ctx:
                    adapter.prepare_run(
                        self._args(project, build_spec_file=str(spec_file))
                    )
            self.assertIn("SPEC_PARAMETER_REFERENCE_MISSING", str(ctx.exception))
            dispatch.assert_not_called()

    def test_require_plan_rejects_raw_spec_before_dispatch(self) -> None:
        spec = hl_compiler.build_ucs_spec()
        with tempfile.TemporaryDirectory() as td:
            project = self._project_dir(td)
            spec_file = project / "spec.json"
            spec_file.write_text(json.dumps(spec), encoding="utf-8")
            with mock.patch.object(adapter, "execution_dispatch") as dispatch:
                with self.assertRaises(HeadlessError) as ctx:
                    adapter.prepare_run(
                        self._args(
                            project, build_spec_file=str(spec_file), require_plan=True
                        )
                    )
            self.assertIn("HL_EXECUTION_PLAN_REQUIRED", str(ctx.exception))
            dispatch.assert_not_called()

    def test_invalid_credential_rejected_before_run_directory_and_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            project = self._project_dir(td)
            plan = build_execution_plan(hl_compiler.build_ucs_spec())
            plan_file = project / "plan.json"
            plan_file.write_text(json.dumps(plan), encoding="utf-8")
            previous = os.environ.get("PFC_PROJECT_ROOTS")
            os.environ["PFC_PROJECT_ROOTS"] = str(project.parent)
            try:
                with mock.patch.object(adapter, "prepare_project_case") as prepare:
                    with self.assertRaises(Exception):
                        adapter.prepare_run(
                            self._args(project, build_spec_file=str(plan_file))
                        )
                prepare.assert_not_called()
            finally:
                if previous is None:
                    os.environ.pop("PFC_PROJECT_ROOTS", None)
                else:
                    os.environ["PFC_PROJECT_ROOTS"] = previous
            self.assertFalse((project / "runs").exists())


if __name__ == "__main__":
    unittest.main()
