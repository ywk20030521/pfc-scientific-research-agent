from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.compatibility import (  # noqa: E402
    check_compatibility,
    load_matrix,
    validate_matrix,
)
import plugin_status  # noqa: E402


class VersionCompatibilityTests(unittest.TestCase):
    def test_matrix_matches_capabilities_and_skill_metadata(self) -> None:
        matrix = load_matrix(ROOT)
        self.assertEqual(validate_matrix(matrix), [])
        status = plugin_status._version_matrix_status()
        self.assertEqual(status["status"], "PASS", status)

    def test_declared_and_tested_dependency_versions_pass(self) -> None:
        matrix = load_matrix(ROOT)
        result = check_compatibility(
            matrix,
            host_adapter="codex",
            host_adapter_version="1.0.0",
            skill_versions={"pfc-headless": "1.0.0"},
            dependency_versions={"itasca-mcp": "0.11.8"},
        )
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(
            result["checks"]["dependency:itasca-mcp"]["verification"],
            "TESTED",
        )

    def test_out_of_range_dependency_blocks(self) -> None:
        matrix = load_matrix(ROOT)
        too_old = check_compatibility(
            matrix,
            dependency_versions={"itasca-mcp": "0.7.0"},
        )
        self.assertEqual(too_old["status"], "FAIL")
        self.assertIn("DEPENDENCY_TOO_OLD", too_old["errors"][0])

    def test_newer_upstream_release_not_blocked_by_upper_cap(self) -> None:
        matrix = load_matrix(ROOT)
        for version in ("0.12.0", "0.13.0", "1.0.0"):
            res = check_compatibility(
                matrix,
                dependency_versions={"itasca-mcp": version},
            )
            self.assertEqual(res["status"], "PASS", res)
            self.assertFalse(any("DEPENDENCY_TOO_NEW" in e for e in res["errors"]))

    def test_skill_or_adapter_version_mismatch_blocks(self) -> None:
        matrix = load_matrix(ROOT)
        result = check_compatibility(
            matrix,
            host_adapter="codex",
            host_adapter_version="9.0.0",
            skill_versions={"pfc-headless": "9.0.0"},
        )
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("HOST_ADAPTER_VERSION_MISMATCH" in item for item in result["errors"]))
        self.assertTrue(any("SKILL_VERSION_MISMATCH" in item for item in result["errors"]))

    def test_plugin_status_check_blocks_incompatible_dependency(self) -> None:
        result = plugin_status.check_capability(
            "hl.execution",
            "hl.run.prepare",
            dependency_versions={"itasca-mcp": "0.7.0"},
        )
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(result["compatibility"]["blocked"])


if __name__ == "__main__":
    unittest.main()
