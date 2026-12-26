"""Deterministic offline SVG rendering for chart specifications.

The Viewer covers interaction; this module covers the non-browser case so a
publication figure exists without a Playwright/SVG export step.  It renders the
chart types the analyzer actually emits (line/scatter/area, dual-line, rose,
histogram, heatmap, correlation matrix) from ``chart_specs.json`` data and never
invents points.
"""
from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Any, Iterable

PALETTE = [
    "#c0392b", "#2471a3", "#1e8449", "#7d3c98",
    "#b9770e", "#117a65", "#5d6d7e",
]


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _finite(values: Iterable[Any]) -> list[float] | None:
    numbers: list[float] = []
    for value in values:
        try:
            numbers.append(float(value))
        except (TypeError, ValueError):
            numbers.append(float("nan"))
    return numbers if any(math.isfinite(value) for value in numbers) else None


def _tick(value: float) -> str:
    if value == 0:
        return "0"
    magnitude = abs(value)
    if magnitude >= 1.0e4 or magnitude < 1.0e-2:
        return f"{value:.2e}"
    if magnitude >= 100:
        return f"{value:.0f}"
    return f"{value:.4g}"


def _axis_label(spec: dict[str, Any], fallback: str = "") -> str:
    name = str(spec.get("name") or fallback or "").strip()
    unit = str(spec.get("unit") or "").strip()
    if not name:
        return unit if unit not in {"", "1", "-"} else fallback
    if not unit or unit in {"1", "-"} or unit.lower() == name.lower():
        return name
    return "%s (%s)" % (name, unit)


def _axes(
    width: int,
    height: int,
    title: str,
    xlabel: str,
    ylabel: str,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
) -> tuple[list[str], Any, Any, int, int, int, int]:
    ml, mr, mt, mb = 78, 24, 46, 54
    pw, ph = width - ml - mr, height - mt - mb
    if xmax == xmin:
        xmax = xmin + 1.0
    if ymax == ymin:
        ymax = ymin + 1.0

    def sx(value: float) -> float:
        return ml + (value - xmin) / (xmax - xmin) * pw

    def sy(value: float) -> float:
        return mt + ph - (value - ymin) / (ymax - ymin) * ph

    parts = [
        f'<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{width / 2}" y="26" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="14">{_esc(title)}</text>',
        f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" stroke="#333"/>',
        f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" stroke="#333"/>',
    ]
    for index in range(5):
        value = ymin + (ymax - ymin) * index / 4
        y = sy(value)
        parts.append(
            f'<line x1="{ml}" y1="{y:.1f}" x2="{ml + pw}" y2="{y:.1f}" stroke="#eeeeee"/>'
        )
        parts.append(
            f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-family="Consolas" font-size="10">{_esc(_tick(value))}</text>'
        )
    for index in range(5):
        value = xmin + (xmax - xmin) * index / 4
        x = sx(value)
        parts.append(
            f'<text x="{x:.1f}" y="{mt + ph + 18}" text-anchor="middle" '
            f'font-family="Consolas" font-size="10">{_esc(_tick(value))}</text>'
        )
    parts.append(
        f'<text x="{ml + pw / 2}" y="{height - 12}" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="11">{_esc(xlabel)}</text>'
    )
    parts.append(
        f'<text x="15" y="{mt + ph / 2}" text-anchor="middle" '
        f'transform="rotate(-90 15 {mt + ph / 2})" '
        f'font-family="Segoe UI,Arial" font-size="11">{_esc(ylabel)}</text>'
    )
    return parts, sx, sy, ml, mt, pw, ph


def _svg(width: int, height: int, body: list[str]) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">\n' + "\n".join(body) + "\n</svg>\n"
    )


def _bounds(series: list[list[float]], *, include_zero: bool = True) -> tuple[float, float]:
    values = [value for item in series for value in item if math.isfinite(value)]
    low, high = min(values), max(values)
    if include_zero:
        low, high = min(low, 0.0), max(high, 0.0)
    if low == high:
        high = low + 1.0
    return low, high * 1.02 if high > 0 else high


