from __future__ import annotations

import json
import re
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ReleaseMetadataTests(unittest.TestCase):
    def test_plugin_manifests_and_changelog_share_release_version(self) -> None:
        official = json.loads(
            (ROOT / "plugin.json").read_text(encoding="utf-8")
        )
        version = official["version"]
        adapter = ROOT / "host_adapters" / "workbuddy"
        wb_manifest = (
            adapter / ".workbuddy-plugin" / "plugin.json"
            if adapter.is_dir()
            else ROOT / ".workbuddy-plugin" / "plugin.json"
        )
        workbuddy = json.loads(wb_manifest.read_text(encoding="utf-8"))
        self.assertEqual(version, workbuddy["version"])
        for name in ("plugin.yaml", "manifest.yaml"):
            text = (ROOT / name).read_text(encoding="utf-8")
            match = re.search(r"^version:\s*([^\s#]+)\s*$", text, re.MULTILINE)
            self.assertIsNotNone(match, name)
            self.assertEqual(match.group(1).strip("\"'"), version, name)
        pyproject = tomllib.loads(
            (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        )
        self.assertEqual(pyproject["project"]["version"], version)
        lock = tomllib.loads(
            (ROOT / "uv.lock").read_text(encoding="utf-8")
        )
        packages = {
            entry["name"]: entry.get("version")
            for entry in lock.get("package", [])
        }
        self.assertEqual(packages.get("pfc-scientific-research-agent"), version)
        matrix_path = (
            ROOT / "config" / "version_matrix.json"
            if (ROOT / "config").is_dir()
            else ROOT / "version_matrix.json"
        )
        matrix = json.loads(matrix_path.read_text(encoding="utf-8"))
        self.assertEqual(matrix.get("release_version"), version)
        manifest = json.loads(
            (ROOT / "build_manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest.get("version"), version)
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn(f"## {version} -", changelog)


if __name__ == "__main__":
    unittest.main()
