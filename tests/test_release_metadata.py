from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ReleaseMetadataTests(unittest.TestCase):
    def test_plugin_manifests_and_changelog_share_release_version(self) -> None:
        official = json.loads(
            (ROOT / "plugin.json").read_text(encoding="utf-8")
        )
        workbuddy = json.loads(
            (ROOT / ".workbuddy-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(official["version"], workbuddy["version"])
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn(f"## {official['version']} -", changelog)

    def test_manifest_yaml_and_pyproject_match_plugin_version(self) -> None:
        version = json.loads(
            (ROOT / "plugin.json").read_text(encoding="utf-8")
        )["version"]
        for name in ("manifest.yaml", "plugin.yaml"):
            header = (ROOT / name).read_text(encoding="utf-8").splitlines()[:10]
            self.assertIn(f"version: {version}", header, name)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{version}"', pyproject)

    def test_claude_mcp_config_is_portable(self) -> None:
        path = ROOT / ".mcp.json"
        self.assertTrue(path.is_file(), "Claude Code needs a dot-prefixed .mcp.json")
        payload = path.read_text(encoding="utf-8")
        self.assertIn("${CLAUDE_PLUGIN_ROOT}", payload)
        self.assertNotIn("D:/", payload)
        self.assertNotIn("C:\\", payload)

    def test_marketplace_manifest_is_discoverable(self) -> None:
        path = ROOT / ".claude-plugin" / "marketplace.json"
        self.assertTrue(path.is_file())
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["name"], "pfc-local")
        source = payload["plugins"][0]["source"]
        self.assertTrue((ROOT / source).is_dir())
        self.assertTrue(
            (ROOT / source / ".claude-plugin" / "plugin.json").is_file()
        )
        self.assertTrue((ROOT / source / ".mcp.json").is_file())


if __name__ == "__main__":
    unittest.main()
