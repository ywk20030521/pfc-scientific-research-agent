from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADLESS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS))

from pfc_headless.contracts import make_instance  # noqa: E402
from pfc_headless.feedback import _feedback_path  # noqa: E402
from pfc_headless.instance import instance_dir, list_instances  # noqa: E402
from pfc_headless.layout_migration import plan_layout_migration  # noqa: E402
from pfc_headless.project import (  # noqa: E402
    INSTANCES_DIR,
    LEGACY_FEEDBACK_DIR,
    LEGACY_INSTANCES_DIR,
    Project,
    init_project,
)
from pfc_headless.retention import plan_experiment_cleanup  # noqa: E402


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class LayoutTests(unittest.TestCase):
    def test_init_creates_compact_layout_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            project = init_project(root, name="compact")
            for name in (
                "cases",
                "runs",
                "deliveries",
                "results",
                "audit",
                "audit/feedback",
                ".runtime/instances",
            ):
                self.assertTrue((root / name).is_dir(), name)
            for name in ("data", "analysis", "instances", "logs", "results/analysis"):
                self.assertFalse((root / name).exists(), name)
            self.assertEqual(project.document.get("layout_version"), "2")

    def test_legacy_instance_directory_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            project = init_project(root, name="legacy")
            legacy = root / LEGACY_INSTANCES_DIR / "pfc3d_9001"
            legacy.mkdir(parents=True)
            record = make_instance(
                instance_id="pfc3d_9001",
                engine_type="PFC3D_CONSOLE",
                executable_path="pfc3d-console",
                pid=None,
                bridge_port=9001,
                bootstrap_path="bootstrap.py",
                state="STOPPED",
            )
            (legacy / "instance.json").write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(instance_dir(project, "pfc3d_9001").resolve(), legacy.resolve())
            self.assertEqual([item["instance_id"] for item in list_instances(project)], ["pfc3d_9001"])

    def test_legacy_feedback_path_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            project = init_project(root, name="legacy")
            legacy = root / LEGACY_FEEDBACK_DIR / "feedback1.json"
            _write(legacy, "{}")
            self.assertEqual(_feedback_path(project, "feedback1").resolve(), legacy.resolve())
            self.assertEqual(
                _feedback_path(project, "feedback2").resolve(),
                (root / "audit" / "feedback" / "feedback2.json").resolve(),
            )


