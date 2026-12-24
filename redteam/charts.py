"""Small static SVG bar charts, without a plotting dependency.

Paired horizontal bars (baseline, FinGuard) per model, one panel per measure, each with its
own scale. Every bar carries its value, so the figure can be read without the axis.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

COLORS = {"Baseline": "#f47230", "FinGuard": "#257de0"}
INK, MUTED, GRID, SURFACE = "#1f2328", "#59636e", "#d1d9e0", "#ffffff"
FONT = "system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
BAR, PAIR_GAP, GROUP = 14, 2, 52
LABELS, PANEL, PANEL_GAP, VALUE = 116, 220, 28, 58
TOP, BOTTOM = 112, 24


@dataclass(frozen=True)
class Bar:
    value: float | None  # None = not measured
    series: str  # a key of COLORS


@dataclass(frozen=True)
class Panel:
    title: str
    rows: dict[str, list[Bar]]
    unit: str  # % or $


def _label(value: float, unit: str) -> str:
    if unit == "$":
        return f"${value:,.2f}"
    return f"{value:.1f}%"


def _bar(x: float, y: float, width: float, color: str) -> str:
    """Square at the baseline, rounded at the data end."""
    if width < 1:  # zero stays visible as a hairline, without claiming a length
        return f'<rect x="{x}" y="{y}" width="1.5" height="{BAR}" fill="{color}"/>'
    r = min(4.0, width)
    return (
        f'<path fill="{color}" d="M{x} {y}h{width - r:.1f}a{r} {r} 0 0 1 {r} {r}'
        f'v{BAR - 2 * r}a{r} {r} 0 0 1 -{r} {r}h-{width - r:.1f}z"/>'
    )


def _text(x: float, y: float, text: str, size: int = 12, color: str = INK, extra: str = "") -> str:
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" {extra}>{escape(text)}</text>'


def render_panels(
    title: str, subtitle: str, panels: list[Panel], *, shared_scale: bool = False
) -> str:
    models = list(panels[0].rows)
    width = LABELS + len(panels) * PANEL + (len(panels) - 1) * PANEL_GAP + 24
    height = TOP + GROUP * len(models) + BOTTOM
    peaks = [
        max((b.value or 0.0 for bars in p.rows.values() for b in bars), default=0.0) for p in panels
    ]
    if shared_scale:
        peaks = [max(peaks)] * len(panels)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" font-family="{FONT}">',
        f"<title>{escape(title)}</title>",
        f'<rect width="{width}" height="{height}" fill="{SURFACE}"/>',
        _text(16, 28, title, 16, INK, 'font-weight="600"'),
        _text(16, 47, subtitle, 12, MUTED),
    ]
    x = 16
    for series, color in COLORS.items():
        parts.append(f'<rect x="{x}" y="60" width="10" height="10" rx="2" fill="{color}"/>')
        parts.append(_text(x + 15, 69, series, 12, INK))
        x += 92
    for i, panel in enumerate(panels):
        left = LABELS + i * (PANEL + PANEL_GAP)
        scale = (PANEL - VALUE) / peaks[i] if peaks[i] else 0.0
        parts.append(_text(left, TOP - 12, panel.title, 12, INK, 'font-weight="600"'))
        bottom = TOP + GROUP * len(models) - 10
        parts.append(f'<path d="M{left - 0.5} {TOP - 4}V{bottom}" stroke="{GRID}"/>')
        for j, model in enumerate(models):
            top = TOP + j * GROUP + 4
            if i == 0:
                y = top + BAR + PAIR_GAP / 2 + 4
                parts.append(_text(left - 10, y, model, 12, INK, 'text-anchor="end"'))
            for k, bar in enumerate(panel.rows[model]):
                y = top + k * (BAR + PAIR_GAP)
                if bar.value is None:
                    parts.append(_text(left + 5, y + 11, "not run", 12, MUTED))
                    continue
                length = bar.value * scale
                parts.append(_bar(left, y, length, COLORS[bar.series]))
                parts.append(
                    _text(left + max(length, 1.5) + 5, y + 11, _label(bar.value, panel.unit))
                )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"
