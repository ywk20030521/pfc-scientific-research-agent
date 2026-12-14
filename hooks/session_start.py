#!/usr/bin/env python3
"""SessionStart hook: record that the hook ran, without igniting PFC work.

SessionStart payloads carry no user prompt, so they cannot know whether the
conversation is about PFC. Igniting the PFC workflow here pulled unrelated
questions into P1 questioning. PFC instructions are now injected by
prompt_gate.py only after the user prompt is classified as PFC-scoped.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import _host  # noqa: E402  host-agnostic path discovery


def build_context(workflow_directory: Path | None = None) -> str:
    """Content-blind session start must not inject PFC workflow instructions."""
    return ""


def main() -> int:
    # Execution marker: proves the host actually ran this SessionStart hook.
    directory = _host.workflow_dir()
    marker = _host.marker("hook_fired.txt", directory=directory)
    try:
        marker.write_text("fired\n", encoding="utf-8")
    except OSError:
        pass
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": build_context(directory),
        }
    }
    print(json.dumps(payload, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