def _xy_chart(spec: dict[str, Any], width: int, height: int) -> str | None:
    x_spec, y_spec = spec.get("x") or {}, spec.get("y") or {}
    x = _finite(x_spec.get("data") or [])
    y = _finite(y_spec.get("data") or [])
    if x is None or y is None:
        return None
    count = min(len(x), len(y))
    pairs = [
        (x[index], y[index])
        for index in range(count)
        if math.isfinite(x[index]) and math.isfinite(y[index])
    ]
    if not pairs:
        return None
    xs = [pair[0] for pair in pairs]
    ys = [pair[1] for pair in pairs]
    xmin, xmax = _bounds([xs])
    ymin, ymax = _bounds([ys])
    title = str(spec.get("title") or spec.get("id"))
    xlabel = _axis_label(x_spec)
    ylabel = _axis_label(y_spec)
    parts, sx, sy, ml, mt, *_ = _axes(
        width, height, title, xlabel, ylabel,
        xmin, xmax, ymin, ymax,
    )
    palette_index = int(spec.get("case_id") or 0) % len(PALETTE)
    spec_color = str(spec.get("color") or "")
    color = spec_color if spec_color.startswith("#") else PALETTE[palette_index]
    parts.append(
        f'<line x1="{ml + 8}" y1="{mt + 10}" x2="{ml + 30}" y2="{mt + 10}" '
        f'stroke="{color}" stroke-width="2"/>'
    )
    parts.append(
        f'<text x="{ml + 36}" y="{mt + 13}" font-family="Segoe UI,Arial" '
        f'font-size="10" fill="#333">{_esc(ylabel)}</text>'
    )
    points = " ".join(f"{sx(px):.2f},{sy(py):.2f}" for px, py in pairs)
    if spec.get("type") == "scatter":
        parts.extend(
            f'<circle cx="{sx(px):.2f}" cy="{sy(py):.2f}" r="2.5" fill="{color}"/>'
            for px, py in pairs
        )
    else:
        if spec.get("type") == "area":
            baseline = sy(ymin)
            parts.append(
                f'<polygon fill="{color}" fill-opacity="0.18" stroke="none" '
                f'points="{sx(xs[0]):.2f},{baseline:.2f} {points} '
                f'{sx(xs[-1]):.2f},{baseline:.2f}"/>'
            )
        parts.append(
            f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{points}"/>'
        )
    return _svg(width, height, parts)


def _histogram(spec: dict[str, Any], width: int, height: int) -> str | None:
    bars: list[tuple[float, float, float]] = []
    bins = spec.get("bins")
    if isinstance(bins, list) and bins:
        for entry in bins:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("kind") or "INTERIOR").upper() != "INTERIOR":
                continue
            try:
                bars.append((
                    float(entry["lower"]),
                    float(entry["upper"]),
                    float(entry["count"]),
                ))
            except (KeyError, TypeError, ValueError):
                continue
    if not bars:
        counts = _finite(spec.get("counts") or [])
        edges = _finite(spec.get("edges") or [])
        if counts is None or edges is None or len(edges) != len(counts) + 1:
            return None
        bars = [
            (edges[index], edges[index + 1], counts[index])
            for index in range(len(counts))
        ]
    if not bars:
        return None
    xmin = min(bar[0] for bar in bars)
    xmax = max(bar[1] for bar in bars)
    unit = (spec.get("display") or {}).get("x", {}).get("unit") or spec.get("unit")
    value_label = str(spec.get("value_name") or "value")
    if unit and unit not in {"1", "-", "count"}:
        value_label = "%s (%s)" % (value_label, unit)
    color = PALETTE[int(spec.get("case_id") or 0) % len(PALETTE)]
    ymax = max(bar[2] for bar in bars) or 1.0
    if xmax == xmin:
        # A single discrete value has no interval width. Plot its frequency as a stem.
        count = sum(bar[2] for bar in bars)
        if not math.isfinite(count) or count <= 0 or not math.isfinite(xmin):
            return None
        pad = abs(xmin) * 0.1 or 1.0
        parts, sx, sy, *_ = _axes(
            width, height, str(spec.get("title") or spec.get("id")),
            value_label, "count", xmin - pad, xmax + pad, 0.0, count,
        )
        x, y = sx(xmin), sy(count)
        parts.append(
            f'<line x1="{x}" y1="{sy(0)}" x2="{x}" y2="{y}" stroke="{color}" stroke-width="3"/>'
            f'<circle cx="{x}" cy="{y}" r="5" fill="{color}"/>'
        )
        return _svg(width, height, parts)
    parts, sx, sy, ml, mt, pw, ph = _axes(
        width, height, str(spec.get("title") or spec.get("id")),
        value_label, "count", xmin, xmax, 0.0, ymax,
    )
    default_width = (xmax - xmin) * 0.02
    for lower, upper, count in bars:
        left, right = sx(lower), sx(upper)
        if right - left < 0.5:
            left -= default_width / 2
            right += default_width / 2
        top = sy(count)
        parts.append(
            f'<rect x="{left + 0.5:.2f}" y="{top:.2f}" width="{max(0.5, right - left - 1):.2f}" '
            f'height="{sy(0) - top:.2f}" fill="{color}" fill-opacity="0.65" stroke="{color}"/>'
        )
    return _svg(width, height, parts)


