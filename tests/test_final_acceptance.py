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


class PublicationFigureGateTest(unittest.TestCase):
    def test_missing_rendered_chart_fails_acceptance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "result"
            pub = out / "06_publication_figures"
            rendered = pub / "rendered"
            rendered.mkdir(parents=True)
            (out / "07_metadata").mkdir(parents=True)
            (out / "report").mkdir(parents=True)
            (out / "report/experiment_report.md").write_text("# Report\n")
            (out / "07_metadata/output_contract.json").write_text(
                '{"items": [{"id": "offline_viewer"}]}'
            )
            (pub / "figure_plan.json").write_text(json.dumps({
                "figures": [{
                    "panels": [
                        {"chart_id": "case_0:motion_cracks"},
                        {"chart_id": "case_0:fracture_rose"},
                    ],
                }],
            }))
            valid_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg">'
                '<polyline points="0,0 5,5 10,2" fill="none" stroke="#123456"/>'
                '<circle cx="5" cy="5" r="1.5" fill="#123456"/>'
                '<path d="M0 10 L10 10" stroke="#123456" fill="none"/>'
                '</svg>'
            )
            (pub / "figure_1.svg").write_text(valid_svg)
            (rendered / "case_0_motion_cracks.svg").write_text(valid_svg)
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

            proc = subprocess.run(args, capture_output=True)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            report = json.loads((out / "07_metadata/verification_report.json").read_text())
            self.assertEqual(report["status"], "FAIL")
            self.assertEqual(
                report["publication_figures"]["missing_charts"],
                ["case_0:fracture_rose"],
            )
            self.assertIn(
                "APPROVED_CHART_MISSING:case_0:fracture_rose",
                report["publication_figures"]["issues"],
            )
            gate = [c for c in report["checks"] if c["name"] == "PUBLICATION FIGURES"]
            self.assertEqual(gate[0]["status"], "FAIL")

            (rendered / "case_0_fracture_rose.svg").write_text(valid_svg)
            proc = subprocess.run(args, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads((out / "07_metadata/verification_report.json").read_text())
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["publication_figures"]["issues"], [])

    def test_gate_rejects_blank_truncated_and_missing_plan_cases(self) -> None:
        import sys as _sys
        sys.path.insert(0, str(FINALIZE.parent))
        from finalize_acceptance import _publication_figures_gate

        valid_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<polyline points="0,0 5,5 10,2" fill="none" stroke="#123456"/>'
            '<circle cx="5" cy="5" r="1.5" fill="#123456"/>'
            '<path d="M0 10 L10 10" stroke="#123456" fill="none"/>'
            '</svg>'
        )
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "complete"
            pub = base / "06_publication_figures"
            rendered = pub / "rendered"
            rendered.mkdir(parents=True)
            (base / "03_analysis").mkdir(parents=True)
            ids = ["case_0:motion_cracks", "case_0:fracture_rose"]
            (base / "03_analysis/analysis.json").write_text(
                json.dumps({"charts": [{"id": c} for c in ids]}), encoding="utf-8"
            )
            (pub / "figure_plan.json").write_text(json.dumps({
                "selected_chart_count": 2,
                "figures": [{"panels": [{"chart_id": c} for c in ids]}],
            }), encoding="utf-8")
            (pub / "figure_provenance.json").write_text(
                json.dumps({"charts": {c: {} for c in ids}}), encoding="utf-8"
            )
            (pub / "figure_1.svg").write_text(valid_svg, encoding="utf-8")
            for c in ids:
                safe = c.replace(":", "_")
                (rendered / f"{safe}.svg").write_text(valid_svg, encoding="utf-8")
            self.assertEqual(_publication_figures_gate(base)[0]["status"], "PASS")

            # Blank chart SVG must fail even when file exists and tags look like SVG
            (rendered / "case_0_motion_cracks.svg").write_text("<svg></svg>", encoding="utf-8")
            self.assertEqual(_publication_figures_gate(base)[0]["status"], "FAIL")
            (rendered / "case_0_motion_cracks.svg").write_text(valid_svg, encoding="utf-8")

            # Truncated figures list inconsistent with selected_chart_count / analysis
            (pub / "figure_plan.json").write_text(json.dumps({
                "selected_chart_count": 2, "figures": [],
            }), encoding="utf-8")
            self.assertEqual(_publication_figures_gate(base)[0]["status"], "FAIL")
            (pub / "figure_plan.json").write_text(json.dumps({
                "selected_chart_count": 2,
                "figures": [{"panels": [{"chart_id": c} for c in ids]}],
            }), encoding="utf-8")

            # Missing plan while analysis/provenance record selected charts -> FAIL
            (pub / "figure_plan.json").unlink()
            self.assertEqual(_publication_figures_gate(base)[0]["status"], "FAIL")

            # Approved chart IDs independent of plan also enforce presence
            (pub / "figure_plan.json").write_text(json.dumps({
                "selected_chart_count": 2,
                "figures": [{"panels": [{"chart_id": c} for c in ids]}],
            }), encoding="utf-8")
            extra = ids + ["case_0:unrendered_extra"]
            g, d = _publication_figures_gate(base, approved_chart_ids=extra)
            self.assertEqual(g["status"], "FAIL")
            self.assertIn("case_0:unrendered_extra", d["missing_charts"])

            # Genuine zero-chart task remains NOT_APPLICABLE
            empty = Path(tmp) / "no_charts"
            (empty / "03_analysis").mkdir(parents=True)
            (empty / "03_analysis/analysis.json").write_text(
                json.dumps({"charts": []}), encoding="utf-8"
            )
            self.assertEqual(
                _publication_figures_gate(empty)[0]["status"], "NOT_APPLICABLE"
            )
