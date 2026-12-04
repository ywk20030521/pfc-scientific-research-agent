from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (
    ROOT
    / "skills"
    / "pfc-scientific-visualization"
    / "scripts"
    / "emit_findings.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("emit_findings_contract", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FindingsContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / "project"
        self.run_id = "run1"
        self.delivery = self.project / "deliveries" / self.run_id
        self.delivery.mkdir(parents=True)
        (self.delivery / "experiment.json").write_text(
            json.dumps({
                "experiment_id": "exp1",
                "cases": [{"channels": []}],
            }),
            encoding="utf-8",
        )
        metadata = self.project / "runs" / self.run_id / "metadata"
        metadata.mkdir(parents=True)
        (metadata / "run.json").write_text(
            json.dumps({
                "run_id": self.run_id,
                "output_path": "deliveries/run1",
            }),
            encoding="utf-8",
        )
        self.analysis = self.project / "analysis_sv" / self.run_id
        (self.analysis / "03_analysis").mkdir(parents=True)
        (self.analysis / "07_metadata").mkdir(parents=True)
        (self.analysis / "03_analysis" / "analysis.json").write_text(
            json.dumps({
                "status": "GENERATED",
                "data_boundary": "REAL_PFC",
                "cases": [{
                    "case_id": 0,
                    "channels": [{"id": "ball.position", "status": "GENERATED"}],
                }],
            }),
            encoding="utf-8",
        )
        (self.analysis / "07_metadata" / "experiment_capabilities.json").write_text(
            json.dumps({"cases": {"0": {"dimension": 3}}}),
            encoding="utf-8",
        )
        (self.analysis / "07_metadata" / "source_contract.json").write_text(
            json.dumps({
                "root": str(self.delivery),
                "manifest_sha256": "a" * 64,
                "experiment_id": "exp1",
            }),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_findings_use_actual_run_id_and_copy_artifacts(self) -> None:
        payload = _load_module().build_findings(
            self.analysis,
            run_id=self.run_id,
            project_root=self.project,
        )
        self.assertEqual(payload["run_id"], self.run_id)
        self.assertEqual(payload["feedback_id"], "feedback_run1")
        self.assertNotEqual(payload["run_id"], "exp1")
        target = (
            self.project
            / "analysis"
            / "findings"
            / "feedback_run1"
            / "artifacts"
        )
        self.assertTrue((target / "03_analysis" / "analysis.json").is_file())
        self.assertTrue(
            (target / "07_metadata" / "source_contract.json").is_file()
        )
        self.assertEqual(
            set(payload["referenced_artifacts"]),
            set(payload["source_contract"]["artifact_sha256"]),
        )
        for relative, digest in payload["source_contract"]["artifact_sha256"].items():
            self.assertEqual(_sha(self.project / relative), digest)

    def test_findings_require_a_real_project_run(self) -> None:
        module = _load_module()
        with self.assertRaisesRegex(Exception, "FINDINGS_RUN_ID_REQUIRED"):
            module.build_findings(
                self.analysis,
                run_id="",
                project_root=self.project,
            )
        with self.assertRaisesRegex(Exception, "Findings source Run is missing"):
            module.build_findings(
                self.analysis,
                run_id="experiment_id_only",
                project_root=self.project,
            )


if __name__ == "__main__":
    unittest.main()
