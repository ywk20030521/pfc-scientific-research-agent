from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TrainingEvaluationImmutabilityTests(unittest.TestCase):
    def _fixture(self, parent: Path) -> tuple[Path, Path]:
        skill = parent / "skills" / "pfc-interaction"
        scripts = skill / "scripts"
        training = skill / "training"
        scripts.mkdir(parents=True)
        training.mkdir(parents=True)
        shutil.copy2(
            ROOT / "skills" / "pfc-interaction" / "scripts" / "evaluate_training.py",
            scripts / "evaluate_training.py",
        )
        shutil.copy2(
            ROOT / "skills" / "pfc-interaction" / "training" / "questions.jsonl",
            training / "questions.jsonl",
        )
        report = training / "evaluation_report.json"
        shutil.copy2(
            ROOT / "skills" / "pfc-interaction" / "training" / "evaluation_report.json",
            report,
        )
        return scripts / "evaluate_training.py", report

    def test_default_evaluation_does_not_rewrite_installed_report(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            script, report = self._fixture(Path(temp))
            before = digest(report)
            process = subprocess.run(
                [sys.executable, str(script), "--strict"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertEqual(digest(report), before)
            self.assertIn("stdout-only", process.stdout)

    def test_external_report_is_explicit_and_uses_lf(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            script, report = self._fixture(base)
            source_before = digest(report)
            output = base / "outside" / "evaluation.json"
            process = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--strict",
                    "--report",
                    str(output),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertTrue(output.is_file())
            self.assertEqual(digest(report), source_before)
            self.assertNotIn(b"\r\n", output.read_bytes())


if __name__ == "__main__":
    unittest.main()
