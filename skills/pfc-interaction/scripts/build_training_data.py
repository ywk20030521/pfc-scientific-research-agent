"""Build the spec-07 V1.0 case-library training data.

Source of truth: references/specs/07_interaction-experiment-question-training-cases.md
The case library lives in §8A and uses the §8.2 nested schema:

  case_id / case_name / research_stage / difficulty / source / case_type
  scenario: {user_request, existing_context, constraints}
  skill_responses: {HL, CV, SV, RE}
  expected_it_behavior: {information_collection, conflict_detection,
      integrated_judgment, recommendation, user_decision, authorization_boundary}
  forbidden_behavior: [..]
  acceptance_criteria: [..]

Outputs:
  training/questions.jsonl          - one validated case per line
  training/validation_report.json   - audit + coverage + quality gates

Parser handles only the restricted YAML subset actually used: top-level
scalars, one level of nested mapping (2-space indent), and 2-space `- item`
lists. No third-party dependency.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

CASE_ID_RE = re.compile(r"^case_id:\s*(\S+)")
TOP_KEY_RE = re.compile(r"^([a-z_][a-z0-9_]*):\s*(.*)$")
SUB_KEY_RE = re.compile(r"^  ([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$")

SKILLS = ("HL", "CV", "SV", "RE")
BEHAVIORS = ("information_collection", "conflict_detection", "integrated_judgment",
             "recommendation", "user_decision", "authorization_boundary")
DIFFICULTIES = {"basic", "intermediate", "advanced", "expert"}
POSITIVE_IDS = {f"C{i:02d}" for i in range(1, 13)}
NEGATIVE_IDS = {f"N{i:02d}" for i in range(1, 13)}


def parse_block(block: str) -> dict:
    result: dict = {}
    section: str | None = None
    for raw in block.splitlines():
        if not raw.strip():
            continue
        if raw.startswith("  - ") and section:
            result.setdefault(section + "_list", []).append(raw[4:].strip())
            continue
        m = SUB_KEY_RE.match(raw)
        if m and section:
            key, val = m.group(1), m.group(2).strip()
            result.setdefault(section, {})[key] = None if val in ("null", "~") else val
            continue
        m = TOP_KEY_RE.match(raw)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if val == "":
                section = key
                result.setdefault(key, {})
            else:
                section = None
                result[key] = None if val in ("null", "~") else val
    for f in ("forbidden_behavior", "acceptance_criteria"):
        if result.get(f + "_list"):
            result[f] = result.pop(f + "_list")
        else:
            result.pop(f + "_list", None)
    return result


def extract_cases(text: str) -> list[dict]:
    cases = []
    for m in re.finditer(r"```yaml\s*\n(.*?)\n```", text, flags=re.S):
        block = m.group(1)
        if "case_id:" not in block:
            continue
        case = parse_block(block)
        if not case.get("case_id"):
            continue
        # Skip the §8.2 format template (case_id is a placeholder word).
        if not re.match(r"^[CNX]\d{2}$", case["case_id"]):
            continue
        # Skip the §8.2 format template: it has no source: SIMULATED tag.
        if not case.get("source"):
            continue
        cases.append(case)
    return cases


def flatten(case: dict) -> dict:
    """Flatten nested dicts for JSONL consumers while keeping the schema visible."""
    sc = case.get("scenario") or {}
    sr = case.get("skill_responses") or {}
    ib = case.get("expected_it_behavior") or {}
    return {
        "case_id": case["case_id"],
        "case_name": case.get("case_name") or "",
        "research_stage": case.get("research_stage") or "",
        "difficulty": case.get("difficulty") or "",
        "source": case.get("source") or "",
        "legacy_id": case.get("legacy_id") or "",
        "case_type": case.get("case_type") or ("negative" if case["case_id"].startswith("N") else "positive"),
        "user_request": sc.get("user_request") or "",
        "existing_context": sc.get("existing_context") or "",
        "constraints": sc.get("constraints") or "",
        "skill_responses": {k: sr.get(k) for k in SKILLS},
        "expected_it_behavior": {k: ib.get(k) for k in BEHAVIORS},
        "forbidden_behavior": case.get("forbidden_behavior") or [],
        "acceptance_criteria": case.get("acceptance_criteria") or [],
    }


def validate(c: dict) -> list[str]:
    errors = []
    for k in ("case_id", "case_name", "research_stage", "difficulty", "source"):
        if not c.get(k):
            errors.append(f"missing:{k}")
    if not c.get("user_request"):
        errors.append("missing:scenario.user_request")
    if c.get("difficulty") and c["difficulty"] not in DIFFICULTIES:
        errors.append("invalid_difficulty")
    if c.get("case_type") == "positive":
        if not c.get("acceptance_criteria"):
            errors.append("missing:acceptance_criteria")
        if not c.get("forbidden_behavior"):
            errors.append("missing:forbidden_behavior")
        for k in BEHAVIORS:
            if not (c.get("expected_it_behavior") or {}).get(k):
                errors.append(f"missing:behavior.{k}")
        if not any((c.get("skill_responses") or {}).values()):
            errors.append("missing:skill_responses")
    if c.get("case_type") == "negative":
        if not c.get("forbidden_behavior"):
            errors.append("missing:forbidden_behavior")
    return errors


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, default=root / "references/specs/07_interaction-experiment-question-training-cases.md")
    p.add_argument("--out-dir", type=Path, default=root / "training")
    args = p.parse_args()

    cases = extract_cases(args.source.read_text(encoding="utf-8"))
    accepted, rejected, duplicates = [], [], []
    seen_ids, seen_hash = set(), {}
    for raw in cases:
        c = flatten(raw)
        cid = c["case_id"]
        errs = validate(c)
        if errs:
            rejected.append({"case_id": cid, "reasons": errs})
            continue
        if cid in seen_ids:
            duplicates.append({"case_id": cid, "reason": "duplicate_case_id"})
            continue
        fp = hashlib.sha256((c["user_request"] + "\n" + str(c["expected_it_behavior"])).encode("utf-8")).hexdigest()[:16]
        if fp in seen_hash:
            duplicates.append({"case_id": cid, "reason": f"duplicate_of:{seen_hash[fp]}"})
            continue
        seen_ids.add(cid); seen_hash[fp] = cid
        accepted.append(c)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    with (args.out_dir / "questions.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for c in accepted:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")

    pos = {c["case_id"] for c in accepted if c["case_type"] == "positive"}
    neg = {c["case_id"] for c in accepted if c["case_type"] == "negative"}
    report = {
        "source": str(args.source),
        "spec_version": "V1.0",
        "parsed": len(cases), "accepted": len(accepted),
        "rejected": len(rejected), "duplicates": len(duplicates),
        "rejected_items": rejected, "duplicate_items": duplicates,
        "by_case_type": dict(sorted(Counter(c["case_type"] for c in accepted).items())),
        "by_stage": dict(sorted(Counter(c["research_stage"] for c in accepted).items())),
        "by_difficulty": dict(sorted(Counter(c["difficulty"] for c in accepted).items())),
        "simulated_only": all(c["source"] in ("SIMULATED", "SIMULATED_CONVERTED") for c in accepted),
        "quality_gate": {
            "all_required_fields_present": not rejected,
            "no_duplicate_cases": not duplicates,
            "all_12_positive_cases": POSITIVE_IDS.issubset(pos),
            "all_12_negative_cases": NEGATIVE_IDS.issubset(neg),
            "all_behaviors_present": all(
                all(b in c["expected_it_behavior"] for b in BEHAVIORS)
                for c in accepted if c["case_type"] == "positive"),
            "all_skills_declared": all(
                set(c["skill_responses"]) == set(SKILLS)
                for c in accepted if c["case_type"] == "positive"),
            "simulated_tagged": all(c["source"] in ("SIMULATED", "SIMULATED_CONVERTED") for c in accepted),
        },
    }
    (args.out_dir / "validation_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"parsed": len(cases), "accepted": len(accepted),
                      "rejected": len(rejected), "duplicates": len(duplicates)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
