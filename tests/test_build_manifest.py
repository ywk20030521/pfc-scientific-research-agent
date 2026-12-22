import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_package  # noqa: E402
from pfc_plugin.layout import resource  # noqa: E402


class BuildManifestTests(unittest.TestCase):
    def test_distribution_manifest_matches_packaged_files(self) -> None:
        manifest_path = ROOT / "build_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        paths = [entry["path"] for entry in manifest["files"]]
        self.assertEqual(paths, sorted(paths))
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "pfc-expert-plugin"
            build_package.build(output)
            report = build_package.verify_distribution(output, manifest_path)
            self.assertEqual(report["status"], "PASS", report)

            self._check_layout(output)

            packaged_file = output / "README.md"
            original = packaged_file.read_bytes()
            packaged_file.write_bytes(original + b"\n")
            try:
                tampered = build_package.verify_distribution(output, manifest_path)
                self.assertEqual(tampered["status"], "FAIL")
                changes = tampered["committed_vs_tree"]["differences"]
                self.assertIn(
                    "README.md",
                    [change["path"] for change in changes["sha256_changes"]],
                )
                self.assertIn(
                    "README.md",
                    [change["path"] for change in changes["size_changes"]],
                )
            finally:
                packaged_file.write_bytes(original)

            restored = build_package.verify_distribution(output, manifest_path)
            self.assertEqual(restored["status"], "PASS", restored)

    def _check_layout(self, output: Path) -> None:
        for name in (
            ".workbuddy-plugin/plugin.json", "ai.workbuddy/assets/icon.svg",
            "capabilities.json", "version_matrix.json", "ASK_USER_PANEL.md",
            "policies/execution_boundary.json", "workflow/state_machine.json",
            "context/contracts/mcp_tools.schema.json", "profile/pfc_research_expert.yaml",
            "knowledge/index.yaml", "tools/README.md", "evaluation/scenarios.json",
        ):
            top, *rest = name.split("/")
            with self.subTest(asset=name):
                original = resource(ROOT, top).joinpath(*rest)
                self.assertEqual(
                    original.read_text(encoding="utf-8"),
                    (output / name).read_text(encoding="utf-8"),
                )
        for name in (".workbuddy-plugin", "ai.workbuddy"):
            self.assertFalse((ROOT / name).exists())
            self.assertFalse((output / "host_adapters" / "workbuddy" / name).exists())
        for name in ("acceptance", "evaluation"):
            self.assertFalse((output / "verification" / name).exists())
        for root in (ROOT, output):
            for name in ("manifest.yaml", "plugin.yaml"):
                manifest = yaml.safe_load((root / name).read_text(encoding="utf-8"))
                for path in manifest["entrypoints"].values():
                    self.assertTrue((root / path).exists(), (name, path))
            for name in ("README.md", "README.zh-CN.md", "docs/guide.md", "docs/guide.zh-CN.md"):
                page = root / name
                for link in re.findall(r"\]\(([^)]+)\)", page.read_text(encoding="utf-8")):
                    if not link.startswith(("https://", "#")):
                        self.assertTrue((page.parent / link).exists(), (page, link))

    def test_manifest_comparison_reports_missing_extra_and_changed_files(self) -> None:
        expected = {
            "schema_version": "1.0.0",
            "plugin_id": "pfc.scientific_research",
            "version": "1.0.0",
            "capability_count": 1,
            "file_count": 2,
            "sha256": "sha256:expected",
            "files": [
                {"path": "a.txt", "size_bytes": 1, "sha256": "a" * 64},
                {"path": "missing.txt", "size_bytes": 2, "sha256": "b" * 64},
            ],
        }
        actual = {
            **expected,
            "sha256": "sha256:actual",
            "files": [
                {"path": "a.txt", "size_bytes": 3, "sha256": "c" * 64},
                {"path": "extra.txt", "size_bytes": 4, "sha256": "d" * 64},
            ],
        }
        report = build_package.compare_manifests(expected, actual)
        differences = report["differences"]
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(differences["missing_from_actual"], ["missing.txt"])
        self.assertEqual(differences["extra_in_actual"], ["extra.txt"])
        self.assertEqual(differences["size_changes"][0]["path"], "a.txt")
        self.assertEqual(differences["sha256_changes"][0]["path"], "a.txt")
        self.assertEqual(
            differences["top_level"]["sha256"],
            {"expected": "sha256:expected", "actual": "sha256:actual"},
        )


if __name__ == "__main__":
    unittest.main()
