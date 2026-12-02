from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_re import CalibrationRecord, ResearchLedger  # noqa: E402
from pfc_re.contracts import ResearchProject  # noqa: E402
from pfc_re.enums import LifecycleStatus  # noqa: E402
from pfc_re.spec_contracts import EvidenceClaim  # noqa: E402


class ContractRegressionTests(unittest.TestCase):
    def test_calibration_record_is_public(self) -> None:
        self.assertEqual(CalibrationRecord.object_type, "CalibrationRecord")

    def test_chart_variant_survives_serialization(self) -> None:
        claim = EvidenceClaim(
            source_refs=["run-1"],
            claim="chart variant",
            scope="test scope",
            limitations="test limitations",
            is_chart_variant=True,
        )
        self.assertTrue(claim.to_dict()["is_chart_variant"])

    def test_dedupe_key_content_conflict_is_not_silent(self) -> None:
        ledger = ResearchLedger()
        first = ResearchProject(
            id="proj_1",
            project_id="p1",
            name="first",
            status=LifecycleStatus.ACTIVE.value,
        )
        second = ResearchProject(
            id="proj_2",
            project_id="p1",
            name="second",
            status=LifecycleStatus.ACTIVE.value,
        )
        ledger.add(first, dedupe_key="same-key")
        with self.assertRaises(Exception):
            ledger.add(second, dedupe_key="same-key")


if __name__ == "__main__":
    unittest.main()