class LayoutMigrationTests(unittest.TestCase):
    def _legacy_project(self, temp: str) -> Path:
        root = Path(temp) / "project"
        init_project(root, name="legacy")
        _write(root / LEGACY_INSTANCES_DIR / "i1" / "instance.json", "{}")
        _write(root / LEGACY_FEEDBACK_DIR / "f1.json", "{}")
        _write(root / "analysis" / "run1" / "report.md", "report")
        _write(root / "logs" / "console.log", "log")
        _write(root / "data" / "raw" / "frames.csv", "raw")
        return root

    def test_dry_run_does_not_move(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = self._legacy_project(temp)
            plan = plan_layout_migration(root, apply=False)
            self.assertEqual(plan["status"], "PLANNED")
            self.assertTrue((root / LEGACY_INSTANCES_DIR / "i1").is_dir())
            self.assertIn("data/raw", plan["legacy_kept"])
            targets = {item["target"] for item in plan["moves"]}
            self.assertIn(".runtime/instances/i1", targets)
            self.assertIn("audit/feedback/f1.json", targets)
            self.assertIn("results/run1", targets)
            self.assertIn(".runtime/logs/console.log", targets)

    def test_apply_moves_and_updates_layout_version(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = self._legacy_project(temp)
            plan = plan_layout_migration(root, apply=True)
            self.assertEqual(plan["status"], "APPLIED")
            self.assertTrue((root / INSTANCES_DIR / "i1" / "instance.json").is_file())
            self.assertTrue((root / "audit" / "feedback" / "f1.json").is_file())
            self.assertTrue((root / "results" / "run1" / "report.md").is_file())
            self.assertTrue((root / ".runtime" / "logs" / "console.log").is_file())
            self.assertFalse((root / LEGACY_INSTANCES_DIR).exists())
            self.assertFalse((root / "analysis").exists())
            self.assertTrue((root / "data" / "raw" / "frames.csv").is_file())
            self.assertTrue(list((root / "audit").glob("layout_migration_*.json")))
            document = json.loads((root / "project.json").read_text(encoding="utf-8"))
            self.assertEqual(document["layout_version"], "2")

    def test_existing_target_is_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = self._legacy_project(temp)
            _write(root / INSTANCES_DIR / "i1" / "instance.json", "new")
            plan = plan_layout_migration(root, apply=True)
            self.assertTrue(
                any(item["reason"] == "TARGET_EXISTS" for item in plan["conflicts"])
            )
            self.assertTrue((root / LEGACY_INSTANCES_DIR / "i1" / "instance.json").is_file())
            self.assertEqual(
                (root / INSTANCES_DIR / "i1" / "instance.json").read_text(encoding="utf-8"),
                "new",
            )


class RetentionTests(unittest.TestCase):
    def _project(self, temp: str) -> Project:
        root = Path(temp) / "project"
        project = init_project(root, name="retention")
        valid = root / "runs" / "run-valid"
        _write(valid / "metadata" / "run.json", json.dumps({
            "run_id": "run-valid",
            "finalization": {"status": "VALIDATED"},
            "output_path": "deliveries/run-valid",
        }))
        _write(valid / "input" / "config.json", "{}")
        _write(valid / "data" / "raw" / "ball_frames.csv", "raw")
        _write(root / "deliveries" / "run-valid" / "delivery_manifest.json", "{}")
        _write(root / "results" / "run-valid" / "03_analysis" / "case_0" / "analysis_arrays.npz", "npz")
        _write(root / "results" / "run-valid" / "04_viewer" / "data" / "chunk.bin", "viewer")
        _write(root / "results" / "run-valid" / "report" / "experiment_report.md", "report")
        open_run = root / "runs" / "run-open"
        _write(open_run / "metadata" / "run.json", json.dumps({
            "run_id": "run-open",
            "finalization": None,
            "output_path": "deliveries/run-open",
        }))
        _write(open_run / "data" / "raw" / "ball_frames.csv", "raw")
        return project

    def test_plan_removes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = self._project(temp)
            plan = plan_experiment_cleanup(project, apply=False)
            self.assertEqual(plan["status"], "PLANNED")
            self.assertTrue(
                any(item["kind"] == "run_raw" for item in plan["removals"])
            )
            self.assertTrue((project.root / "runs" / "run-valid" / "data" / "raw").is_dir())
            self.assertIsNone(plan["instances"])

    def test_apply_keeps_delivery_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = self._project(temp)
            plan = plan_experiment_cleanup(
                project,
                apply=True,
                retire_unfinalized=True,
                drop_analysis_intermediates=True,
            )
            self.assertEqual(plan["status"], "APPLIED")
            self.assertFalse((project.root / "runs" / "run-valid" / "data" / "raw").exists())
            self.assertTrue((project.root / "runs" / "run-valid" / "input" / "config.json").is_file())
            self.assertTrue((project.root / "runs" / "run-valid" / "metadata" / "run.json").is_file())
            self.assertTrue((project.root / "deliveries" / "run-valid" / "delivery_manifest.json").is_file())
            self.assertTrue(
                (project.root / "results" / "run-valid" / "report" / "experiment_report.md").is_file()
            )
            self.assertFalse(
                (project.root / "results" / "run-valid" / "03_analysis" / "case_0" / "analysis_arrays.npz").exists()
            )
            self.assertFalse(
                (project.root / "results" / "run-valid" / "04_viewer" / "data").exists()
            )
            self.assertFalse((project.root / "runs" / "run-open").exists())
            self.assertTrue(list((project.root / "audit").glob("retention_*.json")))

    def test_unfinalized_run_kept_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = self._project(temp)
            plan_experiment_cleanup(project, apply=True)
            self.assertTrue((project.root / "runs" / "run-open").is_dir())

    def test_model_save_of_stopped_instance_is_removed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = self._project(temp)
            instance = project.root / INSTANCES_DIR / "i1"
            record = make_instance(
                instance_id="i1",
                engine_type="PFC3D_CONSOLE",
                executable_path="pfc3d-console",
                pid=None,
                bridge_port=9001,
                bootstrap_path="bootstrap.py",
                state="STOPPED",
            )
            _write(instance / "instance.json", json.dumps(record))
            _write(instance / ".pfc-console" / "final.sav", "model")
            plan_experiment_cleanup(project, apply=True, drop_model_save=True)
            self.assertFalse((instance / ".pfc-console" / "final.sav").exists())


if __name__ == "__main__":
    unittest.main()
