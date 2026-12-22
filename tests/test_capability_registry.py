from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.runtime import validate_capability_registry  # noqa: E402


class CapabilityRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = json.loads(
            (ROOT / "config" / "capabilities.json").read_text(encoding="utf-8")
        )
        self.re_capability = next(
            item
            for item in self.registry["capabilities"]
            if item["capability_id"] == "re.evidence"
        )

    def test_re_evidence_splits_protocol_and_scientific_modules(self) -> None:
        components = {
            item["id"]: item
            for item in self.re_capability.get("components", [])
        }
        self.assertEqual(
            components["re.technical_chain"]["implementation_status"],
            "IMPLEMENTED",
        )
        self.assertEqual(
            components["re.m1_m6_review"]["implementation_status"],
            "NOT_IMPLEMENTED",
        )

    def test_shipped_registry_is_structurally_valid(self) -> None:
        self.assertEqual(validate_capability_registry(self.registry), [])

    def test_registry_rejects_invalid_component_status(self) -> None:
        self.re_capability.setdefault("components", []).append({
            "id": "invalid.component",
            "implementation_status": "DONE",
            "verification_level": "TESTED",
        })
        issues = validate_capability_registry(self.registry)
        self.assertTrue(
            any("invalid.component" in issue for issue in issues),
            issues,
        )


if __name__ == "__main__":
    unittest.main()
