#!/usr/bin/env python3
"""Modelling-readiness checklist: 'ask slow, model fast'.

Every topic here was promoted from a real rebuild during the two-bench slope
task (four failed attempts). The gate distinguishes:

  - ``mandatory``: always asked and confirmed before the stage can close.
    These are the irreversible or cross-cutting decisions (material object,
    scientific question, experiment type, engine dimension, validation
    baseline). P1 *asks* for PFC2D/PFC3D, but this module only checks that the
    topic was confirmed; the unique-dimension content check belongs to the P3
    launch-path gate, which parses the confirmed P3.HL启动路径 answer.
  - ``conditional``: asked only when the confirmed research context makes the
    topic applicable (calibration, bonded contact, quasi-static loading, ...).
    The user may answer ``NOT_APPLICABLE`` with a reason; that closes the item
    without inventing a value.
  - ``advisory``: never blocks a stage; surface it only when it changes the
    next action.

Design principle:
  - P1 topics guard SCIENTIFIC consistency (question / falsifier / channels).
  - P2 topics guard TECHNICAL feasibility (generation / contact / scale).
  - RE then does per-item professional consistency confirmation (task 6).

The gate matches each required topic as a substring of a CONFIRMED decision
topic, so a user answer phrased naturally still satisfies it. Conditions are
evaluated against the confirmed topic AND its user response content, so a
calibration decision makes calibration-specific questions applicable without
hard-coding a questionnaire. Keeping this list in ONE module means stop_guard,
session_start and every host variant share one truth.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_gates(root: str | Path | None = None) -> dict:
    # Keep the existing policy file location for installed host adapters.
    path = Path(root or ROOT) / "hooks" / "decision_gates.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("DECISION_GATES_INVALID")
    return value


_GATES = load_gates()
POLICY = dict(_GATES.get("question_policy") or {})
MAX_RELATED_QUESTIONS = int(
    POLICY.get("max_related_questions_per_panel") or 3
)
MANDATORY_EVENTS = {
    str(key): dict(value)
    for key, value in (_GATES.get("mandatory_events") or {}).items()
    if isinstance(value, dict)
}

# Full topic specification: match tokens, rationale, mode, priority, group,
# and the optional required_when condition.
TOPIC_SPECS: dict[str, dict[str, dict]] = {
    str(stage): {
        str(key): dict(spec)
        for key, spec in (entries or {}).items()
        if isinstance(spec, dict)
    }
    for stage, entries in (_GATES.get("readiness") or {}).items()
}

# Backward-compatible view used by older callers/tests.
P1_READINESS: dict[str, tuple[tuple[str, ...], str]] = {
    key: (tuple(spec.get("match_any") or []), str(spec.get("why") or ""))
    for key, spec in TOPIC_SPECS.get("P1", {}).items()
}
P2_READINESS: dict[str, tuple[tuple[str, ...], str]] = {
    key: (tuple(spec.get("match_any") or []), str(spec.get("why") or ""))
    for key, spec in TOPIC_SPECS.get("P2", {}).items()
}
STAGE_READINESS = {"P1": P1_READINESS, "P2": P2_READINESS}
STATE_TOPICS = {
    str(key): [str(item) for item in value]
    for key, value in (_GATES.get("canonical_state_topics") or {}).items()
}

_NOT_APPLICABLE_MARKERS = (
    "not_applicable",
    "not applicable",
    "n/a",
    "不适用",
    "不涉及",
)


def required_tokens(stage: str) -> list[tuple[str, tuple[str, ...]]]:
    """Return (key, match_tokens) for a stage's readiness checklist."""
    return [
        (key, tuple(spec.get("match_any") or []))
        for key, spec in TOPIC_SPECS.get(stage, {}).items()
    ]


def topic_specs(stage: str) -> dict[str, dict]:
    """Return the full specification for every topic in a stage."""
    return dict(TOPIC_SPECS.get(stage, {}))


