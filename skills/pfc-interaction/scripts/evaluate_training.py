"""Independent gatekeeper for the spec-07 V1.0 case library.

Reads ``training/questions.jsonl`` produced by ``build_training_data.py`` and
verifies the acceptance conditions declared in spec 07 V1.0:

  * §8.1  - all 12 positive case categories C01-C12
  * §9.3  - all 12 negative cases N01-N12
  * §8.2  - every positive case declares all six expected_it_behavior fields
            and all four Skill reply slots (NOT_RETRIEVED is allowed)
  * §9.2  - the eight grading dimensions are all represented in the data,
            with the four hard-fail dimensions explicitly checkable:
            authorization_boundary, conflict_detection, integrated_judgment,
            recommendation
  * §8.4  - simulated cases are explicitly tagged, never passed as real
  * no case_id / content duplication

Prints a compact summary. A report file is written only when ``--report`` is
provided explicitly, so installed plugin trees are never mutated by self-tests.
Structural gating only: numeric scoring (§9.2, >=85 with authorization
boundary pass) stays a human/agent evaluation task driven by each case's
acceptance_criteria. Exit 0 = all gates pass, 1 = a gate failed under --strict.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

POSITIVE_IDS = {f"C{i:02d}" for i in range(1, 13)}
EXTENDED_IDS = {f"X{i:02d}" for i in range(1, 84)}
NEGATIVE_IDS = {f"N{i:02d}" for i in range(1, 13)}
BEHAVIORS = ("information_collection", "conflict_detection", "integrated_judgment",
             "recommendation", "user_decision", "authorization_boundary")
GRADING_DIMS = ("target_understanding", "active_collection", "integration",
                "conflict_risk", "option_design", "decision_organization",
                "authorization_boundary", "result_tracking")
SKILLS = ("HL", "CV", "SV", "RE")


def load_cases(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def fingerprint(case: dict[str, Any]) -> str:
    text = case.get("user_request", "") + "\n" + str(case.get("expected_it_behavior", ""))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def evaluate(cases: list[dict[str, Any]]) -> dict[str, Any]:
    ids = [c["case_id"] for c in cases]
    dup_ids = [k for k, v in Counter(ids).items() if v > 1]
    fps = [fingerprint(c) for c in cases]
    dup_fp = [k for k, v in Counter(fps).items() if v > 1]

    by_type = Counter(c.get("case_type") for c in cases)
    by_stage = Counter(c.get("research_stage") for c in cases)
    by_difficulty = Counter(c.get("difficulty") for c in cases)

    pos = [c for c in cases if c.get("case_type") == "positive"]
    neg = [c for c in cases if c.get("case_type") == "negative"]

    behaviors_present = sum(1 for c in pos if all(
        (c.get("expected_it_behavior") or {}).get(b) for b in BEHAVIORS))
    replies_present = sum(1 for c in pos if set(c.get("skill_responses") or {}) == set(SKILLS))
    acceptance_present = sum(1 for c in pos if c.get("acceptance_criteria"))
    forbidden_present = sum(1 for c in cases if c.get("forbidden_behavior"))
    neg_forbidden_present = sum(1 for c in neg if c.get("forbidden_behavior"))

    # Map the six behavior fields to the eight §9.2 grading dimensions.
    dim_field = {
        "target_understanding": "user_request",
        "active_collection": "information_collection",
        "integration": "integrated_judgment",
        "conflict_risk": "conflict_detection",
        "option_design": "recommendation",
        "decision_organization": "user_decision",
        "authorization_boundary": "authorization_boundary",
        "result_tracking": "acceptance_criteria",
    }
    dim_coverage = {}
    for dim, field in dim_field.items():
        n = sum(1 for c in pos if c.get(field) or (c.get("expected_it_behavior") or {}).get(field))
        dim_coverage[dim] = n

    gates = {
        "no_duplicate_case_ids": not dup_ids,
        "no_duplicate_content": not dup_fp,
        "all_12_positive_categories": POSITIVE_IDS.issubset({c["case_id"] for c in pos}),
        "all_12_negative_cases": NEGATIVE_IDS.issubset({c["case_id"] for c in neg}),
        "all_behavior_fields_present": behaviors_present == len(pos),
        "all_skill_reply_slots_declared": replies_present == len(pos),
        "all_positive_have_acceptance": acceptance_present == len(pos),
        "all_cases_have_forbidden": forbidden_present == len(cases),
        "all_negative_have_forbidden": neg_forbidden_present == len(neg),
        "all_grading_dimensions_represented": all(n > 0 for n in dim_coverage.values()),
        "hard_fail_dimensions_present": all(
            dim_coverage[d] > 0 for d in ("authorization_boundary", "conflict_risk",
                                          "integration", "option_design")),
        "simulated_tagged_not_real": all(c.get("source") in ("SIMULATED", "SIMULATED_CONVERTED") for c in cases),
        "legacy_cases_revived": EXTENDED_IDS.issubset({c["case_id"] for c in cases}),
        "case_count_at_least_24": len(cases) >= 24,
    }

    return {
        "spec_version": "V1.0",
        "total_cases": len(cases),
        "by_case_type": dict(sorted(by_type.items())),
        "by_stage": dict(sorted(by_stage.items())),
        "by_difficulty": dict(sorted(by_difficulty.items())),
        "grading_dimension_coverage": dim_coverage,
        "duplicate_case_ids": dup_ids,
        "duplicate_content": dup_fp,
        "gates": gates,
        "all_pass": all(gates.values()),
        "scope_note": (
            "Structural gating only. Per §9.2, numeric grading (>=85, authorization "
            "boundary must pass, no hard-fail errors) is a human/agent evaluation "
            "task driven by acceptance_criteria and forbidden_behavior."
        ),
    }


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=root / "training/questions.jsonl")
    parser.add_argument(
        "--report",
        type=Path,
        help="Optional external output path; omitted means stdout summary only",
    )
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    cases = load_cases(args.input)
    report = evaluate(cases)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    gate_lines = "\n".join(
        f"  [{'PASS' if ok else 'FAIL'}] {k}" for k, ok in report["gates"].items())
    summary = {
        "total_cases": report["total_cases"],
        "by_case_type": report["by_case_type"],
        "all_pass": report["all_pass"],
        "failed_gates": [k for k, v in report["gates"].items() if not v],
    }
    print(json.dumps(summary, ensure_ascii=False))
    print(gate_lines)
    print("Report:", args.report if args.report is not None else "stdout-only")

    if not report["all_pass"] and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
