#!/usr/bin/env python3
"""Materialize a self-contained, host-OFFICIAL install tree for one command install.

Each agent host has a different native plugin/hook layout. This adapter takes
the built Agent Plugins 1.0 package (dist/pfc-expert-plugin) and emits a
self-contained tree that the host loads natively — no reliance on where the
source repo was cloned.

Official targets per host
-------------------------
  codex      : plugin manager install; root plugin.json declares hooks; hooks/hooks.json
  claude     : .claude-plugin/plugin.json + hooks/hooks.json (${CLAUDE_PLUGIN_ROOT})
  workbuddy  : .workbuddy-plugin/plugin.json + hooks/hooks.json (${CODEBUDDY_PLUGIN_ROOT})
  zcode      : hooks/hooks.json with absolute plugin root (host has no root variable)
  cursor     : project .cursor/hooks.json (version:1, camelCase, flat commands),
               hook scripts in .cursor/hooks/, paths relative to project root
               (Cursor runs project hooks from the project root; CURSOR_PROJECT_DIR)
  gemini     : project .gemini/settings.json (native lifecycle events), hook
               scripts in .gemini/hooks/, commands use $GEMINI_PROJECT_DIR
  kimi/trae/deepseek-harness : project AGENTS.md rules layer (soft gate)

Portability rule: project-scoped hosts (cursor/gemini/rules) copy the plugin's
hooks + skills into the project so the install tree is self-contained. Commands
never reference the source clone.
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
PROJECT_SCOPED = {"cursor", "gemini", "kimi", "trae", "deepseek-harness"}

# Claude-style events -> Cursor native camelCase events.
CURSOR_EVENT_MAP = {
    "SessionStart": "sessionStart",
    "UserPromptSubmit": "beforeSubmitPrompt",
    "Stop": "stop",
}
# Claude-style hook script name -> shipped script file.
EVENT_SCRIPT = {
    "SessionStart": "session_start.py",
    "UserPromptSubmit": "prompt_gate.py",
    "Stop": "stop_guard.py",
}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def commands_from_variant(variant: dict) -> list[dict]:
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


def copy_hook_scripts(source_hooks: Path, dest_hooks: Path) -> None:
    """Copy the full hook runtime (scripts + gemini adapters + variants)."""
    dest_hooks.mkdir(parents=True, exist_ok=True)
    for item in source_hooks.iterdir():
        if item.is_file() and item.suffix in {".py", ".json", ".md"}:
            shutil.copy2(item, dest_hooks / item.name)
        elif item.is_dir() and item.name in {"gemini", "variants"}:
            shutil.copytree(item, dest_hooks / item.name, dirs_exist_ok=True)


def build_cursor_hooks(variant_path: Path) -> dict:
    """Cursor native schema: version 1, camelCase events, relative project paths."""
    variant = load_json(variant_path)
    hooks: dict[str, list[dict]] = {}
    for item in commands_from_variant(variant):
        cursor_event = CURSOR_EVENT_MAP.get(item["event"])
        if not cursor_event:
            continue
        # Extract script filename from the variant command so the mapping
        # always matches the shipped script.
        command = item["command"]
        marker = "/hooks/"
        script = command.split(marker, 1)[1].replace('"', "").strip() if marker in command else EVENT_SCRIPT.get(item["event"], "")
        # Project hook cwd is the project root; scripts live in .cursor/hooks/.
        hooks.setdefault(cursor_event, []).append({
            "command": 'python ".cursor/hooks/%s"' % script
        })
    return {"version": 1, "hooks": hooks}


def build_gemini_settings(variant_path: Path) -> dict:
    """Gemini native schema: use $GEMINI_PROJECT_DIR for project-local scripts.

    Extract the script filename from each variant command (e.g.
    '<ABS_PLUGIN_ROOT>/hooks/gemini/before_agent.py') so the mapping always
    matches the shipped adapter, regardless of event naming.
    """
    variant = load_json(variant_path)
    for _event, groups in variant.get("hooks", {}).items():
        for group in groups:
            for hook in group.get("hooks", []):
                command = hook.get("command", "")
                marker = "/hooks/"
                script = command.split(marker, 1)[1].replace('"', "").strip() if marker in command else ""
                if script:
                    hook["command"] = 'python "$GEMINI_PROJECT_DIR/.gemini/hooks/%s"' % script
                # Clear the description's stale materialization note.
                if "description" in hook:
                    hook["description"] = "PFC workflow hook (project-local)"
    if "description" in variant:
        variant["description"] = "PFC mandatory workflow hooks — Gemini CLI, project-local scripts."
    return variant


def install(source_pkg: Path, output: Path, host: str, plugin_root: str) -> dict:
    if host not in HOSTS:
        raise SystemExit("Unsupported host: %s" % host)
    if not source_pkg.is_dir():
        raise SystemExit("Built package not found: %s" % source_pkg)

    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)

    # Full package is the base tree for plugin-manager hosts.
    shutil.copytree(source_pkg, output, dirs_exist_ok=True)

    variant_dir = source_pkg / "hooks" / "variants"
    root = plugin_root.replace("\\", "/") if plugin_root else str(output.resolve()).replace("\\", "/")

    if host == "codex":
        shutil.copyfile(variant_dir / "codex.hooks.json", output / "hooks" / "hooks.json")
        detail = "codex: root plugin.json hooks + hooks/hooks.json (${PLUGIN_ROOT})"

    elif host == "claude":
        manifest = load_json(output / "plugin.json")
        write_json(output / ".claude-plugin" / "plugin.json", manifest)
        shutil.copyfile(variant_dir / "claude.hooks.json", output / "hooks" / "hooks.json")
        detail = "claude: .claude-plugin/plugin.json + hooks/hooks.json (${CLAUDE_PLUGIN_ROOT})"

    elif host == "workbuddy":
        manifest = load_json(output / "plugin.json")
        write_json(output / ".workbuddy-plugin" / "plugin.json", manifest)
        shutil.copyfile(variant_dir / "workbuddy.hooks.json", output / "hooks" / "hooks.json")
        detail = "workbuddy: .workbuddy-plugin/plugin.json + hooks/hooks.json"

    elif host == "zcode":
        raw = json.dumps(load_json(variant_dir / "zcode.hooks.json"), ensure_ascii=False)
        write_json(output / "hooks" / "hooks.json", json.loads(raw.replace("<ABS_PLUGIN_ROOT>", root)))
        detail = "zcode: hooks/hooks.json with absolute plugin root"

    elif host == "cursor":
        # Self-contained Cursor project bundle: scripts + native hooks config.
        cursor_hooks = output / ".cursor"
        copy_hook_scripts(source_pkg / "hooks", cursor_hooks / "hooks")
        write_json(cursor_hooks / "hooks.json", build_cursor_hooks(variant_dir / "cursor.hooks.json"))
        detail = "cursor: .cursor/hooks.json + .cursor/hooks/ (project-relative, portable)"

    elif host == "gemini":
        gemini_root = output / ".gemini"
        copy_hook_scripts(source_pkg / "hooks", gemini_root / "hooks")
        write_json(gemini_root / "settings.json", build_gemini_settings(variant_dir / "gemini.settings.json"))
        detail = "gemini: .gemini/settings.json + .gemini/hooks/ ($GEMINI_PROJECT_DIR, portable)"

    else:  # kimi / trae / deepseek-harness — rules layer
        shutil.copyfile(variant_dir / ("%s.rules.md" % host), output / "AGENTS.md")
        detail = "%s: AGENTS.md rules layer (soft gate)" % host

    return {
        "status": "PASS",
        "host": host,
        "output": str(output),
        "plugin_root": plugin_root,
        "detail": detail,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Materialize a self-contained host-official install tree.")
    parser.add_argument("--host", required=True, choices=HOSTS)
    parser.add_argument("--source", required=True, help="Built package dir")
    parser.add_argument("--output", required=True, help="Output install tree")
    parser.add_argument("--plugin-root", default="", help="Absolute plugin root (zcode)")
    args = parser.parse_args()
    print(json.dumps(install(Path(args.source), Path(args.output), args.host, args.plugin_root),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
