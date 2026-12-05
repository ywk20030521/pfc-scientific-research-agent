from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADLESS = ROOT / "skills" / "pfc-headless" / "scripts"
sys.path.insert(0, str(HEADLESS))

from capture_preflight import (  # noqa: E402
    validate_capture_config,
    validate_static_topology,
)
from pfc_headless.preflight import preflight_config  # noqa: E402


class CaptureConfigGuardTests(unittest.TestCase):
    def _config(self, **updates):
        config = {
            "run_id": "run1",
            "case_id": 1,
            "setup": ["model new", "ball generate radius 0.01 cubic box 0 0 0 1 1 1"],
            "solve": "model solve cycles 100",
        }
        config.update(updates)
        return config

    def test_valid_build_passes(self) -> None:
        self.assertEqual(validate_capture_config(self._config()), [])
        report = preflight_config(self._config())
        self.assertEqual(report["status"], "PASS")

    def test_empty_setup_without_restore_is_rejected(self) -> None:
        self.assertIn(
            "MODEL_BUILD_SOURCE_MISSING",
            validate_capture_config(self._config(setup=[])),
        )
        with self.assertRaisesRegex(Exception, "MODEL_BUILD_SOURCE_MISSING"):
            preflight_config(self._config(setup=[]))

    def test_restore_initial_counts_as_a_model_source(self) -> None:
        config = self._config(setup=[], restore_initial=True)
        self.assertEqual(validate_capture_config(config), [])
        preflight_config(config)

    def test_missing_solve_is_rejected(self) -> None:
        self.assertIn(
            "MODEL_SOLVE_MISSING",
            validate_capture_config(self._config(solve="")),
        )
        with self.assertRaisesRegex(Exception, "MODEL_SOLVE_MISSING"):
            preflight_config(self._config(solve=""))

    def test_zero_solve_target_is_rejected(self) -> None:
        self.assertIn(
            "MODEL_SOLVE_TARGET_NOT_POSITIVE",
            validate_capture_config(self._config(solve="model solve time 0")),
        )
        with self.assertRaisesRegex(Exception, "MODEL_SOLVE_TARGET_NOT_POSITIVE"):
            preflight_config(self._config(solve="model solve cycles 0"))

    def test_explicit_escape_hatches_are_honored(self) -> None:
        config = self._config(
            setup=[],
            solve="",
            allow_empty_model=True,
            allow_no_solve=True,
        )
        self.assertEqual(validate_capture_config(config), [])
        preflight_config(config)


class StaticTopologyGuardTests(unittest.TestCase):
    def test_zero_ball_topology_is_rejected(self) -> None:
        report = validate_static_topology({
            "dimension": 3,
            "balls": {"count": 0, "balls": []},
            "walls": {"count": 0, "walls": []},
        })
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("STATIC_BALL_COUNT_ZERO", report["errors"])


if __name__ == "__main__":
    unittest.main()