def _hex_mix(start: str, end: str, fraction: float) -> str:
    def _rgb(value: str) -> tuple[int, int, int]:
        text = value.strip().lstrip("#")
        if len(text) == 3:
            text = "".join(character * 2 for character in text)
        if len(text) != 6:
            return (60, 84, 136)
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)

    left, right = _rgb(start), _rgb(end)
    fraction = max(0.0, min(1.0, fraction))
    mixed = [
        int(round(left[index] + (right[index] - left[index]) * fraction))
        for index in range(3)
    ]
    return "rgb(%d,%d,%d)" % tuple(mixed)


def _heatmap(spec: dict[str, Any], width: int, height: int) -> str | None:
    x = _finite(spec.get("x") or [])
    y = _finite(spec.get("y") or [])
    z = spec.get("z")
    if x is None or y is None or not isinstance(z, list) or not z:
        return None
    try:
        matrix = [[float(value) if value is not None else math.nan for value in row] for row in z]
    except (TypeError, ValueError):
        return None
    rows, columns = len(matrix), max((len(row) for row in matrix), default=0)
    if not rows or not columns:
        return None
    flat = [value for row in matrix for value in row if math.isfinite(value)]
    if not flat:
        return None
    vmin, vmax = min(flat), max(flat)
    if vmin == vmax:
        vmax = vmin + 1.0
    ml, mr, mt, mb = 64, 92, 46, 54
    plot_w, plot_h = width - ml - mr, height - mt - mb
    cell_w, cell_h = plot_w / columns, plot_h / rows
    colors = spec.get("color") if isinstance(spec.get("color"), list) else []
    low_color = str(colors[0]) if colors else "#EAEEF5"
    high_color = str(colors[1]) if len(colors) > 1 else "#3C5488"
    x_values = [value for value in x if math.isfinite(value)]
    y_values = [value for value in y if math.isfinite(value)]
    xmin, xmax = (min(x_values), max(x_values)) if x_values else (0.0, 1.0)
    ymin, ymax = (min(y_values), max(y_values)) if y_values else (0.0, 1.0)
    unit_x = str((spec.get("display") or {}).get("x", {}).get("unit") or spec.get("x_unit") or "m")
    unit_y = str((spec.get("display") or {}).get("y", {}).get("unit") or spec.get("y_unit") or "m")
    x_name = str(spec.get("x_name") or "X")
    y_name = str(spec.get("y_name") or "Y")
    parts = [
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{width / 2}" y="26" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="14">'
        f'{_esc(spec.get("title") or spec.get("id"))}</text>',
    ]
    for row in range(rows):
        for column in range(columns):
            value = matrix[row][column]
            if not math.isfinite(value):
                continue
            fraction = (value - vmin) / (vmax - vmin)
            # row 0 is the lowest y bin; SVG y grows downward.
            left = ml + column * cell_w
            top = mt + (rows - 1 - row) * cell_h
            parts.append(
                f'<rect x="{left:.2f}" y="{top:.2f}" '
                f'width="{cell_w + 0.25:.2f}" height="{cell_h + 0.25:.2f}" '
                f'fill="{_hex_mix(low_color, high_color, fraction)}"/>'
            )
    parts.append(
        f'<rect x="{ml}" y="{mt}" width="{plot_w}" height="{plot_h}" '
        f'fill="none" stroke="#333"/>'
    )
    for index in range(5):
        value = xmin + (xmax - xmin) * index / 4
        x_pos = ml + plot_w * index / 4
        parts.append(
            f'<line x1="{x_pos:.1f}" y1="{mt + plot_h}" x2="{x_pos:.1f}" '
            f'y2="{mt + plot_h + 4}" stroke="#333"/>'
        )
        parts.append(
            f'<text x="{x_pos:.1f}" y="{mt + plot_h + 17}" text-anchor="middle" '
            f'font-family="Consolas" font-size="10">{_esc(_tick(value))}</text>'
        )
        y_value = ymin + (ymax - ymin) * index / 4
        y_pos = mt + plot_h - plot_h * index / 4
        parts.append(
            f'<line x1="{ml - 4}" y1="{y_pos:.1f}" x2="{ml}" y2="{y_pos:.1f}" stroke="#333"/>'
        )
        parts.append(
            f'<text x="{ml - 8}" y="{y_pos + 4:.1f}" text-anchor="end" '
            f'font-family="Consolas" font-size="10">{_esc(_tick(y_value))}</text>'
        )
    parts.append(
        f'<text x="{ml + plot_w / 2}" y="{height - 12}" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="11">'
        f'{_esc("%s (%s)" % (x_name, unit_x))}</text>'
    )
    parts.append(
        f'<text x="15" y="{mt + plot_h / 2}" text-anchor="middle" '
        f'transform="rotate(-90 15 {mt + plot_h / 2})" '
        f'font-family="Segoe UI,Arial" font-size="11">'
        f'{_esc("%s (%s)" % (y_name, unit_y))}</text>'
    )
    # Vertical colorbar with numeric scale.
    bar_x, bar_w = ml + plot_w + 24, 16
    steps = 24
    for index in range(steps):
        fraction = 1.0 - index / (steps - 1)
        top = mt + plot_h * index / steps
        parts.append(
            f'<rect x="{bar_x}" y="{top:.2f}" width="{bar_w}" '
            f'height="{plot_h / steps + 0.5:.2f}" '
            f'fill="{_hex_mix(low_color, high_color, fraction)}"/>'
        )
    parts.append(
        f'<rect x="{bar_x}" y="{mt}" width="{bar_w}" height="{plot_h}" '
        f'fill="none" stroke="#333"/>'
    )
    for fraction in (0.0, 0.5, 1.0):
        value = vmin + (vmax - vmin) * fraction
        y_pos = mt + plot_h * (1.0 - fraction)
        parts.append(
            f'<line x1="{bar_x + bar_w}" y1="{y_pos:.1f}" '
            f'x2="{bar_x + bar_w + 4}" y2="{y_pos:.1f}" stroke="#333"/>'
        )
        parts.append(
            f'<text x="{bar_x + bar_w + 7}" y="{y_pos + 4:.1f}" '
            f'font-family="Consolas" font-size="9">{_esc(_tick(value))}</text>'
        )
    count_label = str(spec.get("unit") or "count")
    parts.append(
        f'<text x="{bar_x + bar_w / 2}" y="{mt - 8}" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="9">{_esc(count_label)}</text>'
    )
    return _svg(width, height, parts)


