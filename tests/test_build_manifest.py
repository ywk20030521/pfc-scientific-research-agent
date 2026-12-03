from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "dist" / "pfc-expert-plugin"


class BuildManifestTests(unittest.TestCase):
    def test_distribution_manifest_matches_packaged_files(self) -> None:
        manifest_path = ROOT / "build_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        distributed = json.loads(
            (OUTPUT / "build_manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest, distributed)

        digest = hashlib.sha256()
        for entry in manifest["files"]:
            path = OUTPUT / entry["path"]
            data = path.read_bytes()
            self.assertEqual(len(data), entry["size_bytes"], entry["path"])
            self.assertEqual(
                hashlib.sha256(data).hexdigest(),
                entry["sha256"],
                entry["path"],
            )
            digest.update(entry["path"].encode("utf-8"))
            digest.update(bytes.fromhex(entry["sha256"]))
        self.assertEqual(
            "sha256:" + digest.hexdigest(),
            manifest["sha256"],
        )


if __name__ == "__main__":
    unittest.main()