def _priority(spec: dict, fallback: int = 999) -> int:
    try:
        return int(spec.get("priority") or fallback)
    except (TypeError, ValueError):
        return fallback


def _ordered(stage: str, keys: list[str]) -> list[str]:
    specs = TOPIC_SPECS.get(stage, {})
    return sorted(
        keys,
        key=lambda key: (
            _priority(specs.get(key, {})),
            list(specs).index(key) if key in specs else 999,
        ),
    )


def _records(
    confirmed_topics: list[str] | set[str] | None = None,
    decisions: list[dict] | None = None,
) -> list[dict]:
    """Normalise either a topic list or full ledger decisions to records.

    A record keeps the decision topic separate from its user_response content:
    coverage is judged on the topic, while conditional applicability may use
    both the topic and the content.
    """
    if decisions:
        records: list[dict] = []
        for item in decisions:
            if not isinstance(item, dict):
                continue
            status = item.get("status")
            if status is not None and str(status) != "CONFIRMED":
                continue
            if "user_response" in item:
                response = item.get("user_response")
                if isinstance(response, dict):
                    content = str(response.get("content") or "")
                else:
                    content = str(response or "")
            else:
                # Already-normalised {topic, content} record.
                content = str(item.get("content") or "")
            records.append({
                "topic": str(item.get("topic") or ""),
                "content": content,
            })
        return records
    return [
        {"topic": str(topic), "content": ""}
        for topic in (confirmed_topics or [])
    ]


def _record_matches(spec: dict, record: dict) -> bool:
    topic = str(record.get("topic") or "").lower()
    tokens = [str(token).lower() for token in spec.get("match_any") or []]
    return any(token in topic for token in tokens)


def _is_not_applicable(record: dict) -> bool:
    content = str(record.get("content") or "").strip().lower()
    if not content:
        return False
    return any(marker in content for marker in _NOT_APPLICABLE_MARKERS)


def _condition_met(spec: dict, records: list[dict]) -> bool:
    """Evaluate a conditional topic against confirmed topics + answers.

    ``required_when`` is a small declarative condition:
      - ``any_match``: at least one token appears in the confirmed text;
      - ``all_match``: every token appears;
      - ``not_any_match``: none of the tokens appears.
    A conditional topic without ``required_when`` is always required.
    """
    condition = spec.get("required_when")
    if not isinstance(condition, dict) or not condition:
        return True
    text = " ".join(
        "%s %s" % (record.get("topic") or "", record.get("content") or "")
        for record in records
    ).lower()

    def _tokens(name: str) -> list[str]:
        return [
            str(token).lower()
            for token in condition.get(name) or []
            if str(token)
        ]

    any_match = _tokens("any_match")
    all_match = _tokens("all_match")
    not_any_match = _tokens("not_any_match")
    if any_match and not any(token in text for token in any_match):
        return False
    if all_match and not all(token in text for token in all_match):
        return False
    if not_any_match and any(token in text for token in not_any_match):
        return False
    return True


def next_question_group(
    stage: str,
    missing_keys: list[str],
    *,
    limit: int | None = None,
) -> list[str]:
    """Return at most ``limit`` related missing topics for one panel.

    Topics are grouped by their declared ``group`` so a panel never mixes
    unrelated scientific decisions. Mandatory topics are ordered ahead of
    conditional topics by their numeric priority.
    """
    specs = TOPIC_SPECS.get(stage, {})
    groups: dict[str, list[str]] = {}
    for key in missing_keys:
        if key not in specs:
            continue
        group = str(specs[key].get("group") or key)
        groups.setdefault(group, []).append(key)
    if not groups:
        return []

    def group_priority(item: tuple[str, list[str]]) -> int:
        _, keys = item
        return min(_priority(specs[key]) for key in keys)

    _, keys = min(groups.items(), key=group_priority)
    cap = max(1, int(limit or MAX_RELATED_QUESTIONS))
    return _ordered(stage, keys)[:cap]


