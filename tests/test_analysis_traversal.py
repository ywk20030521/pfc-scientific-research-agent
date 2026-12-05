from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(
    0,
    str(ROOT / "skills" / "pfc-scientific-visualization" / "scripts"),
)

from analysis import engine  # noqa: E402


def _reference_position_history(
    arrays: dict[str, np.ndarray],
) -> tuple[np.ndarray, list[np.ndarray]]:
    ids = arrays["ball_id"]
    xyz = arrays["ball_xyz"]
    frame_index = arrays["ball_frame_index"]
    first_seen: dict[int, np.ndarray] = {}
    displacement = np.full(xyz.shape, np.nan, dtype=np.float64)
    distance = np.full(xyz.shape[0], np.nan, dtype=np.float64)
    for row, (entity_id, position, frame) in enumerate(zip(ids, xyz, frame_index)):
        key = int(entity_id)
        if key not in first_seen:
            first_seen[key] = position.copy()
        delta = position - first_seen[key]
        displacement[row] = delta
        distance[row] = float(np.linalg.norm(delta))
    per_frame = [np.asarray([], dtype=np.float64) for _ in range(len(arrays["cycle"]))]
    for row, frame in enumerate(frame_index):
        per_frame[int(frame)] = np.append(per_frame[int(frame)], distance[row])
    return displacement, per_frame


def _reference_velocity(
    arrays: dict[str, np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    ids = arrays["ball_id"]
    xyz = arrays["ball_xyz"]
    frame_index = arrays["ball_frame_index"]
    times = arrays["mechanical_time_total"]
    velocity = np.full(xyz.shape, np.nan, dtype=np.float64)
    speed = np.full(xyz.shape[0], np.nan, dtype=np.float64)
    by_id: dict[int, list[tuple[int, int]]] = {}
    for row, (entity_id, frame) in enumerate(zip(ids, frame_index)):
        by_id.setdefault(int(entity_id), []).append((row, int(frame)))
    for observations in by_id.values():
        observations.sort(key=lambda item: item[1])
        for (left_row, left_frame), (right_row, right_frame) in zip(
            observations, observations[1:]
        ):
            dt = float(times[right_frame] - times[left_frame])
            if dt <= 0:
                continue
            value = (xyz[right_row] - xyz[left_row]) / dt
            velocity[right_row] = value
            speed[right_row] = float(np.linalg.norm(value))
    return velocity, speed


def _reference_acceleration(
    velocity: np.ndarray,
    arrays: dict[str, np.ndarray],
) -> np.ndarray:
    ids = arrays["ball_id"]
    frame_index = arrays["ball_frame_index"]
    times = arrays["mechanical_time_total"]
    acceleration = np.full(velocity.shape, np.nan, dtype=np.float64)
    by_id: dict[int, list[tuple[int, int]]] = {}
    for row, (entity_id, frame) in enumerate(zip(ids, frame_index)):
        by_id.setdefault(int(entity_id), []).append((row, int(frame)))
    for observations in by_id.values():
        observations.sort(key=lambda item: item[1])
        for (left_row, left_frame), (right_row, right_frame) in zip(
            observations, observations[1:]
        ):
            if not np.all(np.isfinite(velocity[left_row])) or not np.all(
                np.isfinite(velocity[right_row])
            ):
                continue
            dt = float(times[right_frame] - times[left_frame])
            if dt > 0:
                acceleration[right_row] = (
                    velocity[right_row] - velocity[left_row]
                ) / dt
    return acceleration


def _fixture() -> dict[str, np.ndarray]:
    # Entities appear and disappear, one entity has two rows in the same frame,
    # and rows are not grouped by entity.
    return {
        "cycle": np.asarray([0, 1, 2, 3]),
        "ball_id": np.asarray([3, 1, 3, 2, 1, 1, 4, 2]),
        "ball_frame_index": np.asarray([0, 0, 1, 0, 1, 2, 3, 3]),
        "ball_xyz": np.asarray([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.5, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [1.5, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [9.0, 9.0, 9.0],
            [3.0, 0.0, 0.0],
        ]),
        "mechanical_time_total": np.asarray([0.0, 0.5, 1.0, 1.5]),
    }


class AnalysisTraversalTests(unittest.TestCase):
    def test_position_history_matches_reference(self) -> None:
        arrays = _fixture()
        expected_displacement, expected_frames = _reference_position_history(arrays)
        displacement, frames = engine._per_entity_position_history(arrays)
        np.testing.assert_allclose(displacement, expected_displacement, equal_nan=True)
        self.assertEqual(len(frames), len(expected_frames))
        for actual, expected in zip(frames, expected_frames):
            np.testing.assert_allclose(actual, expected, equal_nan=True)

    def test_velocity_matches_reference(self) -> None:
        arrays = _fixture()
        expected_velocity, expected_speed = _reference_velocity(arrays)
        velocity, speed = engine._entity_velocity(arrays)
        np.testing.assert_allclose(velocity, expected_velocity, equal_nan=True)
        np.testing.assert_allclose(speed, expected_speed, equal_nan=True)

    def test_acceleration_matches_reference(self) -> None:
        arrays = _fixture()
        velocity, _ = engine._entity_velocity(arrays)
        expected = _reference_acceleration(velocity, arrays)
        actual = engine._entity_acceleration(velocity, arrays)
        np.testing.assert_allclose(actual, expected, equal_nan=True)

    def test_entity_appearing_later_uses_its_first_observation(self) -> None:
        arrays = _fixture()
        displacement, _ = engine._per_entity_position_history(arrays)
        # Entity 4 first appears at row 6; its displacement must be zero there.
        np.testing.assert_allclose(displacement[6], [0.0, 0.0, 0.0])

    def test_single_observation_has_no_velocity(self) -> None:
        arrays = _fixture()
        velocity, speed = engine._entity_velocity(arrays)
        self.assertTrue(np.isnan(velocity[6]).all())
        self.assertTrue(np.isnan(speed[6]))


if __name__ == "__main__":
    unittest.main()
