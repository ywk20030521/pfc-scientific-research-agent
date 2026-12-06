from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "cv_inspect.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("cv_inspect_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class CvInspectMissingChannelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        # delivery.parents[1] must hold project.json
        self.project = self.root / "project"
        self.delivery = self.project / "deliveries" / "run1"
        self.delivery.mkdir(parents=True)
        (self.project / "project.json").write_text(
            json.dumps({"project_id": "proj1"}), encoding="utf-8"
        )
        self.analysis = self.project / "analysis_sv" / "run1"
        (self.analysis / "03_analysis").mkdir(parents=True)
        (self.analysis / "07_metadata").mkdir(parents=True)
        (self.analysis / "07_metadata" / "source_contract.json").write_text(
            json.dumps({"manifest_sha256": "a" * 64}), encoding="utf-8"
        )
        self.output = self.root / "cv_result.json"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _write_stats(self, stats: dict) -> None:
        (self.analysis / "03_analysis" / "analysis.json").write_text(
            json.dumps({"cases": [{"statistics": stats}]}), encoding="utf-8"
        )

    def test_not_captured_stats_do_not_crash(self) -> None:
        """FLOW-02: NOT_CAPTURED channels must not raise KeyError: 'max'."""
        self._write_stats({
            "axial_stress_pa": {"status": "NOT_CAPTURED"},
            "axial_strain": {"status": "NOT_CAPTURED"},
        })
        report = _load_module().inspect(
            self.delivery, self.analysis, "195b0d", self.output
        )
        self.assertTrue(self.output.is_file())
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["verification_status"], "NOT_VERIFIED")
        self.assertEqual(report["calibration_status"], "NOT_VERIFIED")
        self.assertEqual(
            sorted(report["missing_channels"]),
            ["axial_strain", "axial_stress_pa"],
        )
        self.assertFalse(report["target_registered"])
        self.assertIsNone(report["selected_relation"])
        metrics = report["project"]["runs"][f"calrun_{self.delivery.name}"]["metrics"]
        self.assertEqual(metrics, {})
        # No fabricated numeric value anywhere in channel descriptors.
        for desc in report["observation_channels"].values():
            self.assertEqual(desc["status"], "NOT_CAPTURED")
            self.assertNotIn("max", desc)

    def test_partially_captured_keeps_only_real_values(self) -> None:
        self._write_stats({
            "axial_stress_pa": {"status": "GENERATED", "max": 12345.0},
            "axial_strain": {"status": "NOT_CAPTURED"},
        })
        report = _load_module().inspect(
            self.delivery, self.analysis, "195b0d", self.output
        )
        self.assertEqual(report["missing_channels"], ["axial_strain"])
        self.assertTrue(report["target_registered"])
        metrics = report["project"]["runs"][f"calrun_{self.delivery.name}"]["metrics"]
        self.assertEqual(metrics, {"peak_nominal_axial_stress_pa": 12345.0})
        self.assertNotIn("max_engineering_strain", metrics)

    def test_non_numeric_max_is_not_fabricated(self) -> None:
        self._write_stats({
            "axial_stress_pa": {"status": "GENERATED", "max": "n/a"},
            "axial_strain": {"status": "GENERATED", "max": 0.01},
        })
        report = _load_module().inspect(
            self.delivery, self.analysis, "195b0d", self.output
        )
        self.assertIn("axial_stress_pa", report["missing_channels"])
        self.assertFalse(report["target_registered"])
        self.assertEqual(
            report["observation_channels"]["axial_stress_pa"]["reason"],
            "NON_NUMERIC_MAX",
        )


    def test_condition_is_not_invented_without_delivery_metadata(self) -> None:
        self._write_stats({
            "axial_stress_pa": {"status": "GENERATED", "max": 12345.0},
            "axial_strain": {"status": "GENERATED", "max": 0.01},
        })
        report = _load_module().inspect(
            self.delivery, self.analysis, "195b0d", self.output
        )
        condition = report["project"]["condition"]
        for key in (
            "contact_model",
            "gradation",
            "preparation",
            "boundary",
            "loading",
        ):
            self.assertEqual(condition[key], "NOT_RECORDED", key)
        self.assertIsNone(condition["porosity"])
        self.assertEqual(condition["dimension"], "3D")

    def test_condition_reads_recorded_delivery_parameters(self) -> None:
        (self.delivery / "metadata.json").write_text(
            json.dumps({
                "engine_version": "9.0.0",
                "parameters": {
                    "contact_model": "linearpbond",
                    "gradation": "3.6 mm cubic",
                    "loading": "top wall -0.04 m/s",
                    "emod_pa": 1.0e10,
                },
            }),
            encoding="utf-8",
        )
        self._write_stats({
            "axial_stress_pa": {"status": "GENERATED", "max": 12345.0},
            "axial_strain": {"status": "GENERATED", "max": 0.01},
        })
        report = _load_module().inspect(
            self.delivery, self.analysis, "195b0d", self.output
        )
        condition = report["project"]["condition"]
        self.assertEqual(condition["contact_model"], "linearpbond")
        self.assertEqual(condition["gradation"], "3.6 mm cubic")
        self.assertEqual(condition["loading"], "top wall -0.04 m/s")
        self.assertEqual(condition["pfc_version"], "9.0.0")
        parameter = next(iter(report["project"]["parameters"].values()))
        self.assertEqual(parameter["current_value"], 1.0e10)


if __name__ == "__main__":
    unittest.main()
