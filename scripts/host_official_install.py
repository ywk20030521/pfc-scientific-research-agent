#!/usr/bin/env python3
"""Materialize host-official plugin layouts for one-command install.

The plugin ships one Agent Plugins 1.0 manifest (root plugin.json, used by
Codex) and a WorkBuddy manifest. Each agent host has its own official layout:

  codex      : plugin root hooks/hooks.json + extensions.com.openai.hooks
  claude     : .claude-plugin/plugin.json + hooks/hooks.json (CLAUDE_PLUGIN_ROOT)
  cursor     : .cursor/hooks.json (version:1, camelCase events, flat commands)
  gemini     : .gemini/settings.json (SessionStart/BeforeAgent/AfterAgent)
  zcode      : plugin root hooks/hooks.json with absolute plugin-root paths
  workbuddy  : .workbuddy-plugin/plugin.json + hooks/hooks.json
  kimi/trae/deepseek-harness : AGENTS.md rules layer (soft gate)

This script takes the built package (dist/pfc-expert-plugin) and writes a
host-official install tree to an output directory. It never touches the user's
global agent config; the caller copies the produced tree into the host's
official location (or uses the host's plugin manager).
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

HOSTS = (
    "codex", "claude", "cursor", "gemini", "zcode", "workbuddy",
    "kimi", "trae", "deepseek-harness",
)

# Claude-compatible variants use nested {hooks:[{type,command,...}]} groups and
# PascalCase events. Cursor's native schema is version:1 + camelCase events +
# flat command entries. Map the three events we ship.
CURSOR_EVENT_MAP = {
    "SessionStart": "sessionStart",
    "UserPromptSubmit": "beforeSubmitPrompt",
    "Stop": "stop",
}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def commands_from_variant(variant: dict) -> list[dict]:
    """Flatten a Claude-style variant into [{event, command, timeout, matcher}]."""
    out = []
    for event, groups in variant.get("hooks", {}).items():
        for group in groups:
            matcher = group.get("matcher", "")
            for hook in group.get("hooks", []):
                if hook.get("type") != "command":
                    continue
                out.append({
                    "event": event,
                    "command": hook.get("command", ""),
                    "timeout": hook.get("timeout", 15),
                    "matcher": matcher,
                })
    return out


def materialize_command(command: str, plugin_root: str) -> str:
    return command.replace("${PLUGIN_ROOT}", plugin_root).replace(
        "${CLAUDE_PLUGIN_ROOT}", plugin_root
    ).replace("${CODEBUDDY_PLUGIN_ROOT}", plugin_root)


def build_cursor_hooks(variant_path: Path, plugin_root: str) -> dict:
    variant = load_json(variant_path)
    hooks: dict[str, list[dict]] = {}
    for item in commands_from_variant(variant):
        cursor_event = CURSOR_EVENT_MAP.get(item["event"])
        if not cursor_event:
            continue
        entry: dict = {"command": materialize_command(item["command"], plugin_root)}
        # Cursor matcher only applies to tool events; lifecycle events ignore it.
        if item["matcher"] and cursor_event not in ("sessionStart", "beforeSubmitPrompt", "stop"):
            entry["matcher"] = item["matcher"]
        hooks.setdefault(cursor_event, []).append(entry)
    return {"version": 1, "hooks": hooks}


def build_gemini_settings(variant_path: Path, plugin_root: str) -> dict:
    """Gemini uses the Claude-style nested schema; materialize absolute paths."""
    variant = load_json(variant_path)
    raw = json.dumps(variant, ensure_ascii=False).replace("<ABS_PLUGIN_ROOT>", plugin_root.replace("\\", "/"))
    return json.loads(raw)


def install(source_pkg: Path, output: Path, host: str, plugin_root: str) -> dict:
    if host not in HOSTS:
        raise SystemExit("Unsupported host: %s" % host)
    if not source_pkg.is_dir():
        raise SystemExit("Built package not found: %s" % source_pkg)

    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)

    # Copy the built package as the base install tree.
    shutil.copytree(source_pkg, output, dirs_exist_ok=True)

    variant_dir = source_pkg / "hooks" / "variants"
    root = plugin_root or str(output.resolve()).replace("\\", "/")

    if host == "codex":
        # Official: root plugin.json already declares extensions.com.openai.hooks;
        # hooks/hooks.json is the Codex variant shipped by build_package.py.
        shutil.copyfile(variant_dir / "codex.hooks.json", output / "hooks" / "hooks.json")
        detail = "codex: hooks/hooks.json + extensions.com.openai.hooks"

    elif host == "claude":
        # Official: .claude-plugin/plugin.json manifest (copy of Agent Plugins 1.0
        # manifest) + hooks/hooks.json using CLAUDE_PLUGIN_ROOT.
        manifest = load_json(output / "plugin.json")
        write_json(output / ".claude-plugin" / "plugin.json", manifest)
        shutil.copyfile(variant_dir / "claude.hooks.json", output / "hooks" / "hooks.json")
        detail = "claude: .claude-plugin/plugin.json + hooks/hooks.json"

    elif host == "workbuddy":
        manifest = load_json(output / "plugin.json")
        write_json(output / ".workbuddy-plugin" / "plugin.json", manifest)
        shutil.copyfile(variant_dir / "workbuddy.hooks.json", output / "hooks" / "hooks.json")
        detail = "workbuddy: .workbuddy-plugin/plugin.json + hooks/hooks.json"

    elif host == "zcode":
        variant = load_json(variant_dir / "zcode.hooks.json")
        raw = json.dumps(variant, ensure_ascii=False)
        raw = raw.replace("<ABS_PLUGIN_ROOT>", root.replace("\\", "/"))
        write_json(output / "hooks" / "hooks.json", json.loads(raw))
        detail = "zcode: hooks/hooks.json with absolute plugin root"

    elif host == "cursor":
        # Native Cursor project hooks: .cursor/hooks.json, version:1, camelCase.
        write_json(output / ".cursor" / "hooks.json", build_cursor_hooks(variant_dir / "cursor.hooks.json", root))
        detail = "cursor: .cursor/hooks.json (native schema)"

    elif host == "gemini":
        # Native Gemini settings: .gemini/settings.json with lifecycle events.
        write_json(output / ".gemini" / "settings.json", build_gemini_settings(variant_dir / "gemini.settings.json", root))
        detail = "gemini: .gemini/settings.json (native schema, absolute paths)"

    elif host in {"kimi", "trae", "deepseek-harness"}:
        # Rules layer: AGENTS.md at the project root.
        shutil.copyfile(variant_dir / ("%s.rules.md" % host), output / "AGENTS.md")
        detail = "%s: AGENTS.md rules layer" % host

    return {
        "status": "PASS",
        "host": host,
        "source_package": str(source_pkg),
        "output": str(output),
        "plugin_root": plugin_root,
        "detail": detail,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Materialize host-official plugin layout.")
    parser.add_argument("--host", required=True, choices=HOSTS)
    parser.add_argument("--source", required=True, help="Built package dir (dist/pfc-expert-plugin)")
    parser.add_argument("--output", required=True, help="Output install tree")
    parser.add_argument("--plugin-root", default="", help="Absolute plugin root for materialized paths")
    args = parser.parse_args()
    print(json.dumps(install(Path(args.source), Path(args.output), args.host, args.plugin_root),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
