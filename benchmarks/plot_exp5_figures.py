"""Render the Exp 5 quality and scaling figures as PDFs with vector primitives only."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import pymupdf
from exp5_metrics import PAGEINDEX

BLUE = (0.12, 0.38, 0.66)
ORANGE = (0.77, 0.33, 0.10)
GREEN = (0.05, 0.49, 0.40)
PURPLE = (0.46, 0.31, 0.61)
GRAY = (0.34, 0.38, 0.43)
DARK = (0.12, 0.18, 0.23)
GRID = (0.86, 0.89, 0.92)
WHITE = (1.0, 1.0, 1.0)
AUTO = "deltarag_routed_auto"
FORMAL = Path(__file__).resolve().parent / "evidence/exp5-tree-vs-pageindex-2026-12-07"
STYLES = {
    "flat_hybrid": ("Flat hybrid", GRAY, "square"),
    "deltarag_toc_hybrid": ("TOC hybrid", GREEN, "triangle"),
    AUTO: ("Routed auto", BLUE, "circle"),
    "deltarag_routed_blended": ("Routed blended", PURPLE, "diamond"),
    PAGEINDEX: ("PageIndex style / version-aware", ORANGE, "cross"),
}


def label(page, x, y, value, *, align="left", size=8.5, bold=False, color=DARK, rotate=0):
    font = "hebo" if bold else "helv"
    width = pymupdf.get_text_length(value, fontname=font, fontsize=size)
    offset = {"left": 0, "center": width / 2, "right": width}[align]
    page.insert_text((x - offset, y), value, fontname=font, fontsize=size, color=color, rotate=rotate)


def marker(page, point, shape, color, r=4):
    x, y = point
    if shape == "circle":
        page.draw_circle(point, r, color=color, fill=WHITE, width=1.7)
    elif shape == "square":
        page.draw_rect((x - r, y - r, x + r, y + r), color=color, fill=WHITE, width=1.7)
    elif shape == "cross":
        for sign in (-1, 1):
            page.draw_line((x - r, y - sign * r), (x + r, y + sign * r), color=color, width=1.7)
    else:
        offsets = (
            [(0, -r), (r, r), (-r, r)] if shape == "triangle"
            else [(0, -r), (r, 0), (0, r), (-r, 0)]
        )
        page.draw_polyline([(x + a, y + b) for a, b in offsets],
                           color=color, fill=WHITE, width=1.7, closePath=True)


@dataclass(frozen=True)
class Axis:
    page: pymupdf.Page
    box: tuple[float, float, float, float]
    xmax: float
    ymax: float
    xform: str = "linear"

    def x(self, value):
        if self.xform == "log1p":
            value = math.log1p(value)
        return self.box[0] + (self.box[2] - self.box[0]) * value / self.xmax

    def y(self, value):
        return self.box[3] - (self.box[3] - self.box[1]) * value / self.ymax

    def draw(self, title, xname, yname, xticks, yticks):
        x0, y0, x1, y1 = self.box
        self.page.draw_rect(self.box, color=GRID, width=.7)
        label(self.page, x0, y0 - 11, title, bold=True, size=10)
        label(self.page, (x0 + x1) / 2, y1 + 27, xname, align="center")
        width = pymupdf.get_text_length(yname, fontsize=8.5)
        label(self.page, x0 - 38, (y0 + y1 + width) / 2, yname, rotate=90)
        for value, name in yticks:
            y = self.y(value)
            self.page.draw_line((x0, y), (x1, y), color=GRID, width=.5)
            label(self.page, x0 - 7, y + 3, name, align="right", size=8)
        for value, name in xticks:
            x = self.x(value)
            label(self.page, x, y1 + 13, name, align="center", size=8)


def _range(maximum: float, minimum: float = 1) -> tuple[float, list[tuple[float, str]]]:
    peak = max(maximum, minimum)
    step0 = 10 ** math.floor(math.log10(peak / 4))
    step = next(k * step0 for k in (1, 2, 2.5, 5, 10) if k * step0 >= peak / 4)
    n = math.ceil(peak / step)
    return step * n, [(i * step, f"{i * step:g}") for i in range(n + 1)]


def _cost_range(values):
    upper = max(values, default=0)
    if upper <= 0:
        return 1.0, [(0, "0")]
    ticks = {0.0}
    for p in range(math.floor(math.log10(upper)) - 1, math.ceil(math.log10(upper)) + 1):
        ticks.update(float(m * 10 ** p) for m in (1, 2, 5) if upper / 50 <= m * 10 ** p <= upper * 1.1)
    selected = sorted(ticks)
    maximum = math.log1p(max(upper, selected[-1])) * 1.1
    transform_ticks = []
    for value in selected:
        if not transform_ticks or math.log1p(value) - math.log1p(transform_ticks[-1][0]) > .14 * maximum:
            transform_ticks.append((value, f"{value:g}"))
    return maximum, transform_ticks


def _header(page, title, subtitle):
    label(page, 32, 31, title, size=18, bold=True)
    label(page, 32, 49, subtitle, size=9, color=GRAY)
    page.draw_line((32, 59), (page.rect.width - 32, 59), color=GRID, width=.7)


def _legend(page, arms, x, y):
    for arm in arms:
        title, color, shape = STYLES[arm]
        marker(page, (x, y - 3), shape, color, 3.1)
        label(page, x + 9, y, title, size=8.2)
        x += 24 + pymupdf.get_text_length(title, fontsize=8.2)


def _front(axis: Axis, points: list[tuple[float, float]]) -> None:
    front = []
    for x in sorted({x for x, _ in points}):
        high = max(y for a, y in points if a == x)
        if not front or high > front[-1][1]:
            front.append((x, high))
    for (x0, y0), (x1, y1) in pairwise(front):
        axis.page.draw_line((axis.x(x0), axis.y(y0)), (axis.x(x1), axis.y(y1)),
                            color=GRAY, dashes="[3 2] 0", width=.9)


def accuracy(summary: dict, target: Path, offline: bool) -> None:
    arms = summary["arms"]
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=760, height=517)
        sub = "OFFLINE SELF-CHECK / local surrogates, no provider charges" if offline else (
            "Version-aware primary arms / exact physical citations / higher quality is better"
        )
        _header(page, "Exp 5 | Retrieval quality, query cost and latency", sub)
        _legend(page, STYLES, 43, 82)
        for row, (metric, title) in enumerate((
            ("page_recall_at_5", "Page recall @5"), ("section_hit_at_5", "Section hit @5"),
        )):
            for col, (measure, axis_title) in enumerate((
                ("cost_per_1k_queries_cny", "CNY / 1,000 queries (log1p)"),
                ("query_latency_p50_ms", "Query latency P50 (ms)"),
            )):
                points = [(arms[a][measure], arms[a][metric]) for a in STYLES]
                max_x, x_ticks = (
                    _cost_range([v[0] for v in points]) if col == 0
                    else _range(max(v[0] for v in points) * 1.06)
                )
                x0, y0 = 78 + 370 * col, 120 + 175 * row
                axis = Axis(page, (x0, y0, x0 + 274, y0 + 115), max_x, 1.02,
                            "log1p" if col == 0 else "linear")
                axis.draw(title, axis_title, "Quality (%)", x_ticks,
                          [(0, "0"), (.25, "25"), (.5, "50"), (.75, "75"), (1, "100")])
                _front(axis, points)
                for arm, (x, y) in zip(STYLES, points, strict=True):
                    _, color, shape = STYLES[arm]
                    marker(page, (axis.x(x), axis.y(y)), shape, color)
        label(page, 32, 479, "DeltaRAG arms use 0 LLM tokens. Embedding and reranking are priced in live mode.",
              size=8, color=GRAY)
        label(page, 32, 494, "Dashed segments connect nondominated observed points. Diff questions contribute to the cost and latency estimates.",
              size=8, color=GRAY)
        pdf.save(target, deflate=True)


def scaling(scale: dict, target: Path, offline: bool) -> None:
    levels = scale["levels"]
    sizes = sorted(int(key) for key in levels)
    x_ticks = list(enumerate(map(str, sizes)))
    xmax = max(1, len(sizes) - 1)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=774, height=363)
        _header(
            page, "Exp 5 | Scaling the document corpus",
            "OFFLINE SELF-CHECK / token proxies and local wall times" if offline
            else "Matched query sample / end-to-end document routing and citation",
        )
        _legend(page, (AUTO, PAGEINDEX), 43, 82)
        for col, metric, caption, yname in (
            (0, "query_llm_tokens_mean", "A  |  Query token usage", "Mean LLM tokens / query"),
            (1, "query_latency_p50_ms", "B  |  Query latency and cost", "P50 latency (ms)"),
        ):
            series = {a: [levels[str(n)][a][metric] for n in sizes] for a in (AUTO, PAGEINDEX)}
            ymax, yticks = _range(max(max(s) for s in series.values()) * 1.075)
            x0 = 80 + 362 * col
            axis = Axis(page, (x0, 119, x0 + 267, 258), xmax, ymax)
            axis.draw(caption, "Corpus size (documents)", yname, x_ticks, yticks)
            for arm in (AUTO, PAGEINDEX):
                _, color, shape = STYLES[arm]
                coords = [(axis.x(i), axis.y(value)) for i, value in enumerate(series[arm])]
                if len(coords) > 1:
                    page.draw_polyline(coords, color=color, width=1.6)
                for point in coords:
                    marker(page, point, shape, color, 3.6)
            if col == 1:
                costs = {a: [levels[str(n)][a]["cost_per_1k_queries_cny"] for n in sizes]
                         for a in (AUTO, PAGEINDEX)}
                max_cost, ticks = _range(max(max(s) for s in costs.values()) * 1.075)
                cost_axis = Axis(page, axis.box, xmax, max_cost)
                for value, name in ticks:
                    label(page, axis.box[2] + 6, cost_axis.y(value) + 3, name, size=7.8)
                label(page, 752, 225, "CNY / 1,000 queries", rotate=90, size=8)
                for arm, values in costs.items():
                    _, color, _ = STYLES[arm]
                    coordinates = [(axis.x(i), cost_axis.y(v)) for i, v in enumerate(values)]
                    if len(coordinates) > 1:
                        page.draw_polyline(coordinates, color=color, dashes="[3 2] 0", width=1.05)
                    for point in coordinates:
                        page.draw_circle(point, 2, color=color, width=.8)
        label(page, 32, 321, "Panel B uses solid lines for latency and dashed lines for cost (right axis).",
              size=8, color=GRAY)
        label(page, 32, 337, "N = 1 is target-conditioned. N > 5 includes PDF section reconstructions.",
              size=8, color=GRAY)
        pdf.save(target, deflate=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    opts = parser.parse_args()
    manifest = json.loads((opts.input_dir / "manifest.json").read_text())
    if manifest["status"] != "complete":
        parser.error("Figures require a complete experiment")
    out = opts.output_dir or opts.input_dir
    offline = manifest["mode"] == "offline"
    if offline and out.resolve().is_relative_to(FORMAL.resolve()):
        parser.error("Offline figures must use an offline output directory")
    out.mkdir(parents=True, exist_ok=True)
    accuracy(json.loads((opts.input_dir / "summary.json").read_text()),
             out / "exp5_accuracy_vs_cost_pareto.pdf", offline)
    scaling(json.loads((opts.input_dir / "scaling.json").read_text()),
            out / "exp5_multidoc_scaling.pdf", offline)
    print(f"Saved two vector figures in {out}")


if __name__ == "__main__":
    main()
