import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FINALIZE = ROOT / "skills/pfc-scientific-visualization/scripts/finalize_acceptance.py"


class FinalAcceptanceTest(unittest.TestCase):
    def test_first_pass_and_repeated_failure_keep_report_and_index_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "result"
            meta = out / "07_metadata"
            meta.mkdir(parents=True)
            (meta / "output_contract.json").write_text('{"items": [{"id": "offline_viewer"}]}')
            report = out / "report/experiment_report.md"
            report.parent.mkdir()
            report.write_text("# Original report\n")
            args = [sys.executable, str(FINALIZE), "--result-root", str(out)]
            inputs = {
                "pfc-result": {"status": "COMPLETE", "data_boundary": "REAL_PFC",
                               "engine": {"runtime_mode": "CONSOLE"}},
                "capture-validation": {"status": "PASS"},
                "payload-integrity": {"status": "PASS"},
                "browser-acceptance": {"pass": True},
            }
            for name, payload in inputs.items():
                file = root / name
                file.write_text(json.dumps(payload))
                args.extend(["--" + name, str(file)])
            for expected in ("PASS", "PASS", "FAIL"):
                if expected == "FAIL":
                    (root / "browser-acceptance").write_text('{"pass": false}')
                proc = subprocess.run(args, capture_output=True)
                self.assertEqual(proc.returncode, int(expected == "FAIL"), proc.stderr)
                text = report.read_text(encoding="utf-8")
                self.assertEqual(text.count("## Final acceptance"), 1)
                self.assertIn(f"Status: `{expected}`", text)
                self.assertTrue(text.startswith("# Original report"))
                index = json.loads((meta / "output_index.json").read_bytes())
                self.assertEqual(index["verification"]["status"], expected)
                paths = {entry["path"] for entry in index["files"]}
                self.assertEqual(paths, {p.relative_to(out).as_posix() for p in out.rglob("*")
                                         if p.is_file() and p.name != "output_index.json"})
                for entry in index["files"]:
                    data = (out / entry["path"]).read_bytes()
                    self.assertEqual(entry["size_bytes"], len(data), entry["path"])
                    self.assertEqual(entry["sha256"], hashlib.sha256(data).hexdigest())
