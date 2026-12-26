"""Deterministic offline SVG rendering for chart specifications.

The Viewer covers interaction; this module covers the non-browser case so a
publication figure exists without a Playwright/SVG export step.  It renders the
chart types the analyzer actually emits (line/scatter/area, histogram, heatmap,
correlation matrix) from ``chart_specs.json`` data and never invents points.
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
    ml, mr, mt, mb = 64, 24, 42, 48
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
        f'<text x="{width / 2}" y="24" text-anchor="middle" '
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
            f'<text x="{ml - 6}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-family="Consolas" font-size="10">{value:.4g}</text>'
        )
    for index in range(5):
        value = xmin + (xmax - xmin) * index / 4
        x = sx(value)
        parts.append(
            f'<text x="{x:.1f}" y="{mt + ph + 16}" text-anchor="middle" '
            f'font-family="Consolas" font-size="10">{value:.4g}</text>'
        )
    parts.append(
        f'<text x="{ml + pw / 2}" y="{height - 12}" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="11">{_esc(xlabel)}</text>'
    )
    parts.append(
        f'<text x="16" y="{mt + ph / 2}" text-anchor="middle" '
        f'transform="rotate(-90 16 {mt + ph / 2})" '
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
    xlabel = "%s %s" % (x_spec.get("name", ""), x_spec.get("unit", ""))
    ylabel = "%s %s" % (y_spec.get("name", ""), y_spec.get("unit", ""))
    parts, sx, sy, *_ = _axes(
        width, height, title, xlabel.strip(), ylabel.strip(),
        xmin, xmax, ymin, ymax,
    )
    color = PALETTE[int(spec.get("case_id") or 0) % len(PALETTE)]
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
    ml, mt, plot = 56, 42, (width - 100, height - 100)
    cell_w, cell_h = plot[0] / columns, plot[1] / rows
    parts = [
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{width / 2}" y="24" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="14">'
        f'{_esc(spec.get("title") or spec.get("id"))}</text>',
    ]
    for row in range(rows):
        for column in range(columns):
            value = matrix[row][column]
            if not math.isfinite(value):
                continue
            fraction = (value - vmin) / (vmax - vmin)
            red = int(255 * fraction)
            blue = int(255 * (1 - fraction))
            parts.append(
                f'<rect x="{ml + column * cell_w:.2f}" y="{mt + row * cell_h:.2f}" '
                f'width="{cell_w + 0.5:.2f}" height="{cell_h + 0.5:.2f}" '
                f'fill="rgb({red},{60},{blue})" fill-opacity="0.75"/>'
            )
    parts.append(
        f'<text x="{ml + plot[0] / 2}" y="{height - 14}" text-anchor="middle" '
        f'font-family="Segoe UI,Arial" font-size="11">'
        f'x [{x[0]:.4g}, {x[-1]:.4g}]</text>'
    )
    parts.append(
        f'<text x="16" y="{mt + plot[1] / 2}" text-anchor="middle" '
        f'transform="rotate(-90 16 {mt + plot[1] / 2})" '
        f'font-family="Segoe UI,Arial" font-size="11">'
        f'y [{y[0]:.4g}, {y[-1]:.4g}]</text>'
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


def render_chart_spec(spec: dict[str, Any], width: int = 640, height: int = 420) -> str | None:
    chart_type = str(spec.get("type") or "")
    if chart_type in {"line", "scatter", "area"}:
        return _xy_chart(spec, width, height)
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
