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
        adapter = ROOT / "host_adapters" / "workbuddy"
        workbuddy = json.loads(
            (adapter / ".workbuddy-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(official["version"], workbuddy["version"])
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn(f"## {official['version']} -", changelog)


if __name__ == "__main__":
    unittest.main()