def _correlation(spec: dict[str, Any], width: int, height: int) -> str | None:
    labels = spec.get("labels") or []
    values = spec.get("values")
    if not labels or not isinstance(values, list) or len(values) != len(labels):
        return None
    size = len(labels)
    cell = min((width - 140) / max(1, size), (height - 100) / max(1, size))
    ml, mt = 110, 44
    parts = [
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{width / 2}" y="24" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="14">'
        f'{_esc(spec.get("title") or spec.get("id"))}</text>',
    ]
    for row, row_values in enumerate(values):
        for column, raw in enumerate(row_values):
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            fraction = (value + 1.0) / 2.0
            red = int(255 * (1 - fraction))
            blue = int(255 * fraction)
            parts.append(
                f'<rect x="{ml + column * cell:.2f}" y="{mt + row * cell:.2f}" '
                f'width="{cell - 1:.2f}" height="{cell - 1:.2f}" '
                f'fill="rgb({red},{80},{blue})" fill-opacity="0.8"/>'
            )
            parts.append(
                f'<text x="{ml + column * cell + cell / 2:.2f}" '
                f'y="{mt + row * cell + cell / 2 + 3:.2f}" text-anchor="middle" '
                f'font-family="Consolas" font-size="8">{value:.2f}</text>'
            )
    for index, label in enumerate(labels[:size]):
        parts.append(
            f'<text x="{ml - 6}" y="{mt + index * cell + cell / 2 + 3:.2f}" '
            f'text-anchor="end" font-family="Segoe UI,Arial" font-size="9">'
            f'{_esc(str(label)[:18])}</text>'
        )
    return _svg(width, height, parts)


