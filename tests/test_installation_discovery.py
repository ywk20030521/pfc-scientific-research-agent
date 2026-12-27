from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.installation import discover_installation, matching_record  # noqa: E402


def make_workbuddy(home: Path) -> Path:
    target = (
        home
        / ".workbuddy"
        / "plugins"
        / "marketplaces"
        / "workbuddy-plugins-local"
        / "pfc-scientific-research-agent"
    )
    (target / ".workbuddy-plugin").mkdir(parents=True)
    (target / ".workbuddy-plugin" / "plugin.json").write_text(
        json.dumps({
            "name": "pfc-scientific-research-agent",
            "version": "1.2.4",
        }),
        encoding="utf-8",
    )
    registry = {
        "version": 2,
        "plugins": {
            "pfc-scientific-research-agent@workbuddy-plugins-local": [{
                "scope": "user",
                "installPath": str(target),
                "version": "1.2.4",
                "enabled": True,
            }]
        },
    }
    path = home / ".workbuddy" / "plugins" / "installed_plugins.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(registry), encoding="utf-8")
    (home / ".workbuddy" / "settings.json").write_text(
        json.dumps({
            "enabledPlugins": {
                "pfc-scientific-research-agent@workbuddy-plugins-local": True
            }
        }),
        encoding="utf-8",
    )
    return target


def make_claude(home: Path, *, enabled: bool = True) -> Path:
    target = (
        home
        / ".claude"
        / "plugins"
        / "cache"
        / "pfc-local"
        / "pfc-scientific-research-agent"
        / "1.5.0"
    )
    (target / ".claude-plugin").mkdir(parents=True)
    (target / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({
            "name": "pfc-scientific-research-agent",
            "version": "1.5.0",
        }),
        encoding="utf-8",
    )
    registry = {
        "version": 2,
        "plugins": {
            "pfc-scientific-research-agent@pfc-local": [{
                "scope": "user",
                "installPath": str(target),
                "version": "1.5.0",
            }]
        },
    }
    path = home / ".claude" / "plugins" / "installed_plugins.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(registry), encoding="utf-8")
    (home / ".claude" / "settings.json").write_text(
        json.dumps({
            "enabledPlugins": {
                "pfc-scientific-research-agent@pfc-local": enabled
            }
        }),
        encoding="utf-8",
    )
    return target


class InstallationDiscoveryTests(unittest.TestCase):
    def test_discovers_claude_registry(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            target = make_claude(home)
            result = discover_installation(host="claude", home=home)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["mode"], "claude_plugin")
            self.assertEqual(result["matches"][0]["manifest_version"], "1.5.0")
            self.assertEqual(
                Path(matching_record(result, target)["installPath"]).resolve(),
                target.resolve(),
            )

    def test_discovers_workbuddy_without_codex_cli(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            target = make_workbuddy(home)
            result = discover_installation(host="workbuddy", home=home)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["mode"], "workbuddy_plugin")
            self.assertEqual(result["matches"][0]["manifest_version"], "1.2.4")
            self.assertEqual(
                Path(matching_record(result, target)["installPath"]).resolve(),
                target.resolve(),
            )

    def test_codex_missing_returns_structured_result(self) -> None:
        with mock.patch("pfc_plugin.installation.shutil.which", return_value=None):
            result = discover_installation(host="codex")
        self.assertEqual(result["status"], "NOT_VERIFIED")
        self.assertEqual(result["reason"], "codex CLI not found")

    def test_filesystem_override_requires_plugin_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "plugin.json").write_text(
                json.dumps({
                    "name": "pfc-scientific-research-agent",
                    "version": "1.2.4",
                }),
                encoding="utf-8",
            )
            result = discover_installation(host="filesystem", explicit_root=root)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["mode"], "filesystem_override")


if __name__ == "__main__":
    unittest.main()
