"""Nominal sample cross-section shared by capture finalization and standardization.

The nominal engineering stress needs one declared area basis.  For a cylindrical
3D specimen the bounding box of the top-platen vertices is *not* the cross
section: a polygonal disk of radius ``r`` has a vertex extent of about
``2 r cos(pi/N)`` per axis, so the product over-estimates the area by roughly
``4/pi``.  That over-estimate biases every derived stress low.  Prefer the
confining side Wall radius when the side Wall is circular; fall back to the
vertex bounding box (and say so) when it is not.
"""
from __future__ import annotations

import math
from typing import Any


def _side_wall_radius(
    walls: list[dict[str, Any]],
    *,
    exclude: set[int],
    axis_index: int,
) -> tuple[float, float] | None:
    """Return ``(radius, relative_spread)`` of the circular side Wall, if any."""
    points: list[tuple[float, float]] = []
    for wall in walls:
        if int(wall["id"]) in exclude:
            continue
        for vertex in wall.get("vertices", []):
            position = vertex.get("position")
            if not isinstance(position, (list, tuple)) or len(position) < 3:
                continue
            coords = [float(position[index]) for index in range(3)]
            transverse = [coords[index] for index in range(3) if index != axis_index]
            points.append((transverse[0], transverse[1]))
    if len(points) < 8:
        return None
    center_x = sum(point[0] for point in points) / len(points)
    center_y = sum(point[1] for point in points) / len(points)
    radii = [
        math.hypot(point[0] - center_x, point[1] - center_y)
        for point in points
    ]
    mean = sum(radii) / len(radii)
    if mean <= 0.0:
        return None
    spread = (max(radii) - min(radii)) / mean
    return mean, spread


def sample_cross_section(
    walls: list[dict[str, Any]],
    *,
    top_id: int,
    bottom_id: int,
    axis_index: int,
    dimension: int = 3,
    circularity_tolerance: float = 0.02,
) -> dict[str, Any] | None:
    """Compute the declared cross-section area and its basis.

    Returns ``None`` when the top Wall has no usable transverse vertices.
    """
    top = next((wall for wall in walls if int(wall["id"]) == top_id), None)
    if top is None:
        return None
    spans: list[dict[str, Any]] = []
    for index in range(3):
        if index == axis_index:
            continue
        values = [
            float(vertex["position"][index])
            for vertex in top.get("vertices", [])
            if isinstance(vertex.get("position"), (list, tuple))
            and len(vertex["position"]) > index
        ]
        if values:
            extent = max(values) - min(values)
            if extent > 0:
                spans.append({"axis": "xyz"[index], "extent": extent})
    if dimension == 2:
        if len(spans) != 1:
            return None
        return {
            "area0": spans[0]["extent"],
            "area_kind": "unit_thickness_length",
            "area_basis": "top_wall_vertex_extent",
            "transverse_spans": spans,
            "side_wall_radius": None,
        }
    if len(spans) != 2:
        return None
    side = _side_wall_radius(
        walls,
        exclude={top_id, bottom_id},
        axis_index=axis_index,
    )
    if side is not None and side[1] <= circularity_tolerance:
        radius = side[0]
        return {
            "area0": math.pi * radius * radius,
            "area_kind": "cross_section_area",
            "area_basis": "side_wall_radius",
            "transverse_spans": spans,
            "side_wall_radius": radius,
        }
    return {
        "area0": spans[0]["extent"] * spans[1]["extent"],
        "area_kind": "cross_section_area",
        "area_basis": "vertex_bounding_box",
        "transverse_spans": spans,
        "side_wall_radius": None,
    }
