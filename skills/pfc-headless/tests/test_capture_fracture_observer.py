from __future__ import annotations

import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


class _FakeFish:
    def __init__(self, log: list[tuple[str, str]]) -> None:
        self._log = log

    def set(self, name: str, value: object) -> None:
        self._log.append(("fish.set", str(name)))

    def call_function(self, name: str, *args: object) -> None:
        self._log.append(("fish.call", str(name)))

    def has(self, name: str) -> bool:
        return True


def _load_capture_case(*, mech_age: float = 0.0):
    """Import capture_case with a stub engine module."""
    log: list[tuple[str, str]] = []
    commands: list[str] = []
    stub = types.ModuleType("itasca")
    stub.command = lambda command: commands.append(command)
    stub.dim = lambda: 3
    stub.mech_age = lambda: mech_age
    stub.fish = _FakeFish(log)
    previous = sys.modules.get("itasca")
    sys.modules["itasca"] = stub
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(
            "capture_case_under_test", SCRIPTS / "capture_case.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            sys.modules.pop("itasca", None)
        else:
            sys.modules["itasca"] = previous
    return module, commands, log


class PhysicsGateTests(unittest.TestCase):
    def test_gate_inputs_declared_before_first_use(self):
        capture, commands, _ = _load_capture_case()
        capture.install_physics_gate()
        body = commands[0].split("fish define _pfc_physics_gate", 1)[1]
        for name in ("_pfc_gate_top_id", "_pfc_gate_bottom_id", "_pfc_gate_axis"):
            self.assertIn("global " + name + "\n", body.split("local wt", 1)[0])

    def test_gate_fish_locals_are_unique_per_function(self):
        capture, commands, _ = _load_capture_case()
        capture.install_physics_gate()
        body = commands[0]
        for block in body.split("fish define ")[1:]:
            lines = block.splitlines()
            seen = []
            for line in lines:
                stripped = line.strip()
                if stripped.startswith("local "):
                    seen.append(stripped.split()[1])
            self.assertEqual(len(seen), len(set(seen)), seen)

    def test_gate_checks_bonds_after_reading_walls(self):
        capture, _, log = _load_capture_case()
        metrics = {"_pfc_gate_bonded": 1}
        capture.itasca.fish.get = lambda key: metrics.get(key, 0)
        args = ({"setup": ["model linearpbond"]}, {"top": 2, "bottom": 1, "axis": "x"}, {"walls": []})
        self.assertEqual(capture.check_physics_gate(*args)["status"], "PASS")
        self.assertEqual(log, [
            ("fish.set", "_pfc_gate_top_id"), ("fish.set", "_pfc_gate_bottom_id"),
            ("fish.set", "_pfc_gate_axis"), ("fish.call", "_pfc_physics_gate"),
        ])
        metrics["_pfc_gate_bonded"] = 0
        with self.assertRaisesRegex(RuntimeError, "BOND_MODEL_WITHOUT_BONDED_CONTACTS"):
            capture.check_physics_gate(*args)


class PythonCaptureFractureObserverTests(unittest.TestCase):
    """Regression: the Python capture path must define every FISH helper the
    bond-break callback calls.  In PFC3D 9.0 a call to a not-yet-defined symbol
    aborts compilation ("You cannot create a new symbol..."), which failed
    every Python-captured Run with fracture_observer=true."""

    def test_bond_callback_helpers_are_defined_first(self) -> None:
        capture, commands, _ = _load_capture_case()
        with tempfile.TemporaryDirectory() as tmp:
            capture._init_python_capture_fish_globals()
            capture.install_fracture_observer(Path(tmp))
        bond_index = next(
            index
            for index, command in enumerate(commands)
            if "fish define %s" % capture.CAPTURE_BOND in command
        )
        for helper in (
            "_pfc_live_capture_endpoint_ball_id",
            "_pfc_live_capture_z",
            "_pfc_live_capture_frame",
        ):
            defined = [
                index
                for index, command in enumerate(commands)
                if "fish define %s" % helper in command
            ]
            self.assertTrue(defined, "%s is never defined" % helper)
            self.assertLess(min(defined), bond_index, helper)

    def test_python_path_sets_dimension_flag_used_by_z_helper(self) -> None:
        capture, _, log = _load_capture_case()
        capture._init_python_capture_fish_globals()
        self.assertIn(("fish.set", "_pfc_live_capture_3d"), log)

    def test_generated_fish_avoids_exit_with_a_value(self) -> None:
        capture, commands, _ = _load_capture_case()
        with tempfile.TemporaryDirectory() as tmp:
            capture._init_python_capture_fish_globals()
            capture.install_fracture_observer(Path(tmp))
        for command in commands:
            if "fish define" not in command:
                continue
            for line in command.splitlines():
                stripped = line.strip()
                if stripped.startswith("exit ") and stripped != "exit":
                    self.fail("PFC3D 9.0 rejects `exit <value>`: %r" % stripped)


class BondEventChannelTests(unittest.TestCase):
    """B06 offline regression: non-zero bond-break events with matching
    callback and spool row counts must classify as CONSISTENT."""

    def _record(self, **kwargs):
        capture, _, _ = _load_capture_case()
        return capture.bond_event_channel_record(**kwargs)

    def test_bond_loss_with_matching_callback_and_file_rows_is_consistent(self):
        record = self._record(
            bond_callback_events=7,
            event_file_rows=7,
            initial_bonds=10248,
            final_bonds=10241,
        )
        self.assertEqual(record["status"], "CONSISTENT")
        self.assertEqual(record["lost_bonded_contacts"], 7)
        self.assertEqual(record["callback_events"], 7)
        self.assertEqual(record["event_file_rows"], 7)

    def test_callback_events_with_lost_spool_rows_is_file_write_mismatch(self):
        record = self._record(
            bond_callback_events=7,
            event_file_rows=6,
            initial_bonds=10248,
            final_bonds=10241,
        )
        self.assertEqual(record["status"], "FILE_WRITE_MISMATCH")

    def test_callback_events_with_empty_spool_is_file_write_mismatch(self):
        record = self._record(
            bond_callback_events=1,
            event_file_rows=0,
            initial_bonds=10248,
            final_bonds=10247,
        )
        self.assertEqual(record["status"], "FILE_WRITE_MISMATCH")

    def test_lost_bonds_without_callback_is_event_channel_inconsistent(self):
        record = self._record(
            bond_callback_events=0,
            event_file_rows=0,
            initial_bonds=10248,
            final_bonds=10241,
        )
        self.assertEqual(record["status"], "EVENT_CHANNEL_INCONSISTENT")
        self.assertEqual(record["lost_bonded_contacts"], 7)

    def test_no_lost_bonds_and_no_callback_is_no_bond_breaks(self):
        record = self._record(
            bond_callback_events=0,
            event_file_rows=0,
            initial_bonds=10248,
            final_bonds=10248,
        )
        self.assertEqual(record["status"], "NO_BOND_BREAKS")

    def test_missing_bond_counts_without_callback_is_no_events(self):
        record = self._record(
            bond_callback_events=0,
            event_file_rows=0,
            initial_bonds=-1,
            final_bonds=-1,
        )
        self.assertEqual(record["status"], "NO_EVENTS")
        self.assertIsNone(record["lost_bonded_contacts"])


class SegmentedSolveBudgetTests(unittest.TestCase):
    def test_infeasible_time_target_fails_fast(self) -> None:
        capture, _, _ = _load_capture_case(mech_age=0.001)
        result = {"segments": 1}
        with self.assertRaises(RuntimeError) as caught:
            capture._reject_infeasible_time_target(
                result,
                advanced=5000,
                initial=0.0,
                target=20.0,
                max_cycles=5000,
                max_segments=200,
            )
        self.assertIn("SEGMENTED_SOLVE_TARGET_INFEASIBLE", str(caught.exception))

    def test_feasible_time_target_is_allowed(self) -> None:
        capture, _, _ = _load_capture_case(mech_age=0.0011)
        result = {"segments": 1}
        self.assertIsNone(
            capture._reject_infeasible_time_target(
                result,
                advanced=5000,
                initial=0.0,
                target=0.1,
                max_cycles=5000,
                max_segments=200,
            )
        )


if __name__ == "__main__":
    unittest.main()
