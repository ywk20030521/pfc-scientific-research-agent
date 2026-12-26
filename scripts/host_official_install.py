#!/usr/bin/env python3
"""Materialize a self-contained, host-OFFICIAL install tree for one command install.

Each agent host has a different native plugin/hook layout. This adapter takes
the built Agent Plugins 1.0 package (dist/pfc-expert-plugin) and emits a
self-contained tree that the host loads natively — no reliance on where the
source repo was cloned.

Official targets per host
-------------------------
  codex      : plugin manager install; root plugin.json declares hooks; hooks/hooks.json
  claude     : .claude-plugin/plugin.json + absolute verified hooks/hooks.json
  workbuddy  : .workbuddy-plugin/plugin.json + absolute verified hooks/hooks.json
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
import sys
from pathlib import Path

HOSTS = (
    "codex", "claude", "cursor", "gemini", "zcode", "workbuddy",
    "kimi", "trae", "deepseek-harness",
)
PROJECT_SCOPED = {"cursor", "gemini", "kimi", "trae", "deepseek-harness"}

def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def copy_hook_scripts(source_hooks: Path, dest_hooks: Path) -> None:
    """Copy the full hook runtime (scripts + gemini adapters + variants)."""
    dest_hooks.mkdir(parents=True, exist_ok=True)
    for item in source_hooks.iterdir():
        if item.is_file() and item.suffix in {".py", ".json", ".md"}:
            shutil.copy2(item, dest_hooks / item.name)
        elif item.is_dir() and item.name in {"gemini", "variants"}:
            shutil.copytree(item, dest_hooks / item.name, dirs_exist_ok=True)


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

    # The manifest and config generator are the only hook source of truth.
    sys.path.insert(0, str(source_pkg / "hooks"))
    sys.path.insert(0, str(source_pkg / "scripts"))
    import hook_config  # type: ignore  # noqa: PLC0415
    import hook_preflight  # type: ignore  # noqa: PLC0415
    import mcp_config  # type: ignore  # noqa: PLC0415

    hook_binding: dict[str, str] | None = None

    if host == "codex":
        detail = "codex: root plugin.json + absolute verified hook binding"

    elif host == "claude":
        manifest = load_json(output / "plugin.json")
        write_json(output / ".claude-plugin" / "plugin.json", manifest)
        write_json(output / ".claude-plugin" / "marketplace.json", {
            "$schema": "https://anthropic.com/claude-code/marketplace.schema.json",
            "name": "pfc-local",
            "description": "Local PFC scientific research plugin",
            "owner": {
                "name": (manifest.get("author") or {}).get("name")
                or "PFC Scientific Research Agent",
            },
            "plugins": [{
                "name": manifest["name"],
                "source": "./",
                "category": "science",
                "description": manifest.get("description", ""),
            }],
        })
        detail = ("claude: .claude-plugin/plugin.json + self-hosted marketplace "
                  "+ absolute verified hook binding")

    elif host == "workbuddy":
        manifest_path = output / ".workbuddy-plugin" / "plugin.json"
        if not manifest_path.is_file():
            write_json(manifest_path, load_json(output / "plugin.json"))
        detail = "workbuddy: .workbuddy-plugin/plugin.json + absolute verified hook binding"

    elif host == "zcode":
        detail = "zcode: absolute verified hook binding"

    elif host == "cursor":
        # Self-contained Cursor project bundle: scripts + native hooks config.
        cursor_hooks = output / ".cursor"
        copy_hook_scripts(source_pkg / "hooks", cursor_hooks / "hooks")
        shutil.copytree(
            source_pkg / "scripts" / "pfc_plugin",
            cursor_hooks / "scripts" / "pfc_plugin",
            dirs_exist_ok=True,
        )
        hook_binding = hook_config.materialize(cursor_hooks, host)
        detail = "cursor: .cursor/hooks.json + absolute verified hook binding"

    elif host == "gemini":
        gemini_root = output / ".gemini"
        copy_hook_scripts(source_pkg / "hooks", gemini_root / "hooks")
        shutil.copytree(
            source_pkg / "scripts" / "pfc_plugin",
            gemini_root / "scripts" / "pfc_plugin",
            dirs_exist_ok=True,
        )
        hook_binding = hook_config.materialize(gemini_root, host)
        detail = "gemini: .gemini/settings.json + absolute verified hook binding"

    else:  # kimi / trae / deepseek-harness — rules layer
        variant_dir = source_pkg / "hooks" / "variants"
        shutil.copyfile(variant_dir / ("%s.rules.md" % host), output / "AGENTS.md")
        detail = "%s: AGENTS.md rules layer (soft gate)" % host

    if hook_binding is None and host in {"codex", "claude", "workbuddy", "zcode"}:
        hook_binding = hook_config.materialize(output, host)

    preflight = None
    if host in hook_config.host_names():
        preflight_root = Path(hook_binding["layout_root"]) if hook_binding else output
        preflight = hook_preflight.preflight(preflight_root, host)
        if preflight.get("status") != "PASS":
            raise SystemExit("Hook preflight failed for %s: %s" % (host, preflight))
    mcp_path = mcp_config.materialize(output, sys.executable)

    return {
        "status": "PASS",
        "host": host,
        "output": str(output),
        "plugin_root": plugin_root,
        "detail": detail,
        "hook_binding": hook_binding,
        "mcp_config": str(mcp_path),
        "preflight": preflight,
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
