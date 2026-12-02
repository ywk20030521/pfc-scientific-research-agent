#!/usr/bin/env python3
"""Deploy a verified, absolute hook binding from the canonical hook manifest.

No host-provided plugin-root token is used. The command paths point at an
installed layout, are hash-recorded, and are exercised by a preflight before
the deployment reports success.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

HOOKS = Path(__file__).resolve().parent
sys.path.insert(0, str(HOOKS))
import hook_config  # noqa: E402
import hook_preflight  # noqa: E402

RULE_HOSTS = {"kimi", "trae", "deepseek-harness"}


def _copy_hook_dependencies(source_root: Path, layout_root: Path) -> None:
    shutil.copytree(
        source_root / "scripts" / "pfc_plugin",
        layout_root / "scripts" / "pfc_plugin",
        dirs_exist_ok=True,
    )


def default_layout_root(host: str, plugin_root: Path | None) -> Path:
    if host == "cursor":
        return (plugin_root or Path.cwd()) / ".cursor"
    if host == "gemini":
        return (plugin_root or Path.cwd()) / ".gemini"
    return plugin_root or HOOKS.parent


def _copy_runtime(source: Path, layout_root: Path, *, force: bool) -> None:
    target = layout_root / "hooks"
    if target.exists():
        if not force:
            return
        shutil.rmtree(target)
    shutil.copytree(source, target)


def verify() -> dict[str, Any]:
    manifest = hook_config.load_manifest()
    reports: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="pfc-hook-verify-") as temp:
        temp_root = Path(temp)
        plugin_fixture = temp_root / "PFC 插件 with spaces"
        plugin_fixture.mkdir()
        shutil.copytree(HOOKS, plugin_fixture / "hooks")
        shutil.copy2(HOOKS.parent / "plugin.json", plugin_fixture / "plugin.json")
        _copy_hook_dependencies(HOOKS.parent, plugin_fixture)
        for host in hook_config.host_names():
            layout_root = plugin_fixture
            if host in {"cursor", "gemini"}:
                layout_root = temp_root / ("%s layout" % host)
                layout_root.mkdir()
                shutil.copytree(HOOKS, layout_root / "hooks")
                _copy_hook_dependencies(HOOKS.parent, layout_root)
            binding = hook_config.materialize(layout_root, host)
            result = hook_preflight.preflight(layout_root, host)
            reports[host] = {
                "status": result["status"],
                "binding": binding,
                "events": [item["event"] for item in result.get("events", [])],
            }
    ok = all(item["status"] == "PASS" for item in reports.values())
    return {
        "status": "PASS" if ok else "FAIL",
        "manifest": str(hook_config.MANIFEST_PATH),
        "plugin_id": manifest["plugin_id"],
        "hosts": reports,
    }


def _list_report() -> dict[str, Any]:
    manifest = hook_config.load_manifest()
    return {
        host: {
            "config": spec["config"],
            "events": spec["events"],
            "binding": "absolute",
        }
        for host, spec in manifest["hosts"].items()
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=hook_config.host_names() + sorted(RULE_HOSTS))
    parser.add_argument("--plugin-root",
                        help="Installed plugin root; for cursor/gemini this is the project root")
    parser.add_argument("--out", help="Compatibility alias for an explicit config path")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()

    if args.list:
        print(json.dumps(_list_report(), ensure_ascii=False, indent=2))
        return 0
    if args.verify:
        report = verify()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["status"] == "PASS" else 1
    if not args.host:
        parser.error("--host is required (or use --list/--verify)")
    if args.host in RULE_HOSTS:
        print(json.dumps({
            "status": "PASS",
            "host": args.host,
            "binding": "rules-only",
            "note": "This host has no command-hook binding; install.ps1/install.sh deploys AGENTS.md.",
        }, ensure_ascii=False, indent=2))
        return 0

    plugin_root = Path(args.plugin_root).resolve() if args.plugin_root else None
    layout_root = default_layout_root(args.host, plugin_root)
    if args.host in {"cursor", "gemini"}:
        _copy_runtime(HOOKS, layout_root, force=args.force)
    elif not (layout_root / "hooks" / hook_config.LAUNCHER_NAME).is_file():
        parser.error("installed layout has no hook_launcher.py: %s" % layout_root)

    config_path = hook_config.config_path_for(layout_root, args.host)
    if args.out and Path(args.out).resolve() != config_path:
        parser.error("--out must resolve to %s; keep scripts and config in one layout" % config_path)
    generated = hook_config.build_config(args.host, layout_root)
    if config_path.is_file():
        try:
            existing = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
        if existing != generated and not args.force:
            print(json.dumps({
                "status": "BLOCKED",
                "reason": "target config exists and differs; pass --force",
                "target": str(config_path),
            }, ensure_ascii=False, indent=2))
            return 2
    binding = hook_config.materialize(layout_root, args.host)
    result = hook_preflight.preflight(layout_root, args.host)
    payload = {
        "status": result["status"],
        "host": args.host,
        "binding": binding,
        "preflight": result,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