def _series_color(spec: dict[str, Any], series: dict[str, Any], index: int) -> str:
    for candidate in (series.get("color"), spec.get("color")):
        if isinstance(candidate, str) and candidate.startswith("#"):
            return candidate
    base = int(spec.get("case_id") or 0)
    return PALETTE[(base + index) % len(PALETTE)]


def _dual_line_chart(spec: dict[str, Any], width: int, height: int) -> str | None:
    x_spec = spec.get("x") or {}
    x = _finite(x_spec.get("data") or [])
    entries = spec.get("series") if isinstance(spec.get("series"), list) else []
    series: list[tuple[dict[str, Any], list[float], int]] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        values = _finite(entry.get("data") or [])
        if values is None or x is None:
            continue
        axis = entry.get("axis", index)
        try:
            axis_index = 0 if int(axis) == 0 else 1
        except (TypeError, ValueError):
            axis_index = 0 if index == 0 else 1
        series.append((entry, values[: len(x)], axis_index))
    if x is None or len(series) < 2:
        return None
    for axis_index in (0, 1):
        if not any(item[2] == axis_index for item in series):
            return None

    bounds: dict[int, tuple[float, float]] = {}
    for axis_index in (0, 1):
        values = [
            value
            for _, data, item_axis in series
            if item_axis == axis_index
            for value in data
            if math.isfinite(value)
        ]
        if not values:
            return None
        bounds[axis_index] = _bounds([values])

    ml, mr, mt, mb = 78, 72, 46, 54
    pw, ph = width - ml - mr, height - mt - mb
    xmin, xmax = _bounds([x])
    xlabel = _axis_label(x_spec)

    def sx(value: float) -> float:
        return ml + (value - xmin) / (xmax - xmin) * pw

    def sy(value: float, axis_index: int) -> float:
        ymin, ymax = bounds[axis_index]
        return mt + ph - (value - ymin) / (ymax - ymin) * ph

    title = str(spec.get("title") or spec.get("id"))
    parts = [
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{width / 2}" y="26" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="14">{_esc(title)}</text>',
        f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" stroke="#333"/>',
        f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" stroke="#333"/>',
        f'<line x1="{ml + pw}" y1="{mt}" x2="{ml + pw}" y2="{mt + ph}" stroke="#333"/>',
    ]
    left_min, left_max = bounds[0]
    for index in range(5):
        value = left_min + (left_max - left_min) * index / 4
        y = sy(value, 0)
        parts.append(
            f'<line x1="{ml}" y1="{y:.1f}" x2="{ml + pw}" y2="{y:.1f}" stroke="#eeeeee"/>'
        )
        parts.append(
            f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-family="Consolas" font-size="10">{_esc(_tick(value))}</text>'
        )
    right_min, right_max = bounds[1]
    for index in range(5):
        value = right_min + (right_max - right_min) * index / 4
        y = sy(value, 1)
        parts.append(
            f'<line x1="{ml + pw}" y1="{y:.1f}" x2="{ml + pw + 4}" y2="{y:.1f}" stroke="#333"/>'
        )
        parts.append(
            f'<text x="{ml + pw + 8}" y="{y + 4:.1f}" text-anchor="start" '
            f'font-family="Consolas" font-size="10">{_esc(_tick(value))}</text>'
        )
    for index in range(5):
        value = xmin + (xmax - xmin) * index / 4
        x_pos = sx(value)
        parts.append(
            f'<text x="{x_pos:.1f}" y="{mt + ph + 18}" text-anchor="middle" '
            f'font-family="Consolas" font-size="10">{_esc(_tick(value))}</text>'
        )
    parts.append(
        f'<text x="{ml + pw / 2}" y="{height - 12}" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="11">{_esc(xlabel)}</text>'
    )
    left_series = next(item for item in series if item[2] == 0)
    right_series = next(item for item in series if item[2] == 1)
    left_label = _axis_label(left_series[0])
    right_label = _axis_label(right_series[0])
    parts.append(
        f'<text x="15" y="{mt + ph / 2}" text-anchor="middle" '
        f'transform="rotate(-90 15 {mt + ph / 2})" '
        f'font-family="Segoe UI,Arial" font-size="11">{_esc(left_label)}</text>'
    )
    parts.append(
        f'<text x="{width - 14}" y="{mt + ph / 2}" text-anchor="middle" '
        f'transform="rotate(90 {width - 14} {mt + ph / 2})" '
        f'font-family="Segoe UI,Arial" font-size="11">{_esc(right_label)}</text>'
    )
    legend_y = mt + 12
    for index, (entry, data, axis_index) in enumerate(series):
        color = _series_color(spec, entry, index)
        points = " ".join(
            f"{sx(x[pos]):.2f},{sy(data[pos], axis_index):.2f}"
            for pos in range(len(data))
            if math.isfinite(x[pos]) and math.isfinite(data[pos])
        )
        if not points:
            return None
        parts.append(
            f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{points}"/>'
        )
        label = str(entry.get("name") or _axis_label(entry) or f"series {index + 1}")
        unit = str(entry.get("unit") or "").strip()
        if unit and unit not in {"1", "-"} and unit.lower() != label.lower():
            label = "%s (%s)" % (label, unit)
        legend_x = ml + 10 + index * 190
        parts.append(
            f'<line x1="{legend_x}" y1="{legend_y}" x2="{legend_x + 22}" y2="{legend_y}" '
            f'stroke="{color}" stroke-width="2"/>'
        )
        parts.append(
            f'<text x="{legend_x + 28}" y="{legend_y + 3.5}" '
            f'font-family="Segoe UI,Arial" font-size="10" fill="#333">{_esc(label)}</text>'
        )
    return _svg(width, height, parts)


