#!/usr/bin/env python3
"""Rewrite hooks.json so the plugin's mandatory hooks fire on a target host.

Problem
-------
The hook *protocol* (SessionStart / UserPromptSubmit / Stop with block/reason)
is portable across most modern coding agents. What is NOT portable is the
environment variable each host injects for the plugin directory:

    WorkBuddy / CodeBuddy   ${CODEBUDDY_PLUGIN_ROOT}
    Claude Code             ${CLAUDE_PLUGIN_ROOT}
    Codex                   ${CODEX_PLUGIN_ROOT}   (host-dependent; see notes)
    others                  a literal absolute path

The hook scripts themselves are already host-agnostic (they import _host.py,
which discovers the workflow state at runtime). This tool only rewrites the
command prefix in hooks.json, which is the single remaining host-specific bit.

Usage
-----
    python hooks/adapt_host.py --show
    python hooks/adapt_host.py --host claude
    python hooks/adapt_host.py --host codex
    python hooks/adapt_host.py --host workbuddy
    python hooks/adapt_host.py --var '${MY_PLUGIN_ROOT}'
    python hooks/adapt_host.py --path 'C:/path/to/installed/plugin'

It preserves the three mandatory events and their semantics; it never changes
which hooks are registered, only how the hook commands locate the scripts.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

HOOKS_JSON = Path(__file__).resolve().parent / "hooks.json"

VAR_BY_HOST = {
    "workbuddy": "${CODEBUDDY_PLUGIN_ROOT}",
    "codebuddy": "${CODEBUDDY_PLUGIN_ROOT}",
    "claude": "${CLAUDE_PLUGIN_ROOT}",
    "codex": "${PLUGIN_ROOT}",  # Codex native; it also sets CLAUDE_PLUGIN_ROOT for compatibility
}

# Matches the leading token of any hook command: python "<ROOT>/hooks/<script>.py"
_COMMAND_RE = re.compile(r'^(python\s+")[^"]*(/hooks/[^"]+\.py")$')


def display_commands() -> list[str]:
    data = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    out: list[str] = []
    for event, groups in data.get("hooks", {}).items():
        for group in groups or []:
            for hook in group.get("hooks", []):
                out.append(f"{event}: {hook.get('command', '')}")
    return out


def rewrite(new_root: str) -> int:
    data = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    changed = 0
    for events in data.get("hooks", {}).values():
        for group in events or []:
            for hook in group.get("hooks", []):
                command = str(hook.get("command", ""))
                match = _COMMAND_RE.match(command)
                if not match:
                    continue
                hook["command"] = match.group(1) + new_root + match.group(2)
                changed += 1
    HOOKS_JSON.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description="Retarget PFC hook commands to a host.")
    parser.add_argument("--host", choices=sorted(VAR_BY_HOST))
    parser.add_argument("--var", help="Explicit root token, e.g. ${MY_PLUGIN_ROOT}")
    parser.add_argument("--path", help="Literal absolute plugin path (least portable)")
    parser.add_argument("--show", action="store_true", help="Print current commands only")
    args = parser.parse_args()

    if args.show or not (args.host or args.var or args.path):
        print(json.dumps(display_commands(), ensure_ascii=False, indent=2))
        return 0

    root = args.var or (args.path.rstrip("/\\") if args.path else VAR_BY_HOST[args.host])
    changed = rewrite(root)
    print(json.dumps({
        "status": "PASS",
        "root_token": root,
        "commands_rewritten": changed,
        "note": "Mandatory events unchanged; only command paths retargeted.",
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
