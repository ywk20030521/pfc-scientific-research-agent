#!/usr/bin/env python3
"""Modelling-readiness checklist: 'ask slow, model fast'.

Every topic here was promoted from a real rebuild during the two-bench slope
task (four failed attempts). The gate requires these to be *asked and
confirmed* BEFORE the modelling stage, so scientific/design contradictions are
resolved in conversation rather than discovered after days of simulation.

Design principle:
  - P1 topics guard SCIENTIFIC consistency (question / falsifier / channels).
  - P2 topics guard TECHNICAL feasibility (generation / contact / scale).
  - RE then does per-item professional consistency confirmation (task 6).

The gate matches each required topic as a substring of a CONFIRMED decision
topic, so a user answer phrased naturally still satisfies it. Keeping this
list in ONE module means stop_guard and every host variant share one truth.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
def _load_gates() -> dict:
    return json.loads(
        (ROOT / "hooks" / "decision_gates.json").read_text(encoding="utf-8")
    )

# topic key -> (match token(s), why it matters / failure it prevents)
_GATES = _load_gates()
P1_READINESS: dict[str, tuple[tuple[str, ...], str]] = {
    key: (tuple(spec["match_any"]), str(spec["why"]))
    for key, spec in (_GATES.get("readiness") or {}).get("P1", {}).items()
}

P2_READINESS: dict[str, tuple[tuple[str, ...], str]] = {
    key: (tuple(spec["match_any"]), str(spec["why"]))
    for key, spec in (_GATES.get("readiness") or {}).get("P2", {}).items()
}

STAGE_READINESS = {"P1": P1_READINESS, "P2": P2_READINESS}
STATE_TOPICS = {
    key: [str(item) for item in value]
    for key, value in (_GATES.get("canonical_state_topics") or {}).items()
}


def required_tokens(stage: str) -> list[tuple[str, tuple[str, ...]]]:
    """Return (key, match_tokens) for a stage's readiness checklist."""
    return [(key, meta[0]) for key, meta in STAGE_READINESS.get(stage, {}).items()]


def missing_topics(stage: str, confirmed_topics: list[str]) -> list[str]:
    """Topics whose match tokens appear in no confirmed decision topic."""
    missing: list[str] = []
    for key, tokens in required_tokens(stage):
        if not any(t in ct for t in tokens for ct in confirmed_topics):
            missing.append(key)
    return missing


def checklist(stage: str) -> list[dict[str, str]]:
    """Full checklist with rationale, for RE per-item confirmation and display."""
    return [
        {"stage": stage, "topic": key, "match_any": list(meta[0]), "why": meta[1]}
        for key, meta in STAGE_READINESS.get(stage, {}).items()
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
            "checkpoint": item["why"],
            "verdict": "PENDING",          # RE fills: PASS / CONFLICT / NOT_CAPTURED / NOT_VERIFIED
            "explanation": "",             # RE fills: why, and if CONFLICT, what contradicts what
            "verification": "NOT_VERIFIED",  # honest status; never launder to PASS without evidence
        })
    return slots