def _rose_chart(spec: dict[str, Any], width: int, height: int) -> str | None:
    angles = _finite(spec.get("angles") or [])
    if angles is None:
        return None
    finite = [value % 360.0 for value in angles if math.isfinite(value)]
    if not finite:
        return None
    bins = 12
    bin_width = 360.0 / bins
    counts = [0] * bins
    for value in finite:
        index = int(value // bin_width)
        counts[min(index, bins - 1)] += 1
    peak = max(counts)
    if peak <= 0:
        return None
    cx, cy = width / 2, height / 2 + 12
    radius = min(width, height) / 2 - 64
    if radius <= 20:
        return None
    color = _series_color(spec, {}, 0)
    title = str(spec.get("title") or spec.get("id"))
    parts = [
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{width / 2}" y="26" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="14">{_esc(title)}</text>',
    ]
    for fraction in (0.25, 0.5, 0.75, 1.0):
        ring = radius * fraction
        parts.append(
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{ring:.2f}" '
            f'fill="none" stroke="#dddddd" stroke-width="1"/>'
        )
    for index in range(bins):
        start_compass = index * bin_width
        end_compass = (index + 1) * bin_width
        start_rad = math.radians(90.0 - start_compass)
        end_rad = math.radians(90.0 - end_compass)
        parts.append(
            f'<line x1="{cx:.2f}" y1="{cy:.2f}" '
            f'x2="{cx + radius * math.cos(start_rad):.2f}" '
            f'y2="{cy - radius * math.sin(start_rad):.2f}" '
            f'stroke="#dddddd" stroke-width="1"/>'
        )
        count = counts[index]
        if count <= 0:
            continue
        wedge_radius = radius * count / peak
        x1 = cx + wedge_radius * math.cos(start_rad)
        y1 = cy - wedge_radius * math.sin(start_rad)
        x2 = cx + wedge_radius * math.cos(end_rad)
        y2 = cy - wedge_radius * math.sin(end_rad)
        parts.append(
            f'<path d="M {cx:.2f} {cy:.2f} L {x1:.2f} {y1:.2f} '
            f'A {wedge_radius:.2f} {wedge_radius:.2f} 0 0 1 {x2:.2f} {y2:.2f} Z" '
            f'fill="{color}" fill-opacity="0.72" stroke="{color}" stroke-width="0.8"/>'
        )
    for compass, label in ((0, "0"), (90, "90"), (180, "180"), (270, "270")):
        rad = math.radians(90.0 - compass)
        lx = cx + (radius + 18) * math.cos(rad)
        ly = cy - (radius + 18) * math.sin(rad)
        parts.append(
            f'<text x="{lx:.1f}" y="{ly + 3.5:.1f}" text-anchor="middle" '
            f'font-family="Consolas" font-size="10">{label}</text>'
        )
    parts.append(
        f'<text x="{width / 2}" y="{height - 12}" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="10" fill="#555">'
        f'n = {len(finite)} · bin = {int(bin_width)}° · peak = {peak}</text>'
    )
    return _svg(width, height, parts)


def render_chart_spec(spec: dict[str, Any], width: int = 640, height: int = 420) -> str | None:
    chart_type = str(spec.get("type") or "")
    if chart_type in {"line", "scatter", "area"}:
        return _xy_chart(spec, width, height)
    if chart_type == "dual-line":
        return _dual_line_chart(spec, width, height)
    if chart_type == "rose":
        return _rose_chart(spec, width, height)
    if chart_type == "histogram":
        return _histogram(spec, width, height)
    if chart_type == "heatmap":
        return _heatmap(spec, width, height)
    if chart_type == "correlation":
        return _correlation(spec, width, height)
    return None


def _panel_id(chart_id: str) -> str:
    return "".join(
        character if character.isalnum() or character in {"-", "_"} else "_"
        for character in chart_id
    )


def compose_figure(specs: list[dict[str, Any]], path: Path, *, columns: int = 2) -> dict[str, Any]:
    rendered: list[tuple[str, str]] = []
    skipped: list[dict[str, str]] = []
    for spec in specs:
        svg = render_chart_spec(spec)
        if svg is None:
            skipped.append({
                "id": str(spec.get("id")),
                "reason": "UNSUPPORTED_OR_EMPTY_CHART",
            })
            continue
        rendered.append((str(spec.get("id")), svg))
    if not rendered:
        return {"status": "NOT_GENERATED", "rendered": [], "skipped": skipped}
    panel_w, panel_h = 480, 320
    rows = math.ceil(len(rendered) / columns)
    width, height = panel_w * columns, panel_h * rows
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    for index, (chart_id, svg) in enumerate(rendered):
        row, column = divmod(index, columns)
        inner = svg.split(">", 1)[1].rsplit("</svg>", 1)[0]
        parts.append(
            f'<svg x="{column * panel_w}" y="{row * panel_h}" '
            f'width="{panel_w}" height="{panel_h}" '
            f'viewBox="0 0 640 420" preserveAspectRatio="xMidYMid meet">'
            f'{inner}</svg>'
        )
        parts.append(
            f'<text x="{column * panel_w + 12}" y="{row * panel_h + 14}" '
            f'font-family="Consolas" font-size="9" fill="#666">'
            f'{_esc(_panel_id(chart_id))}</text>'
        )
    parts.append("</svg>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return {
        "status": "GENERATED",
        "path": str(path),
        "panel_count": len(rendered),
        "skipped": skipped,
        "renderer": "STATIC_SVG_NO_BROWSER",
        "verification": "NOT_VERIFIED",
    }
