from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_package  # noqa: E402


class BuildManifestTests(unittest.TestCase):
    def test_distribution_manifest_matches_packaged_files(self) -> None:
        manifest_path = ROOT / "build_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        paths = [entry["path"] for entry in manifest["files"]]
        self.assertEqual(paths, sorted(paths))
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "pfc-expert-plugin"
            distributed = build_package.build(output)
            for key in ("schema_version", "plugin_id", "version"):
                self.assertEqual(manifest[key], distributed[key])
            self.assertEqual(
                [entry["path"] for entry in manifest["files"]],
                [entry["path"] for entry in distributed["files"]],
            )

            digest = hashlib.sha256()
            for entry, actual_entry in zip(
                manifest["files"],
                distributed["files"],
                strict=True,
            ):
                path = output / entry["path"]
                data = path.read_bytes()
                self.assertEqual(len(data), entry["size_bytes"], entry["path"])
                content_hash = hashlib.sha256(data).hexdigest()
                self.assertEqual(content_hash, entry["sha256"], entry["path"])
                self.assertEqual(
                    content_hash,
                    actual_entry["sha256"],
                    f"source/build manifest mismatch: {entry['path']}",
                )
                digest.update(entry["path"].encode("utf-8"))
                digest.update(bytes.fromhex(entry["sha256"]))
            self.assertEqual(
                "sha256:" + digest.hexdigest(),
                manifest["sha256"],
            )


if __name__ == "__main__":
    unittest.main()
