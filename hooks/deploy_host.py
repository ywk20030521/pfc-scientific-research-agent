#!/usr/bin/env python3
"""Deploy a HARDCODED, host-specific hook config in one deterministic command.

This is the exhaustive alternative to runtime detection. Every supported host
has a fully written-out config in hooks/variants/. Deploying copies the chosen
variant verbatim to its documented target; only Gemini's literal <ABS_PLUGIN_ROOT>
placeholder is substituted with an absolute path (Gemini has no root variable).

Usage
-----
    python hooks/deploy_host.py --list
    python hooks/deploy_host.py --host workbuddy
    python hooks/deploy_host.py --host claude
    python hooks/deploy_host.py --host codex
    python hooks/deploy_host.py --host cursor
    python hooks/deploy_host.py --host gemini --plugin-root "C:/abs/path/to/plugin"
    python hooks/deploy_host.py --host gemini --plugin-root /abs/plugin --out /proj/.gemini/settings.json
    python hooks/deploy_host.py --verify

Safe by design: refuses to overwrite a target that differs unless --force, and
always keeps a .bak beside the target. It never changes hook semantics.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
VARIANTS = HOOKS / "variants"
ACTIVE_HOOKS = HOOKS / "hooks.json"
PLACEHOLDER = "<ABS_PLUGIN_ROOT>"

EXPECTED_EVENTS = {
    # International agents
    "workbuddy": {"SessionStart", "Stop", "UserPromptSubmit"},
    "claude": {"SessionStart", "Stop", "UserPromptSubmit"},
    "codex": {"SessionStart", "Stop", "UserPromptSubmit"},
    "cursor": {"SessionStart", "Stop", "UserPromptSubmit"},
    "gemini": {"SessionStart", "BeforeAgent", "AfterAgent"},
    # Domestic agents (user-scoped: DeepSeek Harness / Kimi / ZCode / WorkBuddy / TRAE)
    "zcode": {"SessionStart", "Stop", "UserPromptSubmit"},
    "kimi": set(),          # TOML [[hooks]] + AGENTS.md; shipped as rules markdown
    "trae": set(),          # rules-only (no hook layer)
    "deepseek-harness": set(),  # YAML patch plugin; rules-only
}

EXPECTED_COMMANDS = {
    "workbuddy": 3, "claude": 3, "codex": 3, "cursor": 3,
    "gemini": 3, "zcode": 3,
    "kimi": 0, "trae": 0, "deepseek-harness": 0,
}

# Markdown rule variants deploy to an AGENTS.md-style rule file.
RULE_HOSTS = {"kimi", "trae", "deepseek-harness"}


def variant_files() -> list[Path]:
    return sorted(list(VARIANTS.glob("*.json")) + list(VARIANTS.glob("*.md")))


def load_variant(path: Path) -> dict:
    if path.suffix.lower() == ".md":
        text = path.read_text(encoding="utf-8")
        # Minimal frontmatter parse for the _host tag used by rules-layer.
        host = path.stem
        for line in text.splitlines():
            if line.startswith("_host:"):
                host = line.split(":", 1)[1].strip()
                break
        return {"_host": host, "_root_token": "n/a", "_deploy_target": "AGENTS.md",
                "hooks": {}, "_is_markdown": True}
    return json.loads(path.read_text(encoding="utf-8"))


def find_variant(host: str) -> Path:
    matches = [p for p in variant_files() if load_variant(p).get("_host") == host]
    if not matches:
        raise SystemExit("No variant for host %r. Use --list." % host)
    return matches[0]


def default_target(host: str) -> Path:
    variant = load_variant(find_variant(host))
    rel = str(variant.get("_deploy_target", ""))
    if host == "gemini":
        return Path.cwd() / rel
    if host in RULE_HOSTS:
        return Path.cwd() / "AGENTS.md"
    return HOOKS.parent / rel if not rel.startswith("hooks/") else HOOKS / "hooks.json"


def verify() -> dict:
    report: dict[str, object] = {}
    for path in variant_files():
        data = load_variant(path)
        host = str(data.get("_host", "?"))
        events = set(data.get("hooks", {}).keys())
        expected = EXPECTED_EVENTS.get(host, set())
        commands = [
            str(h.get("command", ""))
            for group in data.get("hooks", {}).values()
            for matcher in group
            for h in matcher.get("hooks", [])
        ]
        is_md = bool(data.get("_is_markdown"))
        report[host] = {
            "file": path.name,
            "events_ok": events == expected,
            "events": sorted(events),
            "command_count": 0 if is_md else len(commands),
            "root_token": data.get("_root_token", ""),
        }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy a hardcoded PFC hook config for a host.")
    parser.add_argument("--host", choices=sorted(EXPECTED_EVENTS))
    parser.add_argument("--plugin-root", help="Absolute plugin path (required for gemini)")
    parser.add_argument("--out", help="Override deploy target path")
    parser.add_argument("--force", action="store_true", help="Overwrite a differing existing target")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()

    if args.list:
        print(json.dumps(verify(), ensure_ascii=False, indent=2))
        return 0
    if args.verify:
        report = verify()
        ok = all(
            v["events_ok"] and v["command_count"] == EXPECTED_COMMANDS.get(host, -1)
            for host, v in report.items()
        )
        print(json.dumps({"status": "PASS" if ok else "FAIL", "variants": report},
                         ensure_ascii=False, indent=2))
        return 0 if ok else 1
    if not args.host:
        parser.error("--host is required (or use --list/--verify)")

    path = find_variant(args.host)
    raw = path.read_text(encoding="utf-8")
    data = load_variant(path)  # markdown rule variants are not JSON

    if args.host in {"gemini", "zcode"}:
        if not args.plugin_root:
            parser.error("--plugin-root is required for %s (no plugin-root variable)" % args.host)
        raw = raw.replace(PLACEHOLDER, str(Path(args.plugin_root).resolve()).replace("\\", "/"))

    target = Path(args.out).resolve() if args.out else default_target(args.host).resolve()

    if target.is_file():
        existing = target.read_text(encoding="utf-8")
        if existing != raw and not args.force:
            print(json.dumps({
                "status": "BLOCKED",
                "reason": "Target exists and differs; pass --force to overwrite",
                "target": str(target),
                "backup": str(target.with_suffix(target.suffix + ".bak")),
            }, ensure_ascii=False, indent=2))
            return 2
        backup = target.with_suffix(target.suffix + ".bak")
        shutil.copyfile(target, backup)

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw, encoding="utf-8", newline="\n")

    print(json.dumps({
        "status": "PASS",
        "host": args.host,
        "variant": str(path),
        "target": str(target),
        "root_token": data.get("_root_token", ""),
        "events": sorted(data.get("hooks", {}).keys()),
        "note": "Hook semantics unchanged; only host-specific config was materialized.",
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
