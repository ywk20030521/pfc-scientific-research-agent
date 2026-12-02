from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import deployment_audit  # noqa: E402


class DeploymentBoundaryTests(unittest.TestCase):
    def test_profiles_separate_local_execution_from_portable_skills(self) -> None:
        profiles = deployment_audit.load_profiles()
        result = deployment_audit.validate_profiles(profiles)
        self.assertEqual(result["status"], "PASS")
        self.assertIs(
            profiles["profiles"]["local-plugin"]["execution"]["pfc"],
            True,
        )
        for name in ("portable-host-skill", "hosted-api-skill"):
            self.assertIs(profiles["profiles"][name]["execution"]["pfc"], False)

    def test_structural_audit_passes_without_claiming_hosted_readiness(self) -> None:
        result = deployment_audit.audit(measure_archives=False)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["portable_host_skill"]["status"], "PASS")
        self.assertEqual(result["hosted_api_skill"]["status"], "NOT_MEASURED")
        self.assertFalse(result["hosted_api_skill"]["measured"])

    def test_rejects_hosted_execution_claim(self) -> None:
        profiles = deployment_audit.load_profiles()
        profiles["profiles"]["hosted-api-skill"]["execution"]["pfc"] = True
        result = deployment_audit.validate_profiles(profiles)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("must not claim PFC" in item for item in result["errors"]))

    def test_hosted_measurement_excludes_development_examples(self) -> None:
        result = deployment_audit.audit(measure_archives=True)
        self.assertEqual(result["hosted_api_skill"]["status"], "PASS")
        self.assertEqual(result["hosted_api_skill"]["warnings"], [])
        visualization = result["packages"]["pfc-scientific-visualization"]
        self.assertLess(
            visualization["hosted_file_count"],
            visualization["file_count"],
        )


if __name__ == "__main__":
    unittest.main()
