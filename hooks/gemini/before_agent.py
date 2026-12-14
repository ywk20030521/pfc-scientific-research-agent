#!/usr/bin/env python3
"""Gemini BeforeAgent wrapper for the PFC prompt gate.

Hardcoded to Gemini CLI's protocol:
  - input key: `prompt` (not `user_prompt`)
  - output: `hookSpecificOutput.additionalContext` with hookEventName BeforeAgent

The gating decision itself is imported from the canonical prompt_gate.py so all
hosts share one source of truth. No decision is fabricated here.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOOKS))
import prompt_gate  # noqa: E402


def main() -> int:
    try:
        hook_input = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        hook_input = {}
    prompt = prompt_gate.classify_prompt(hook_input)
    if prompt is None:
        print(json.dumps({}))
        return 0
    msg = prompt_gate.build_gate_message(prompt)
    if msg is None:
        print(json.dumps({}))
        return 0
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "BeforeAgent",
            "additionalContext": msg,
        },
        "systemMessage": msg,
    }, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
