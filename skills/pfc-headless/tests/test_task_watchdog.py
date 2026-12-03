from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pfc_headless import task_watchdog  # noqa: E402


class TaskWatchdogIncrementalTests(unittest.TestCase):
    def setUp(self) -> None:
        task_watchdog._FRAME_COUNTERS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "frame_index.csv"
        self.path.write_text("frame,cycle\n0,1\n1,2\n", encoding="utf-8")

    def tearDown(self) -> None:
        task_watchdog._FRAME_COUNTERS.clear()
        self.temp.cleanup()

    def test_counts_only_appended_rows(self) -> None:
        self.assertEqual(task_watchdog._frame_rows(self.path), 2)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write("2,3")
        self.assertEqual(task_watchdog._frame_rows(self.path), 3)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write("\n3,4\n")
        self.assertEqual(task_watchdog._frame_rows(self.path), 4)

    def test_truncated_file_falls_back_to_full_scan(self) -> None:
        self.assertEqual(task_watchdog._frame_rows(self.path), 2)
        self.path.write_text("frame,cycle\n0,1\n", encoding="utf-8")
        self.assertEqual(task_watchdog._frame_rows(self.path), 1)

    def test_rewritten_file_with_changed_anchor_is_rescanned(self) -> None:
        self.assertEqual(task_watchdog._frame_rows(self.path), 2)
        self.path.write_text(
            "frame,cycle\n9,1\n8,2\n7,3\nextra,4\n",
            encoding="utf-8",
        )
        self.assertEqual(task_watchdog._frame_rows(self.path), 4)


if __name__ == "__main__":
    unittest.main()