def evaluate(
    stage: str,
    confirmed_topics: list[str] | set[str] | None = None,
    *,
    decisions: list[dict] | None = None,
) -> dict:
    """Evaluate a stage's mandatory, conditional and advisory decisions.

    ``decisions`` is the preferred input because it lets conditional topics
    see the real user_response content. ``confirmed_topics`` remains supported
    for callers that only have the topic list.
    """
    specs = TOPIC_SPECS.get(stage, {})
    records = _records(confirmed_topics, decisions)
    mandatory_missing: list[str] = []
    conditional_missing: list[str] = []
    advisory: list[str] = []
    skipped_conditional: list[str] = []
    not_applicable: list[str] = []
    invalid_not_applicable: list[str] = []
    confirmed: list[str] = []

    for key, spec in specs.items():
        mode = str(spec.get("mode") or "mandatory").lower()
        match = next(
            (record for record in records if _record_matches(spec, record)),
            None,
        )
        if match is not None:
            if _is_not_applicable(match):
                not_applicable.append(key)
                if mode == "mandatory":
                    # "N/A" is not a scientific answer for a mandatory topic.
                    invalid_not_applicable.append(key)
                    mandatory_missing.append(key)
                else:
                    confirmed.append(key)
                continue
            confirmed.append(key)
            continue

        if mode == "advisory":
            advisory.append(key)
            continue
        if mode == "conditional" and not _condition_met(spec, records):
            skipped_conditional.append(key)
            continue
        if mode == "mandatory":
            mandatory_missing.append(key)
        else:
            conditional_missing.append(key)

    mandatory_missing = _ordered(stage, mandatory_missing)
    conditional_missing = _ordered(stage, conditional_missing)
    required = mandatory_missing + conditional_missing
    return {
        "stage": stage,
        "required": required,
        "mandatory_missing": mandatory_missing,
        "conditional_missing": conditional_missing,
        "advisory": _ordered(stage, advisory),
        "skipped_conditional": _ordered(stage, skipped_conditional),
        "not_applicable": _ordered(stage, not_applicable),
        "invalid_not_applicable": _ordered(stage, invalid_not_applicable),
        "confirmed": _ordered(stage, confirmed),
        "next_question_group": next_question_group(stage, required),
        "max_related_questions": MAX_RELATED_QUESTIONS,
        "policy": dict(POLICY),
    }


def missing_topics(stage: str, confirmed_topics: list[str]) -> list[str]:
    """Backward-compatible: required topics whose condition currently holds."""
    return evaluate(stage, confirmed_topics)["required"]


def checklist(stage: str) -> list[dict]:
    """Full checklist with rationale, for RE per-item confirmation and display."""
    return [
        {
            "stage": stage,
            "topic": key,
            "match_any": list(spec.get("match_any") or []),
            "why": str(spec.get("why") or ""),
            "mode": str(spec.get("mode") or "mandatory"),
            "priority": _priority(spec),
            "group": str(spec.get("group") or key),
            "required_when": dict(spec.get("required_when") or {}),
        }
        for key, spec in TOPIC_SPECS.get(stage, {}).items()
    ]


def re_confirmation_slots(stage: str) -> list[dict[str, str]]:
    """Build the per-item confirmation slots RE must fill before P1/P2 closes.

    Each slot is a *structure waiting for a real RE judgment*, NOT a fabricated
    PASS. RE (whose M1-M6 modules are NOT_IMPLEMENTED at the time of writing)
    must fill verdict/explanation from its professional review and mark the
    verification status honestly. IT must not pre-fill these.
    """
    slots = []
    for item in checklist(stage):
        slots.append({
            "topic": item["topic"],
            "mode": item["mode"],
            "checkpoint": item["why"],
            "verdict": "PENDING",          # RE fills: PASS / CONFLICT / NOT_CAPTURED / NOT_VERIFIED
            "explanation": "",             # RE fills: why, and if CONFLICT, what contradicts what
            "verification": "NOT_VERIFIED",  # honest status; never launder to PASS without evidence
        })
    return slots
