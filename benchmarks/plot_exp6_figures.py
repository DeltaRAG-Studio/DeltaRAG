"""Generate publication-grade pure-vector PDF figures for Exp 6 & Exp 1 PG Scale-Out.

Uses PyMuPDF (`pymupdf`) vector drawing primitives directly so it has zero dependency on
external plotting packages (matplotlib/seaborn) and runs cleanly in the base project venv.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf

# Colorblind-safe academic palette (normalized RGB 0..1)
C_BLUE = (0.122, 0.435, 0.545)
C_LBLUE = (0.353, 0.663, 0.769)
C_RED = (0.722, 0.290, 0.224)
C_DRED = (0.478, 0.110, 0.110)
C_ORANGE = (0.851, 0.510, 0.169)
C_GREEN = (0.180, 0.545, 0.341)
C_PURPLE = (0.478, 0.424, 0.616)
C_GRAY = (0.35, 0.35, 0.35)
C_GRID = (0.88, 0.88, 0.88)
C_AXIS = (0.20, 0.20, 0.20)
C_TEXT = (0.12, 0.12, 0.12)
C_WHITE = (1.0, 1.0, 1.0)


def _draw_marker(
    page: pymupdf.Page,
    x: float,
    y: float,
    kind: str,
    color: tuple[float, float, float],
    r: float = 3.0,
) -> None:
    if kind == "o":
        page.draw_circle((x, y), r, color=color, fill=color, width=0.6)
    elif kind == "s":
        page.draw_rect((x - r, y - r, x + r, y + r), color=color, fill=color, width=0.6)
    elif kind == "^":
        pts = [(x, y - r * 1.15), (x - r * 1.1, y + r), (x + r * 1.1, y + r), (x, y - r * 1.15)]
        page.draw_polyline(pts, color=color, fill=color, width=0.6, closePath=True)
    elif kind == "D":
        pts = [(x, y - r * 1.2), (x + r * 1.2, y), (x, y + r * 1.2), (x - r * 1.2, y), (x, y - r * 1.2)]
        page.draw_polyline(pts, color=color, fill=color, width=0.6, closePath=True)


def _draw_text_centered(
    page: pymupdf.Page,
    x: float,
    y: float,
    text: str,
    *,
    fontsize: float = 8.0,
    fontname: str = "helv",
    color: tuple[float, float, float] = C_TEXT,
) -> None:
    w = pymupdf.get_text_length(text, fontname=fontname, fontsize=fontsize)
    page.insert_text((x - w / 2.0, y), text, fontname=fontname, fontsize=fontsize, color=color)


def _draw_text_right(
    page: pymupdf.Page,
    x: float,
    y: float,
    text: str,
    *,
    fontsize: float = 7.5,
    fontname: str = "helv",
    color: tuple[float, float, float] = C_TEXT,
) -> None:
    w = pymupdf.get_text_length(text, fontname=fontname, fontsize=fontsize)
    page.insert_text((x - w, y), text, fontname=fontname, fontsize=fontsize, color=color)


def _draw_panel_frame(
    page: pymupdf.Page,
    rect: tuple[float, float, float, float],
    title: str,
    xlabel: str,
    ylabel: str,
    yticks: list[tuple[float, str]],
    ymin: float,
    ymax: float,
    *,
    log_y: bool = False,
) -> None:
    x0, y0, x1, y1 = rect

    def _y_map(val: float) -> float:
        if log_y:
            lo, hi = math.log10(ymin), math.log10(ymax)
            frac = (math.log10(max(ymin, val)) - lo) / max(1e-9, hi - lo)
        else:
            frac = (val - ymin) / max(1e-9, ymax - ymin)
        return y1 - frac * (y1 - y0)

    # Background + border
    page.draw_rect(rect, color=C_AXIS, fill=C_WHITE, width=0.8)
    _draw_text_centered(page, (x0 + x1) / 2.0, y0 - 8.0, title, fontsize=9.0, fontname="hebo")
    _draw_text_centered(page, (x0 + x1) / 2.0, y1 + 26.0, xlabel, fontsize=8.0)

    # Y-axis label (rotated 90 degrees CCW)
    yw = pymupdf.get_text_length(ylabel, fontname="helv", fontsize=8.0)
    page.insert_text(
        (x0 - 34.0, (y0 + y1) / 2.0 + yw / 2.0),
        ylabel,
        fontname="helv",
        fontsize=8.0,
        color=C_TEXT,
        rotate=90,
    )

    for val, lbl in yticks:
        yy = _y_map(val)
        if y0 <= yy <= y1:
            page.draw_line((x0, yy), (x1, yy), color=C_GRID, width=0.5)
            page.draw_line((x0 - 3, yy), (x0, yy), color=C_AXIS, width=0.7)
            _draw_text_right(page, x0 - 5.0, yy + 2.5, lbl, fontsize=7.2)


def _draw_legend(
    page: pymupdf.Page,
    x: float,
    y: float,
    items: list[tuple[str, tuple[float, float, float], str, str | None]],
    *,
    fontsize: float = 6.8,
    row_h: float = 10.5,
) -> None:
    """Draw a clean legend box. Each item: (label, color, marker_or_bar, dashes_or_None)."""
    max_w = max(pymupdf.get_text_length(lbl, fontname="helv", fontsize=fontsize) for lbl, *_ in items)
    box_w = 24.0 + max_w + 6.0
    box_h = len(items) * row_h + 6.0
    page.draw_rect((x, y, x + box_w, y + box_h), color=(0.82, 0.82, 0.82), fill=C_WHITE, width=0.5)
    for idx, (lbl, color, marker, dashes) in enumerate(items):
        yy = y + 7.5 + idx * row_h
        if marker == "bar":
            page.draw_rect((x + 5, yy - 3.5, x + 17, yy + 2.5), color=color, fill=color, width=0.4)
        else:
            page.draw_line(
                (x + 4, yy - 0.5), (x + 18, yy - 0.5), color=color, width=1.4, dashes=dashes
            )
            if marker:
                _draw_marker(page, x + 11, yy - 0.5, marker, color, r=2.2)
        page.insert_text((x + 22, yy + 2.0), lbl, fontname="helv", fontsize=fontsize, color=C_TEXT)


def plot_engine_ablation(sub_a: dict[str, Any], output: Path) -> None:
    """2x2 pure-vector PDF for Sub-Experiment A (FastCDC & CSR ablations)."""
    doc = pymupdf.open()
    page = doc.new_page(width=720, height=490)

    _draw_text_centered(
        page,
        360,
        20,
        "Exp 6A: Incremental Engine Controlled Ablations (FastCDC Chunking & CSR+Component Hungarian)",
        fontsize=10.5,
        fontname="hebo",
    )

    panels = [
        (56, 52, 344, 215),
        (410, 52, 698, 215),
        (56, 282, 344, 445),
        (410, 282, 698, 445),
    ]

    # --- Panel (a): FastCDC vs fixed windows on FIPS 203 English controlled edits ---
    rect = panels[0]
    x0, y0, x1, y1 = rect
    _draw_panel_frame(
        page,
        rect,
        "(a) FastCDC vs. Fixed Windows (FIPS 203 Edits)",
        "Edit position in document",
        "Exact reuse (%)",
        [(0, "0"), (25, "25"), (50, "50"), (75, "75"), (100, "100")],
        0.0,
        112.0,
    )
    controlled = sub_a["fastcdc_ablation"]["controlled_edits"]
    positions = ("head", "middle", "tail")
    pos_labels = ("Head (5%)", "Middle (50%)", "Tail (90%)")
    strats = (
        ("fastcdc", "FastCDC (DeltaRAG)", C_BLUE),
        ("fixed_900", "Fixed 900", C_RED),
        ("sliding_900_150", "Sliding 900/150", C_ORANGE),
        ("token_sliding", "Token Sliding", C_PURPLE),
    )
    grp_w = (x1 - x0) / 3.0
    bar_w = 14.0
    for pi, (pos, plbl) in enumerate(zip(positions, pos_labels, strict=True)):
        cx = x0 + grp_w * (pi + 0.5)
        _draw_text_centered(page, cx, y1 + 12.0, plbl, fontsize=7.6)
        for si, (sk, _slbl, col) in enumerate(strats):
            vals = [
                r["exact_reuse_ratio"] * 100.0
                for r in controlled
                if r["corpus"] == "fips203_en" and r["position"] == pos and r["strategy"] == sk
            ]
            val = float(np.mean(vals))
            bx = cx + (si - 1.5) * (bar_w + 1.5) - bar_w / 2.0
            by = y1 - (val / 112.0) * (y1 - y0)
            page.draw_rect((bx, by, bx + bar_w, y1), color=col, fill=col, width=0.4)
            if sk == "fastcdc":
                _draw_text_centered(
                    page, bx + bar_w / 2.0, by - 3.0, f"{val:.1f}%", fontsize=6.6, fontname="hebo", color=col
                )

    # --- Panel (b): BEIR SciFact 300-query retrieval stability ---
    rect = panels[1]
    x0, y0, x1, y1 = rect
    _draw_panel_frame(
        page,
        rect,
        "(b) BEIR SciFact (300 Queries) Retrieval Stability",
        "Retrieval metric",
        "Score (%)",
        [(55, "55"), (60, "60"), (65, "65"), (70, "70"), (75, "75"), (80, "80")],
        52.0,
        82.0,
    )
    sf = sub_a["fastcdc_ablation"]["retrieval_quality"]["scifact"]["metrics"]
    metrics = (("ndcg_at_10", "nDCG@10"), ("recall_at_10", "Recall@10"), ("mrr_at_10", "MRR@10"))
    grp_w = (x1 - x0) / 3.0
    for mi, (mk, mlbl) in enumerate(metrics):
        cx = x0 + grp_w * (mi + 0.5)
        _draw_text_centered(page, cx, y1 + 12.0, mlbl, fontsize=7.6)
        for si, (sk, _slbl, col) in enumerate(strats):
            val = sf[sk][mk] * 100.0
            bx = cx + (si - 1.5) * (bar_w + 1.5) - bar_w / 2.0
            by = y1 - ((val - 52.0) / 30.0) * (y1 - y0)
            page.draw_rect((bx, by, bx + bar_w, y1), color=col, fill=col, width=0.4)
            if sk == "fastcdc":
                _draw_text_centered(
                    page, bx + bar_w / 2.0, by - 3.0, f"{val:.1f}", fontsize=6.5, fontname="hebo", color=col
                )
    _draw_legend(
        page,
        x1 - 92,
        y0 + 5,
        [(lbl, col, "bar", None) for _, lbl, col in strats],
        fontsize=6.4,
        row_h=9.3,
    )

    # --- Panel (c): CSR + Component Hungarian vs Naive log-log latency ---
    rect = panels[2]
    x0, y0, x1, y1 = rect
    scale_rows = sub_a["csr_ablation"]["scale_gradient"]
    ns = [r["scale_n"] for r in scale_rows]
    ymin_c, ymax_c = 10.0, 1_000_000.0
    _draw_panel_frame(
        page,
        rect,
        "(c) Evolution Alignment Latency Scaling (Log-Log)",
        "Unmatched chunks per side (N = M)",
        "Median time (ms)",
        [(10, "10"), (100, "100"), (1000, "1k"), (10000, "10k"), (100000, "100k"), (1000000, "1M")],
        ymin_c,
        ymax_c,
        log_y=True,
    )
    lo_x, hi_x = math.log10(80.0), math.log10(5000.0)
    lo_y, hi_y = math.log10(ymin_c), math.log10(ymax_c)

    def _pt_c(n_val: float, t_val: float) -> tuple[float, float]:
        xx = x0 + (math.log10(n_val) - lo_x) / (hi_x - lo_x) * (x1 - x0)
        yy = y1 - (math.log10(max(ymin_c, t_val)) - lo_y) / (hi_y - lo_y) * (y1 - y0)
        return xx, yy

    for n_val in ns:
        xx, _ = _pt_c(n_val, ymin_c)
        page.draw_line((xx, y1), (xx, y1 + 3), color=C_AXIS, width=0.7)
        _draw_text_centered(page, xx, y1 + 12.0, f"{n_val:,}", fontsize=7.3)

    series_c = [
        ("Naive pairwise + full Hungarian", "naive_pairwise_full", C_RED, "s", None),
        ("CSR + full Hungarian", "csr_full_hungarian", C_ORANGE, "^", "[4 2] 0"),
        ("DeltaRAG (CSR + Comp. Hungarian)", "deltarag_csr_comp", C_BLUE, "o", None),
    ]
    for _lbl, key, col, mk, dashes in series_c:
        pts = [_pt_c(r["scale_n"], r[key]["median_ms"]) for r in scale_rows]
        page.draw_polyline(pts, color=col, width=1.6, dashes=dashes)
        for px, py in pts:
            _draw_marker(page, px, py, mk, col, r=2.7)
    for r in scale_rows:
        if r["scale_n"] in (500, 1000, 4000):
            px, py = _pt_c(r["scale_n"], r["deltarag_csr_comp"]["median_ms"])
            _draw_text_centered(
                page,
                px,
                py + 11.5,
                f"{r['speedup_vs_naive']:.0f}x",
                fontsize=7.2,
                fontname="hebo",
                color=C_BLUE,
            )
    _draw_legend(
        page,
        x0 + 6,
        y0 + 5,
        [(lbl, col, mk, dashes) for lbl, _, col, mk, dashes in series_c],
        fontsize=6.5,
        row_h=9.5,
    )

    # --- Panel (d): Peak tracemalloc memory vs scale ---
    rect = panels[3]
    x0, y0, x1, y1 = rect
    m_full = [r["csr_full_hungarian"]["peak_tracemalloc_mb"] for r in scale_rows]
    m_delta = [r["deltarag_csr_comp"]["peak_tracemalloc_mb"] for r in scale_rows]
    ymax_d = 500.0
    _draw_panel_frame(
        page,
        rect,
        "(d) Component Decomposition Peak Memory",
        "Unmatched chunks per side (N = M)",
        "Peak tracemalloc (MB)",
        [(0, "0"), (100, "100"), (200, "200"), (300, "300"), (400, "400"), (500, "500")],
        0.0,
        ymax_d,
    )

    def _pt_d(n_val: float, mb_val: float) -> tuple[float, float]:
        xx = x0 + (n_val / 4200.0) * (x1 - x0)
        yy = y1 - (mb_val / ymax_d) * (y1 - y0)
        return xx, yy

    for n_val in (500, 1000, 2000, 4000):
        xx, _ = _pt_d(n_val, 0.0)
        page.draw_line((xx, y1), (xx, y1 + 3), color=C_AXIS, width=0.7)
        _draw_text_centered(page, xx, y1 + 12.0, f"{n_val:,}", fontsize=7.3)

    pts_full = [_pt_d(n, m) for n, m in zip(ns, m_full, strict=True)]
    pts_delta = [_pt_d(n, m) for n, m in zip(ns, m_delta, strict=True)]
    page.draw_polyline(pts_full, color=C_ORANGE, width=1.6, dashes="[4 2] 0")
    page.draw_polyline(pts_delta, color=C_BLUE, width=1.8)
    for px, py in pts_full:
        _draw_marker(page, px, py, "^", C_ORANGE, r=2.7)
    for px, py in pts_delta:
        _draw_marker(page, px, py, "o", C_BLUE, r=2.7)
    # Direct savings callout at N=4000 cleanly in white space between curves
    _px_f, py_f = pts_full[-1]
    px_d, py_d = pts_delta[-1]
    page.draw_line((px_d - 6, py_f), (px_d - 6, py_d), color=C_BLUE, width=1.0, dashes="[2 2] 0")
    _draw_text_right(
        page,
        px_d - 10,
        py_d - 18.0,
        f"-{(1 - m_delta[-1] / m_full[-1]) * 100:.0f}% RAM ({m_full[-1]:.0f} -> {m_delta[-1]:.0f} MB)",
        fontsize=7.2,
        fontname="hebo",
        color=C_BLUE,
    )
    _draw_legend(
        page,
        x0 + 6,
        y0 + 5,
        [
            ("CSR + full dense Hungarian", C_ORANGE, "^", "[4 2] 0"),
            ("DeltaRAG (CSR + Comp. Hungarian)", C_BLUE, "o", None),
        ],
        fontsize=6.5,
        row_h=9.5,
    )

    doc.save(output)
    doc.close()


def plot_visual_dilution(sub_b: dict[str, Any], output: Path) -> None:
    """1x3 pure-vector PDF for Sub-Experiment B (High-Dilution Visual Reservation)."""
    doc = pymupdf.open()
    page = doc.new_page(width=760, height=275)

    _draw_text_centered(
        page,
        380,
        18,
        "Exp 6B: Modality-Stratified Visual Reservation under High Text Dilution (Exp 3 Frozen 216 Queries)",
        fontsize=10.0,
        fontname="hebo",
    )

    dils = sorted(int(k) for k in sub_b["dilutions"])
    has_rr = bool(sub_b.get("rerank_enabled"))
    panels = [
        (52, 48, 260, 224),
        (304, 48, 512, 224),
        (556, 48, 744, 224),
    ]
    x_labels = [
        (f"{d:,}", f"{sub_b['dilutions'][str(d)]['visual_share'] * 100:.1f}% vis") for d in dils
    ]
    arm_styles = [
        ("potas:r1", "PoTAS + r=1", C_BLUE, "o"),
        ("potas:r0", "PoTAS + r=0", C_LBLUE, "s"),
        ("rrf:r1", "Naive RRF + r=1", C_RED, "^"),
        ("rrf:r0", "Naive RRF + r=0", C_ORANGE, "D"),
    ]

    for panel_idx, (metric, title) in enumerate(
        (
            ("region_citation_hit_at_4", "(a) Region Citation Hit@4"),
            ("page_recall_at_4", "(b) Page Recall@4"),
        )
    ):
        rect = panels[panel_idx]
        x0, y0, x1, y1 = rect
        all_vals = []
        for d in dils:
            for pfx, *_ in arm_styles:
                all_vals.append(sub_b["dilutions"][str(d)]["arms"][f"{pfx}:rr0"][metric] * 100.0)
                if has_rr:
                    all_vals.append(sub_b["dilutions"][str(d)]["arms"][f"{pfx}:rr1"][metric] * 100.0)
        ymin = max(0.0, math.floor((min(all_vals) - 6.0) / 10.0) * 10.0)
        ymax = min(100.0, math.ceil((max(all_vals) + 6.0) / 10.0) * 10.0)
        ticks = [(v, f"{int(v)}") for v in np.linspace(ymin, ymax, 5)]
        _draw_panel_frame(
            page, rect, title, "Injected background text chunks", "Score (%)", ticks, ymin, ymax
        )

        def _pt(idx: int, val: float, _x0=x0, _x1=x1, _y0=y0, _y1=y1, _ymin=ymin, _ymax=ymax) -> tuple[float, float]:
            xx = _x0 + 16.0 + (idx / max(1, len(dils) - 1)) * (_x1 - _x0 - 32.0)
            yy = _y1 - (val - _ymin) / max(1e-9, _ymax - _ymin) * (_y1 - _y0)
            return xx, yy

        for i, (l1, l2) in enumerate(x_labels):
            xx, _ = _pt(i, ymin)
            page.draw_line((xx, y1), (xx, y1 + 3), color=C_AXIS, width=0.7)
            _draw_text_centered(page, xx, y1 + 11.0, l1, fontsize=7.0)
            _draw_text_centered(page, xx, y1 + 19.0, l2, fontsize=6.0, color=C_GRAY)

        for pfx, _lbl, col, mk in arm_styles:
            pts0 = [
                _pt(i, sub_b["dilutions"][str(d)]["arms"][f"{pfx}:rr0"][metric] * 100.0)
                for i, d in enumerate(dils)
            ]
            page.draw_polyline(pts0, color=col, width=1.2, dashes="[3 2] 0" if has_rr else None)
            for px, py in pts0:
                _draw_marker(page, px, py, mk, col, r=2.1)
            if has_rr:
                pts1 = [
                    _pt(i, sub_b["dilutions"][str(d)]["arms"][f"{pfx}:rr1"][metric] * 100.0)
                    for i, d in enumerate(dils)
                ]
                page.draw_polyline(pts1, color=col, width=1.8)
                for px, py in pts1:
                    _draw_marker(page, px, py, mk, col, r=2.6)

        if panel_idx == 1:
            leg = []
            for _pfx, lbl, col, mk in arm_styles:
                leg.append((f"{lbl} (+rr)" if has_rr else lbl, col, mk, None))
            if has_rr:
                leg.append(("Dashed = no rerank", C_GRAY, "", "[3 2] 0"))
            _draw_legend(page, x0 + 5, y1 - (len(leg) * 8.6 + 8), leg, fontsize=6.1, row_h=8.4)

    # --- Panel (c): Reserve trigger rate (%) & gold visual regions rescued ---
    rect = panels[2]
    x0, y0, x1, y1 = rect
    trig_p = [
        sub_b["dilutions"][str(d)]["diagnostics"]["potas"]["reserve_trigger_rate"] * 100.0
        for d in dils
    ]
    trig_r = [
        sub_b["dilutions"][str(d)]["diagnostics"]["rrf"]["reserve_trigger_rate"] * 100.0
        for d in dils
    ]
    resc_p = [
        sub_b["dilutions"][str(d)]["diagnostics"]["potas"]["gold_visual_rescued_by_reserve"]
        for d in dils
    ]
    resc_r = [
        sub_b["dilutions"][str(d)]["diagnostics"]["rrf"]["gold_visual_rescued_by_reserve"]
        for d in dils
    ]
    ymax_c = max(20.0, math.ceil((max(trig_p + trig_r) * 1.25) / 10.0) * 10.0)
    ticks_c = [(v, f"{int(v)}") for v in np.linspace(0, ymax_c, 5)]
    _draw_panel_frame(
        page,
        rect,
        "(c) Reserve Triggers (+Gold Rescued)",
        "Background text chunks",
        "Trigger rate (%)",
        ticks_c,
        0.0,
        ymax_c,
    )
    grp_w = (x1 - x0) / len(dils)
    bw = 13.0
    for i, ((l1, _l2), tp, tr, rp, rr) in enumerate(
        zip(x_labels, trig_p, trig_r, resc_p, resc_r, strict=True)
    ):
        cx = x0 + grp_w * (i + 0.5)
        _draw_text_centered(page, cx, y1 + 11.0, l1, fontsize=7.0)
        for off, val, resc, col in ((-bw - 1, tp, rp, C_BLUE), (1, tr, rr, C_RED)):
            bx = cx + off
            by = y1 - (val / ymax_c) * (y1 - y0)
            page.draw_rect((bx, by, bx + bw, y1), color=col, fill=col, width=0.4)
            _draw_text_centered(
                page,
                bx + bw / 2.0,
                by - 2.5,
                f"+{resc}",
                fontsize=6.3,
                fontname="hebo",
                color=col,
            )
    _draw_legend(
        page,
        x0 + 5,
        y0 + 5,
        [("PoTAS trigger", C_BLUE, "bar", None), ("Naive RRF trigger", C_RED, "bar", None)],
        fontsize=6.4,
        row_h=9.5,
    )

    doc.save(output)
    doc.close()


def plot_churn_and_pg_scale(sub_c: dict[str, Any], output: Path) -> None:
    """2x2 pure-vector PDF for Sub-Experiment C (PG/Qdrant High-Churn) + Exp 1 PG Scale-Out."""
    doc = pymupdf.open()
    page = doc.new_page(width=720, height=490)

    _draw_text_centered(
        page,
        360,
        20,
        "Exp 6C & Exp 1: 100-Round High-Churn HNSW Isolation (PG/Qdrant) & PostgreSQL 10K Scale-Out",
        fontsize=10.2,
        fontname="hebo",
    )

    panels = [
        (56, 52, 344, 215),
        (410, 52, 698, 215),
        (56, 282, 344, 445),
        (410, 282, 698, 445),
    ]
    pg = sub_c["postgres_churn"]["series"]

    # --- Panel (a): PostgreSQL pgvector HNSW Recall@10 across 100 churn rounds ---
    rect = panels[0]
    x0, y0, x1, y1 = rect
    _draw_panel_frame(
        page,
        rect,
        "(a) PostgreSQL pgvector HNSW Recall@10 vs. Churn",
        "High-churn round (80 writes + 10 staged / round)",
        "Recall@10 (%)",
        [(75, "75"), (80, "80"), (85, "85"), (90, "90"), (95, "95"), (100, "100")],
        74.0,
        102.0,
    )

    def _pt_a(r_val: float, rec_val: float) -> tuple[float, float]:
        xx = x0 + 10.0 + (r_val / 100.0) * (x1 - x0 - 20.0)
        yy = y1 - (rec_val - 74.0) / 28.0 * (y1 - y0)
        return xx, yy

    for r_val in (1, 25, 50, 75, 100):
        xx, _ = _pt_a(r_val, 74.0)
        page.draw_line((xx, y1), (xx, y1 + 3), color=C_AXIS, width=0.7)
        _draw_text_centered(page, xx, y1 + 12.0, str(r_val), fontsize=7.3)

    pg_styles = [
        ("DeltaRAG 3-Part (VACUUM)", "pg_deltarag_3part_noreindex", C_BLUE, "o", None),
        ("DeltaRAG 3-Part (+REINDEX)", "pg_deltarag_3part", C_GREEN, "^", "[4 2] 0"),
        ("Soft-Delete (iterative_scan)", "pg_single_softdel_iterative", C_ORANGE, "s", "[2 2] 0"),
        ("Soft-Delete (post-filter)", "pg_single_softdel_postfilter", C_RED, "D", None),
    ]
    for _lbl, key, col, mk, dashes in pg_styles:
        pts = [_pt_a(r["round"], r["recall_at_10"] * 100.0) for r in pg[key]]
        page.draw_polyline(pts, color=col, width=1.6, dashes=dashes)
        for px, py in pts:
            _draw_marker(page, px, py, mk, col, r=2.6)
    px_end, py_end = _pt_a(100, pg["pg_single_softdel_postfilter"][-1]["recall_at_10"] * 100.0)
    _draw_text_right(page, px_end - 8, py_end + 4, "78.1% (-21.7pp)", fontsize=7.0, fontname="hebo", color=C_RED)
    _draw_legend(
        page,
        x0 + 6,
        y1 - 48,
        [(lbl, col, mk, dashes) for lbl, _, col, mk, dashes in pg_styles],
        fontsize=6.4,
        row_h=9.5,
    )

    # --- Panel (b): Starvation (%) & HNSW Index Size (MB) ---
    rect = panels[1]
    x0, y0, x1, y1 = rect
    _draw_panel_frame(
        page,
        rect,
        "(b) PG Candidate Starvation & HNSW Index Bloat",
        "High-churn round",
        "HNSW size (MB) / Starv. (%)",
        [(0, "0"), (20, "20"), (40, "40"), (60, "60"), (80, "80")],
        0.0,
        90.0,
    )

    def _pt_b(r_val: float, val: float) -> tuple[float, float]:
        xx = x0 + 12.0 + (r_val / 100.0) * (x1 - x0 - 24.0)
        yy = y1 - (val / 90.0) * (y1 - y0)
        return xx, yy

    for r_val in (1, 25, 50, 75, 100):
        xx, _ = _pt_b(r_val, 0.0)
        page.draw_line((xx, y1), (xx, y1 + 3), color=C_AXIS, width=0.7)
        _draw_text_centered(page, xx, y1 + 12.0, str(r_val), fontsize=7.3)

    # Starvation bars
    for row in pg["pg_single_softdel_postfilter"]:
        sv = row["starvation_rate"] * 100.0
        if sv > 0:
            cx, by = _pt_b(row["round"], sv)
            page.draw_rect((cx - 7, by, cx + 7, y1), color=C_RED, fill=(0.94, 0.78, 0.76), width=0.6)
            _draw_text_centered(page, cx, by - 3.0, f"{sv:.0f}%", fontsize=6.6, fontname="hebo", color=C_RED)
    pts_s = [_pt_b(r["round"], r["hnsw_index_bytes"] / 1e6) for r in pg["pg_single_softdel_postfilter"]]
    pts_3 = [_pt_b(r["round"], r["hnsw_index_bytes"] / 1e6) for r in pg["pg_deltarag_3part"]]
    page.draw_polyline(pts_s, color=C_DRED, width=1.8)
    page.draw_polyline(pts_3, color=C_BLUE, width=1.8)
    for px, py in pts_s:
        _draw_marker(page, px, py, "D", C_DRED, r=2.6)
    for px, py in pts_3:
        _draw_marker(page, px, py, "o", C_BLUE, r=2.6)
    _draw_text_right(page, pts_s[-1][0] - 4, pts_s[-1][1] - 5, "77.7 MB (6.3x)", fontsize=6.8, fontname="hebo", color=C_DRED)
    _draw_text_right(page, pts_3[-1][0] - 4, pts_3[-1][1] - 5, "13.9 MB (1.1x)", fontsize=6.8, fontname="hebo", color=C_BLUE)
    _draw_legend(
        page,
        x0 + 6,
        y0 + 5,
        [
            ("Soft-Delete HNSW (MB)", C_DRED, "D", None),
            ("DeltaRAG 3-Part HNSW (MB)", C_BLUE, "o", None),
            ("Soft-Delete starvation (%)", C_RED, "bar", None),
        ],
        fontsize=6.4,
        row_h=9.5,
    )

    # --- Panel (c): Qdrant Point Bloat (5.6x) vs Active Projection ---
    rect = panels[2]
    x0, y0, x1, y1 = rect
    qd = sub_c["qdrant_churn"]["series"]
    _draw_panel_frame(
        page,
        rect,
        "(c) Real Qdrant HNSW Point Bloat (100 Rounds)",
        "High-churn round",
        "Vectors / Points in Qdrant",
        [(0, "0"), (2500, "2.5k"), (5000, "5.0k"), (7500, "7.5k"), (10000, "10k")],
        0.0,
        10800.0,
    )

    def _pt_c(r_val: float, val: float) -> tuple[float, float]:
        xx = x0 + 10.0 + (r_val / 100.0) * (x1 - x0 - 20.0)
        yy = y1 - (val / 10800.0) * (y1 - y0)
        return xx, yy

    for r_val in (1, 25, 50, 75, 100):
        xx, _ = _pt_c(r_val, 0.0)
        page.draw_line((xx, y1), (xx, y1 + 3), color=C_AXIS, width=0.7)
        _draw_text_centered(page, xx, y1 + 12.0, str(r_val), fontsize=7.3)

    q_s = [_pt_c(r["round"], r["points_count"]) for r in qd["qdrant_single_softdel"]]
    q_3_idx = [_pt_c(r["round"], r["indexed_vectors_count"]) for r in qd["qdrant_deltarag_3part"]]
    q_3_pts = [_pt_c(r["round"], r["points_count"]) for r in qd["qdrant_deltarag_3part"]]
    page.draw_polyline(q_s, color=C_RED, width=1.8)
    page.draw_polyline(q_3_idx, color=C_ORANGE, width=1.4, dashes="[3 2] 0")
    page.draw_polyline(q_3_pts, color=C_BLUE, width=1.8)
    for px, py in q_s:
        _draw_marker(page, px, py, "D", C_RED, r=2.6)
    for px, py in q_3_idx:
        _draw_marker(page, px, py, "^", C_ORANGE, r=2.3)
    for px, py in q_3_pts:
        _draw_marker(page, px, py, "o", C_BLUE, r=2.6)
    _draw_text_right(page, q_s[-1][0] - 4, q_s[-1][1] - 5, "9,500 (5.6x)", fontsize=7.0, fontname="hebo", color=C_RED)
    _draw_text_right(page, q_3_pts[-1][0] - 4, q_3_pts[-1][1] + 10, "1,690 active", fontsize=7.0, fontname="hebo", color=C_BLUE)
    _draw_legend(
        page,
        x0 + 6,
        y0 + 5,
        [
            ("Soft-Delete total points", C_RED, "D", None),
            ("3-Part indexed (w/ lazy tombstones)", C_ORANGE, "^", "[3 2] 0"),
            ("3-Part live active points", C_BLUE, "o", None),
        ],
        fontsize=6.4,
        row_h=9.5,
    )

    # --- Panel (d): Exp 1 Real PostgreSQL 0 -> 10,000 Fixed-Revision Latency ---
    rect = panels[3]
    x0, y0, x1, y1 = rect
    scale_rows = sub_c["postgres_exp1_scale"]["scale_summary"]
    bgs = sorted({r["background_documents"] for r in scale_rows})
    ymax_d = 500.0
    _draw_panel_frame(
        page,
        rect,
        "(d) Exp 1 PG Scale-Out: O(Delta) Fixed-Revision Latency",
        "Unrelated background docs in PostgreSQL",
        "Update latency (ms)",
        [(0, "0"), (100, "100"), (200, "200"), (300, "300"), (400, "400"), (500, "500")],
        0.0,
        ymax_d,
    )

    def _pt_d(idx: int, ms: float) -> tuple[float, float]:
        xx = x0 + 22.0 + (idx / max(1, len(bgs) - 1)) * (x1 - x0 - 44.0)
        yy = y1 - (ms / ymax_d) * (y1 - y0)
        return xx, yy

    for i, b in enumerate(bgs):
        xx, _ = _pt_d(i, 0.0)
        page.draw_line((xx, y1), (xx, y1 + 3), color=C_AXIS, width=0.7)
        _draw_text_centered(page, xx, y1 + 12.0, f"{b:,}", fontsize=7.3)

    p50_full = [
        next(r["p50_ms"] for r in scale_rows if r["background_documents"] == b and r["strategy"] == "parse_cache")
        for b in bgs
    ]
    p95_full = [
        next(r["p95_ms"] for r in scale_rows if r["background_documents"] == b and r["strategy"] == "parse_cache")
        for b in bgs
    ]
    p50_inc = [
        next(r["p50_ms"] for r in scale_rows if r["background_documents"] == b and r["strategy"] == "incremental")
        for b in bgs
    ]
    p95_inc = [
        next(r["p95_ms"] for r in scale_rows if r["background_documents"] == b and r["strategy"] == "incremental")
        for b in bgs
    ]
    pts_f50 = [_pt_d(i, v) for i, v in enumerate(p50_full)]
    pts_f95 = [_pt_d(i, v) for i, v in enumerate(p95_full)]
    pts_i50 = [_pt_d(i, v) for i, v in enumerate(p50_inc)]
    pts_i95 = [_pt_d(i, v) for i, v in enumerate(p95_inc)]

    page.draw_polyline(pts_f95, color=C_RED, width=1.1, dashes="[3 2] 0")
    page.draw_polyline(pts_f50, color=C_RED, width=1.8)
    page.draw_polyline(pts_i95, color=C_BLUE, width=1.1, dashes="[3 2] 0")
    page.draw_polyline(pts_i50, color=C_BLUE, width=1.8)
    for px, py in pts_f50:
        _draw_marker(page, px, py, "s", C_RED, r=2.6)
    for px, py in pts_i50:
        _draw_marker(page, px, py, "o", C_BLUE, r=2.6)
    _draw_text_right(page, pts_i50[-1][0] + 10, pts_i50[-1][1] + 12, f"{p50_inc[-1]:.1f} ms", fontsize=7.0, fontname="hebo", color=C_BLUE)
    _draw_text_right(page, pts_f50[-1][0] + 10, pts_f50[-1][1] - 5, f"{p50_full[-1]:.1f} ms", fontsize=7.0, fontname="hebo", color=C_RED)
    _draw_legend(
        page,
        x0 + 6,
        y1 - 46,
        [
            ("Full parse + cache P50 (50 pp)", C_RED, "s", None),
            ("Incremental page-skip P50 (2 pp)", C_BLUE, "o", None),
            ("Dashed = P95", C_GRAY, "", "[3 2] 0"),
        ],
        fontsize=6.4,
        row_h=9.5,
    )

    doc.save(output)
    doc.close()


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--evidence-dir",
        type=Path,
        default=Path("benchmarks/evidence/exp6-ablation-churn-2026-12-06"),
    )
    args = cli.parse_args()
    ev = args.evidence_dir

    sub_a_path = ev / "sub_a_engine_ablation.json"
    if sub_a_path.is_file():
        plot_engine_ablation(json.loads(sub_a_path.read_text()), ev / "ablation_engine_speedup.pdf")
        print(f"Wrote {ev / 'ablation_engine_speedup.pdf'}", flush=True)

    sub_b_path = ev / "sub_b_visual_dilution.json"
    if sub_b_path.is_file():
        plot_visual_dilution(json.loads(sub_b_path.read_text()), ev / "visual_dilution_ablation.pdf")
        print(f"Wrote {ev / 'visual_dilution_ablation.pdf'}", flush=True)

    sub_c_path = ev / "sub_c_churn_and_pg_scale.json"
    if sub_c_path.is_file():
        plot_churn_and_pg_scale(json.loads(sub_c_path.read_text()), ev / "churn_hnsw_degradation.pdf")
        print(f"Wrote {ev / 'churn_hnsw_degradation.pdf'}", flush=True)


if __name__ == "__main__":
    main()
