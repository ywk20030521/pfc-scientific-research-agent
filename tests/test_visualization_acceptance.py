from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-scientific-visualization" / "scripts"))

from run_acceptance import run_acceptance  # noqa: E402


class VisualizationAcceptanceTests(unittest.TestCase):
    def test_stale_browser_report_is_not_reused(self) -> None:
        analysis = Path(tempfile.mkdtemp())
        viewer = analysis / "04_viewer" / "scientific_viewer.html"
        viewer.parent.mkdir(parents=True)
        viewer.write_text("<html></html>", encoding="utf-8")
        metadata = analysis / "07_metadata"
        metadata.mkdir(parents=True)
        stale = metadata / "browser_acceptance.json"
        stale.write_text(json.dumps({"pass": True}), encoding="utf-8")

        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="browser failed")
        with patch("run_acceptance.subprocess.run", return_value=failed):
            result = run_acceptance(analysis, browser="missing-browser")

        self.assertEqual(result["browser_acceptance"]["status"], "FAIL")
        self.assertFalse(stale.exists())


if __name__ == "__main__":
    unittest.main()
