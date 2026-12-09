"""Render the Exp 8 quality-cost figure with PDF vector primitives only."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import pymupdf
from exp8_hybrid import BLENDED, HYBRID, PAGEINDEX

BLUE = (0.12, 0.38, 0.66)
ORANGE = (0.77, 0.33, 0.10)
GREEN = (0.05, 0.49, 0.40)
RED = (0.70, 0.18, 0.18)
GRAY = (0.34, 0.38, 0.43)
DARK = (0.12, 0.18, 0.23)
GRID = (0.86, 0.89, 0.92)
WHITE = (1.0, 1.0, 1.0)
ARMS = (
    (BLENDED, "Blended", BLUE),
    (HYBRID, "Hybrid", GREEN),
    (PAGEINDEX, "PageIndex", ORANGE),
)
METRICS = (
    ("section_hit_at_5", "Section Hit@5"),
    ("cross_version_diff_f1", "Diff F1"),
    ("ghost_recall_rate", "Ghost rate"),
)


def label(page, x, y, value, *, align="left", size=8.5, bold=False, color=DARK):
    font = "hebo" if bold else "helv"
    width = pymupdf.get_text_length(value, fontname=font, fontsize=size)
    offset = {"left": 0, "center": width / 2, "right": width}[align]
    page.insert_text((x - offset, y), value, fontname=font, fontsize=size, color=color)
    return width


def text_overlap(page) -> list[tuple[str, str]]:
    boxes = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if text:
                boxes.append((text, pymupdf.Rect(line["bbox"])))
    hits = []
    for i, (left, a) in enumerate(boxes):
        for right, b in boxes[i + 1:]:
            inter = a & b
            if inter.width > 1 and inter.height > 1:
                hits.append((left, right))
    return hits


def _ticks(maximum: float) -> tuple[float, list[tuple[float, str]]]:
    if maximum <= 0:
        return 1.0, [(0, "0"), (1, "1")]
    step0 = 10 ** math.floor(math.log10(maximum / 4))
    step = next(k * step0 for k in (1, 2, 2.5, 5, 10) if k * step0 >= maximum / 4)
    count = math.ceil(maximum / step)
    return step * count, [(i * step, f"{i * step:g}") for i in range(count + 1)]


def _fmt(value: float) -> str:
    return "0" if value == 0 else f"{value:.2f}"


def render(
    summary: dict, scaling: dict, dest: Path, *,
    title: str | None = None, series_name: str = "Hybrid",
) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=920, height=560)
    kind = summary.get("cost_accounting", {}).get("token_kind", "offline_token_proxy")
    banner = (
        "OFFLINE token proxy (len/4). Not provider-reported tokens or an invoice."
        if kind != "provider_reported"
        else "Provider-reported tokens. account_invoice_verified is false."
    )
    label(
        page, 36, 32,
        title or "Exp 8 hybrid two-tier on the frozen Exp 5 questions",
        size=16, bold=True,
    )
    label(page, 36, 50, banner, size=9, color=RED if kind != "provider_reported" else DARK)
    page.draw_line((36, 62), (884, 62), color=GRID, width=0.8)

    _quality_panel(page, summary)
    _cost_panel(page, summary, scaling, series_name)
    label(
        page, 36, 538,
        "Ghost rate is the anti-ghost subset only. Diff F1 is the seven frozen change questions. "
        "N positions are equally spaced.",
        size=8, color=GRAY,
    )
    hits = text_overlap(page)
    if hits:
        doc.close()
        raise RuntimeError(f"Figure text overlaps: {hits[:6]}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dest)
    doc.close()


def _quality_panel(page, summary: dict) -> None:
    label(page, 36, 84, "Retrieval quality", size=11, bold=True)
    x0, y0, x1, y1 = 78, 150, 430, 390
    page.draw_rect((x0, y0, x1, y1), color=GRID, width=0.7)
    arms = summary.get("arms", {})
    ymax = 1.0
    for value in (i / 4 for i in range(5)):
        y = y1 - (y1 - y0) * value / ymax
        page.draw_line((x0, y), (x1, y), color=GRID, width=0.4)
        label(page, x0 - 8, y + 3, f"{value:.2f}", align="right", size=8, color=GRAY)
    group_w = (x1 - x0) / len(METRICS)
    bar_w = 22
    for metric_index, (key, title) in enumerate(METRICS):
        center = x0 + group_w * (metric_index + 0.5)
        label(page, center, y1 + 22, title, align="center", size=8)
        for arm_index, (arm, _name, color) in enumerate(ARMS):
            raw = arms.get(arm, {}).get(key)
            if raw is None:
                continue
            value = min(float(raw), ymax)
            x = center + (arm_index - 1) * (bar_w + 4)
            top = y1 - (y1 - y0) * value / ymax
            page.draw_rect(
                (x - bar_w / 2, top, x + bar_w / 2, y1), color=color, fill=color, width=0.4,
            )
        for arm_index, (arm, _name, color) in enumerate(ARMS):
            raw = arms.get(arm, {}).get(key)
            if raw is None:
                continue
            label(page, center, y1 + 40 + arm_index * 13, _fmt(float(raw)), align="center", size=8, color=color)
    legend_x = 78
    for _arm, name, color in ARMS:
        page.draw_rect((legend_x, 96, legend_x + 10, 106), color=color, fill=color, width=0.3)
        width = label(page, legend_x + 14, 105, name, size=8)
        legend_x += width + 28


def _cost_panel(page, summary: dict, scaling: dict, series_name: str = "Hybrid") -> None:
    label(page, 500, 84, "Query tokens against corpus size", size=11, bold=True)
    levels = scaling.get("levels", {})
    sizes = [int(key) for key in levels]
    series = {
        arm: [float(levels[str(size)].get(arm, {}).get("query_llm_tokens_mean") or 0) for size in sizes]
        for arm, _name, _color in ARMS if arm != BLENDED
    }
    peak = max([value for values in series.values() for value in values], default=1)
    ymax, ticks = _ticks(peak * 1.05)
    x0, y0, x1, y1 = 590, 128, 860, 360
    page.draw_rect((x0, y0, x1, y1), color=GRID, width=0.7)
    for value, name in ticks:
        y = y1 - (y1 - y0) * value / ymax
        page.draw_line((x0, y), (x1, y), color=GRID, width=0.4)
        label(page, x0 - 8, y + 3, name, align="right", size=8, color=GRAY)
    legend_x = 590
    for arm, name, color in ARMS:
        if arm not in series:
            continue
        page.draw_line((legend_x, 108), (legend_x + 16, 108), color=color, width=1.6)
        width = label(page, legend_x + 20, 112, name, size=8)
        legend_x += width + 28
    if not sizes:
        label(page, (x0 + x1) / 2, (y0 + y1) / 2, "No scaling rows", align="center", color=GRAY)
        return
    span = max(len(sizes) - 1, 1)
    for arm, _name, color in ARMS:
        if arm not in series:
            continue
        coords = []
        for index, value in enumerate(series[arm]):
            x = x0 + (x1 - x0) * index / span
            y = y1 - (y1 - y0) * min(value, ymax) / ymax
            coords.append((x, y))
        if len(coords) > 1:
            page.draw_polyline(coords, color=color, width=1.6)
        for point in coords:
            page.draw_circle(point, 3.2, color=color, fill=WHITE, width=1.3)
    for index, size in enumerate(sizes):
        x = x0 + (x1 - x0) * index / span
        label(page, x, y1 + 16, str(size), align="center", size=8)
    label(page, (x0 + x1) / 2, y1 + 32, "Corpus size N", align="center", size=8)
    table_y = y1 + 52
    label(page, 500, table_y, series_name, size=8, color=GREEN)
    label(page, 500, table_y + 14, "PageIndex", size=8, color=ORANGE)
    for index, size in enumerate(sizes):
        x = x0 + (x1 - x0) * index / span
        label(page, x, table_y, f"{series[HYBRID][index]:.0f}", align="center", size=8)
        label(page, x, table_y + 14, f"{series[PAGEINDEX][index]:.0f}", align="center", size=8)
    ratio = summary.get("cost_accounting", {}).get("query_token_ratio_vs_pageindex", {}).get(HYBRID)
    ratio_text = "n/a" if ratio is None else f"{ratio:.1%} of PageIndex query tokens"
    label(
        page, 500, table_y + 32,
        f"Main-set {series_name} mean is {ratio_text}.", size=8, color=GRAY,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    summary = json.loads((args.evidence / "summary.json").read_text())
    scaling = json.loads((args.evidence / "scaling.json").read_text())
    render(summary, scaling, args.evidence / "exp8_pareto.pdf")


if __name__ == "__main__":
    main()
