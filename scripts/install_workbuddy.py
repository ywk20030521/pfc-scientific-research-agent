#!/usr/bin/env python3
"""Install the built plugin into WorkBuddy's user plugin directory.

The operation is merge-only: host-owned runtime data in the installed plugin
is preserved. Changed files and JSON registries are backed up before writes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import mcp_config

PLUGIN_NAME = "pfc-scientific-research-agent"
MARKETPLACE_NAME = "workbuddy-plugins-local"
PLUGIN_KEY = "%s@%s" % (PLUGIN_NAME, MARKETPLACE_NAME)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return default
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("expected JSON object: %s" % path)
    return data


class Installer:
    def __init__(self, source: Path, config_dir: Path, force: bool) -> None:
        self.source = source.resolve()
        self.config_dir = config_dir.resolve()
        self.force = force
        self.marketplace_root = (
            self.config_dir / "plugins" / "marketplaces" / MARKETPLACE_NAME
        )
        self.target = self.marketplace_root / PLUGIN_NAME
        self.backup_root = (
            self.config_dir / "plugin-backups" / PLUGIN_NAME /
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        )
        self.changed: list[str] = []
        self.backups: list[str] = []

    def backup(self, path: Path) -> None:
        if not path.exists():
            return
        try:
            relative = path.resolve().relative_to(self.config_dir)
        except ValueError:
            relative = Path(path.name)
        destination = self.backup_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            shutil.copy2(path, destination)
        elif path.is_dir():
            shutil.copytree(path, destination, dirs_exist_ok=True)
        self.backups.append(str(destination))

    def write_json(self, path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            try:
                current = read_json(path, {})
            except (OSError, json.JSONDecodeError, ValueError):
                current = {}
            if current == data:
                return
            self.backup(path)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temp, path)
        self.changed.append(str(path))

    def merge_tree(self) -> None:
        if not self.source.is_dir():
            raise ValueError("staged package not found: %s" % self.source)
        pending: list[tuple[Path, Path]] = []
        for source_file in sorted(path for path in self.source.rglob("*") if path.is_file()):
            relative = source_file.relative_to(self.source)
            destination = self.target / relative
            if destination.exists():
                if not destination.is_file():
                    raise ValueError("file/directory collision: %s" % destination)
                if sha256(source_file) == sha256(destination):
                    continue
                if not self.force:
                    raise RuntimeError(
                        "BLOCKED: installed file differs; pass --force: %s" % destination
                    )
            pending.append((source_file, destination))
        # Validate everything before the first write so a blocked install
        # cannot leave a half-merged tree. Copy hook files last so the install
        # record stays consistent with the hook scripts for as long as possible.
        pending.sort(
            key=lambda item: item[1].relative_to(self.target).parts[0] == "hooks"
        )
        for source_file, destination in pending:
            if destination.exists():
                self.backup(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination)
            self.changed.append(str(destination))

    def update_registries(self) -> None:
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        plugin_manifest = read_json(self.target / ".workbuddy-plugin" / "plugin.json", {})
        if plugin_manifest.get("name") != PLUGIN_NAME:
            raise ValueError("installed WorkBuddy manifest identity mismatch")

        marketplace_file = self.marketplace_root / ".codebuddy-plugin" / "marketplace.json"
        marketplace = read_json(marketplace_file, {
            "name": MARKETPLACE_NAME,
            "description": "Local WorkBuddy plugins",
            "plugins": [],
        })
        marketplace["name"] = MARKETPLACE_NAME
        plugins = [
            item for item in marketplace.get("plugins", [])
            if item.get("name") != PLUGIN_NAME
        ]
        plugins.append({
            "name": PLUGIN_NAME,
            "source": "./%s" % PLUGIN_NAME,
            "description": str(plugin_manifest.get("description", "")),
            "version": str(plugin_manifest.get("version", "")),
        })
        marketplace["plugins"] = plugins
        self.write_json(marketplace_file, marketplace)

        marketplaces_file = self.config_dir / "plugins" / "known_marketplaces.json"
        marketplaces = read_json(marketplaces_file, {})
        current = marketplaces.get(MARKETPLACE_NAME)
        entry = {
            "manifestName": MARKETPLACE_NAME,
            "type": "directory",
            "source": {
                "source": "directory",
                "path": str(self.marketplace_root),
            },
            "installLocation": str(self.marketplace_root),
            "description": "Local WorkBuddy plugins",
            "lastUpdated": now,
            "autoUpdate": False,
        }
        if current and current != entry:
            if not self.force:
                raise RuntimeError(
                    "BLOCKED: marketplace registration differs; pass --force"
                )
        marketplaces[MARKETPLACE_NAME] = entry
        self.write_json(marketplaces_file, marketplaces)

        installed_file = self.config_dir / "plugins" / "installed_plugins.json"
        installed = read_json(installed_file, {"version": 2, "plugins": {}})
        installed.setdefault("version", 2)
        installed.setdefault("plugins", {})[PLUGIN_KEY] = [{
            "scope": "user",
            "installPath": str(self.target),
            "version": str(plugin_manifest.get("version", "")),
            "installedAt": now,
            "lastUpdated": now,
        }]
        self.write_json(installed_file, installed)

        settings_file = self.config_dir / "settings.json"
        settings = read_json(settings_file, {})
        settings.setdefault("enabledPlugins", {})[PLUGIN_KEY] = True
        self.write_json(settings_file, settings)

    def update_mcp_registry(self, python_executable: Path) -> Path:
        mcp_path = self.config_dir / "mcp.json"
        config = read_json(mcp_path, {"mcpServers": {}})
        servers = config.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            raise ValueError("mcpServers must be an object")
        built = mcp_config.build(self.target, python_executable)
        servers["pfc-expert"] = built["mcpServers"]["pfc-expert"]
        self.write_json(mcp_path, config)
        return mcp_path

    def run(self) -> dict[str, Any]:
        self.merge_tree()
        hooks_dir = self.target / "hooks"
        sys.path.insert(0, str(hooks_dir))
        sys.path.insert(0, str(self.target / "scripts"))
        import hook_config  # type: ignore  # noqa: PLC0415
        import hook_preflight  # type: ignore  # noqa: PLC0415
        import mcp_config  # type: ignore  # noqa: PLC0415
        import finalize_host_hooks  # type: ignore  # noqa: PLC0415

        installed_python = finalize_host_hooks.installed_python(self.target)
        runtime_python = finalize_host_hooks.runtime_python(
            self.target,
            str(installed_python),
        )
        # Rebind immediately after the merge: a later install failure must not
        # leave updated hook scripts paired with a stale install record.
        binding = hook_config.materialize(
            self.target,
            "workbuddy",
            python_executable=runtime_python,
        )
        self.update_registries()
        mcp_config.materialize(self.target, runtime_python)
        global_mcp_path = self.update_mcp_registry(runtime_python)
        preflight = hook_preflight.preflight(
            self.target,
            "workbuddy",
            python_executable=str(runtime_python),
        )
        if preflight.get("status") != "PASS":
            raise RuntimeError("WorkBuddy hook preflight failed")
        report = {
            "status": "PASS",
            "plugin": PLUGIN_KEY,
            "target": str(self.target),
            "marketplace": str(self.marketplace_root),
            "mcp_registry": str(global_mcp_path),
            "python_executable": str(runtime_python),
            "hook_binding": binding,
            "preflight": preflight,
            "changed_count": len(self.changed),
            "backup_root": str(self.backup_root) if self.backups else None,
        }
        report_path = self.target / "verification" / "workbuddy_hook_install.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        from pfc_plugin.install_manifest import write_install_manifest

        report["install_manifest"] = write_install_manifest(
            self.target,
            host="workbuddy",
        )
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Staged WorkBuddy package")
    parser.add_argument("--config-dir", default=str(Path.home() / ".workbuddy"))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        report = Installer(
            Path(args.source), Path(args.config_dir), args.force
        ).run()
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({
            "status": "FAIL",
            "error": str(exc),
        }, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
