"""C0 公共契约读取测试（v0.1.0 草案）。

运行（仓库根）::

    python docs/trusted-modeling/contracts/test_read_contract.py
    python -m unittest discover -s docs/trusted-modeling/contracts -p "test_read_contract.py"

边界：
- 只读取 ``docs/trusted-modeling/contracts/`` 下的契约与示例，不读取真实试验数据。
- ``reading_verdict`` 只表示契约读取结论（PASS / MISSING_EVIDENCE / FAILED），
  不是科学验证结论；``scientific_validation`` 恒为 ``NOT_VERIFIED``。
- 缺证（MISSING_EVIDENCE）不得被读成 PASS；明确失败（FAILED）保留原判据，
  不得改阈值追溯判通过。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTRACT_PATH = HERE / "field_mapping.json"
EXPECTED_PATH = HERE / "examples" / "expected_verdicts.json"

# 任务书 03_Codex_证据与集成.md "必需信息" 列出的 13 项。
REQUIRED_FIELD_NAMES = [
    "topic_case",
    "data_role",
    "model_version",
    "parameter_snapshot",
    "condition_fingerprint",
    "run_and_data_source",
    "analysis_version",
    "metrics",
    "criterion",
    "anomalies",
    "recommendations",
    "parent_version",
    "verification_status",
]

ACCEPTABLE_FIELD_STATUSES = {"PROVIDED", "NOT_APPLICABLE"}
MISSING_FIELD_STATUSES = {"NOT_PROVIDED", "NOT_CAPTURED", "NOT_VERIFIED"}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def read_record(record: dict, contract: dict) -> dict:
    """按 v0.1.0 草案读取一条记录并给出 reading_verdict。

    规则见 field_mapping.json 的 verdict_rules：
    1. FAILED：verification_status == FAIL 或 criterion.verdict == NOT_MET。
    2. MISSING_EVIDENCE：非 FAILED 且任一必需字段缺失/缺证，或
       verification_status ∈ {UNKNOWN, NOT_RUN, WARNING}。
    3. PASS：其余情况（全部必需字段 PROVIDED 或带 reason 的 NOT_APPLICABLE，
       且 verification_status == PASS）。
    """
    vocab = contract["status_vocabularies"]
    missing: list[str] = []
    reasons: list[str] = []

    for spec in contract["required_fields"]:
        name = spec["name"]
        value = record.get(name)
        if name == "verification_status":
            if not isinstance(value, str) or not value.strip():
                missing.append(name)
                reasons.append("%s: absent" % name)
            elif value not in vocab["verification_status"]:
                missing.append(name)
                reasons.append("%s: invalid value %r" % (name, value))
            continue
        if not isinstance(value, dict):
            missing.append(name)
            reasons.append("%s: absent or not an object" % name)
            continue
        status = value.get("status")
        if status not in vocab["field_status"]:
            missing.append(name)
            reasons.append("%s: invalid/absent status %r" % (name, status))
            continue
        if status in MISSING_FIELD_STATUSES:
            missing.append(name)
            reasons.append(
                "%s: %s (%s)" % (name, status, value.get("reason") or "reason missing")
            )
            continue
        if status == "NOT_APPLICABLE":
            if not str(value.get("reason") or "").strip():
                missing.append(name)
                reasons.append("%s: NOT_APPLICABLE without reason" % name)
                continue
        for key in spec.get("must_have", []):
            if key not in value:
                missing.append(name)
                reasons.append("%s: missing key %s" % (name, key))
                break

    verification = record.get("verification_status")
    criterion = record.get("criterion")
    criterion_verdict = criterion.get("verdict") if isinstance(criterion, dict) else None

    if verification == "FAIL" or criterion_verdict == "NOT_MET":
        reading = "FAILED"
    elif missing or verification in ("UNKNOWN", "NOT_RUN", "WARNING"):
        reading = "MISSING_EVIDENCE"
    else:
        reading = "PASS"
    return {"reading_verdict": reading, "missing_fields": missing, "reasons": reasons}


class TestContractDefinition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = load_json(CONTRACT_PATH)

    def test_required_fields_match_task_book(self):
        names = [f["name"] for f in self.contract["required_fields"]]
        self.assertEqual(names, REQUIRED_FIELD_NAMES)
        self.assertEqual(self.contract["contract_version"], "0.1.0")
        self.assertEqual(
            self.contract["status"], "DRAFT_PENDING_THREE_PARTY_FREEZE"
        )

    def test_every_required_field_has_mapping(self):
        for spec in self.contract["required_fields"]:
            self.assertTrue(spec.get("label"), spec["name"])
            self.assertTrue(spec.get("maps_to"), spec["name"])

    def test_vocabularies(self):
        vocab = self.contract["status_vocabularies"]
        self.assertEqual(
            vocab["field_status"],
            ["PROVIDED", "NOT_PROVIDED", "NOT_CAPTURED", "NOT_VERIFIED", "NOT_APPLICABLE"],
        )
        self.assertEqual(
            vocab["verification_status"],
            ["PASS", "FAIL", "WARNING", "NOT_RUN", "NOT_APPLICABLE", "UNKNOWN"],
        )
        self.assertEqual(vocab["reading_verdict"], ["PASS", "MISSING_EVIDENCE", "FAILED"])
        self.assertEqual(vocab["scientific_validation_const"], "NOT_VERIFIED")


class TestExampleRecords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = load_json(CONTRACT_PATH)
        cls.expected = load_json(EXPECTED_PATH)
        cls.records = {
            key: load_json(HERE / case["file"])
            for key, case in cls.expected["cases"].items()
        }

    def test_examples_are_marked_simulated(self):
        for key, record in self.records.items():
            self.assertIs(record.get("simulated"), True, key)
            self.assertEqual(record.get("evidence_type"), "SYNTHETIC_DRILL", key)
            self.assertTrue(str(record.get("simulated_note") or "").strip(), key)
            self.assertEqual(record.get("contract_version"), "0.1.0", key)

    def test_expected_verdicts(self):
        for key, case in self.expected["cases"].items():
            result = read_record(self.records[key], self.contract)
            self.assertEqual(result["reading_verdict"], case["reading_verdict"], key)
            self.assertEqual(result["missing_fields"], case["missing_fields"], key)
            if case.get("reason_code"):
                joined = "\n".join(result["reasons"]) + json.dumps(
                    self.records[key], ensure_ascii=False
                )
                self.assertIn(case["reason_code"], joined, key)

    def test_missing_example_reasons_are_readable(self):
        result = read_record(self.records["missing"], self.contract)
        self.assertEqual(result["reading_verdict"], "MISSING_EVIDENCE")
        self.assertTrue(result["reasons"])
        self.assertIn("LOAD_UNIT_MISSING", self.records["missing"]["metrics"]["reason"])
        self.assertNotEqual(self.records["missing"]["verification_status"], "PASS")

    def test_failed_example_keeps_failure(self):
        record = self.records["failed"]
        self.assertEqual(record["verification_status"], "FAIL")
        self.assertEqual(record["criterion"]["verdict"], "NOT_MET")
        result = read_record(record, self.contract)
        self.assertEqual(result["reading_verdict"], "FAILED")

    def test_scientific_validation_is_never_promoted(self):
        for key, record in self.records.items():
            self.assertEqual(record.get("scientific_validation"), "NOT_VERIFIED", key)

    def test_metric_items_use_known_statuses(self):
        vocab = self.contract["status_vocabularies"]
        for key, record in self.records.items():
            for item in record["metrics"]["items"]:
                self.assertIn(item["status"], vocab["metric_status"], key)
                if item["status"] == "NOT_COMPUTED":
                    self.assertTrue(str(item.get("reason") or "").strip(), key)

    def test_required_fields_present_in_every_example(self):
        for key, record in self.records.items():
            for name in REQUIRED_FIELD_NAMES:
                self.assertIn(name, record, "%s: %s" % (key, name))


if __name__ == "__main__":
    unittest.main(verbosity=2)
