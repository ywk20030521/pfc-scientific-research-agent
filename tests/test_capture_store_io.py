from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

import capture_store  # noqa: E402


class CaptureStoreIoTests(unittest.TestCase):
    def test_streaming_digests_match_single_shot_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "payload.bin"
            payload = b"frame-header" + bytes(range(256)) * 8
            path.write_bytes(payload)
            crc32, sha256, size = capture_store._file_digests(path)
        self.assertEqual(size, len(payload))
        self.assertEqual(crc32, capture_store.crc32_bytes(payload))
        self.assertEqual(sha256, capture_store.sha256_bytes(payload))

    def test_complete_csv_ignores_an_incomplete_tail(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "spool.csv"
            path.write_bytes(
                b"cycle,ball_id,x,y\n"
                b"1,10,1.0,2.0\n"
                b"1,11,3.0"
            )
            rows, metadata = capture_store._read_complete_csv(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ball_id"], "10")
        self.assertEqual(metadata["complete_bytes"], 31)
        self.assertEqual(metadata["rejected_tail_bytes"], 8)
        self.assertEqual(metadata["file_bytes"], 39)
        self.assertEqual(
            metadata["rejected_tail_text"],
            "1,11,3.0",
        )


if __name__ == "__main__":
    unittest.main()
