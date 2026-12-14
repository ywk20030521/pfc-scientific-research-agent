#!/usr/bin/env python3
"""Gemini AfterAgent wrapper for the PFC stop gate.

Hardcoded to Gemini CLI's protocol:
  - `decision: "deny"` + `reason` forces a retry and feeds reason back as a new prompt
  - `stop_hook_active` prevents infinite retry loops (Gemini convention)

The gate decision is imported from canonical stop_guard.compute_block() so the
workflow logic is identical to every other host.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOOKS))
import stop_guard  # noqa: E402


def main() -> int:
    try:
        hook_input = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        hook_input = {}
    question = stop_guard.block_for_hook(hook_input)

    if question is None:
        print(json.dumps({"decision": "allow"}))
        return 0

    # Gemini's loop guard: if this is already a retry turn, do not force again.
    if hook_input.get("stop_hook_active"):
        print(json.dumps({"decision": "allow"}))
        return 0

    print(json.dumps({
        "decision": "deny",
        "reason": question,
        "systemMessage": question,
    }, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
