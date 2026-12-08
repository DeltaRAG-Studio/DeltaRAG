"""Render Exp 7A (Proposition 3 scale-out) and Exp 7B (Evolution-Aware Merkle Tree Diff) as pure vector PDFs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pymupdf

BLUE = (0.12, 0.38, 0.66)
ORANGE = (0.77, 0.33, 0.10)
GREEN = (0.05, 0.49, 0.40)
PURPLE = (0.46, 0.31, 0.61)
GRAY = (0.34, 0.38, 0.43)
LIGHT_GRAY = (0.74, 0.78, 0.82)
DARK = (0.12, 0.18, 0.23)
GRID = (0.86, 0.89, 0.92)
WHITE = (1.0, 1.0, 1.0)

DEFAULT_DIR = Path(__file__).resolve().parent / "evidence/exp7-scale-and-tree-diff-2026-12-08"

SHORT_NAMES = {
    "ich-q9-r1-corrigenda": "ICH Q9(R1)\n(29->29 pp)",
    "nist-sp800-63-digital-identity": "NIST 800-63\n(76->96 pp)",
    "nist-sp800-53-controls": "NIST 800-53\n(463->492 pp)",
    "riscv-isa-unprivileged": "RISC-V ISA\n(670->696 pp)",
}


def label(page, x, y, text, *, align="left", size=8.5, bold=False, color=DARK, rotate=0):
    font = "hebo" if bold else "helv"
    w = pymupdf.get_text_length(text, fontname=font, fontsize=size)
    offset = {"left": 0.0, "center": w / 2.0, "right": w}[align]
    page.insert_text((x - offset, y), text, fontname=font, fontsize=size, color=color, rotate=rotate)


def multiline_label(page, x, y, text, *, align="center", size=7.8, color=DARK, line_gap=10.0):
    for i, line in enumerate(text.split("\n")):
        label(page, x, y + i * line_gap, line, align=align, size=size, color=color)


def header(page, title, subtitle):
    label(page, 32, 30, title, size=15.5, bold=True)
    label(page, 32, 46, subtitle, size=8.5, color=GRAY)
    page.draw_line((32, 56), (page.rect.width - 32, 56), color=GRID, width=0.8)


def draw_panel_frame(page, box, title, y_label, y_max, y_ticks):
    x0, y0, x1, y1 = box
    page.draw_rect(box, color=GRID, width=0.7)
    label(page, x0, y0 - 10, title, bold=True, size=9.8)
    yw = pymupdf.get_text_length(y_label, fontsize=8.3)
    label(page, x0 - 36, (y0 + y1 + yw) / 2.0, y_label, rotate=90, size=8.3)
    for val, text in y_ticks:
        y = y1 - (y1 - y0) * (val / y_max)
        page.draw_line((x0, y), (x1, y), color=GRID, width=0.5)
        label(page, x0 - 6, y + 2.8, text, align="right", size=7.8, color=GRAY)


def plot_exp7a(exp7a: dict, out_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=760, height=340)
    header(
        page,
        "Exp 7A: Proposition 3 Decoupling at Industrial Scale (2,551 Physical Pages)",
        "4 official revision families (8 PDFs, 60,311 chunks, 0 LLM tokens, 100% index parity, 22/22 bi-temporal safety checks)",
    )

    order = [
        "ich-q9-r1-corrigenda",
        "nist-sp800-63-digital-identity",
        "nist-sp800-53-controls",
        "riscv-isa-unprivileged",
    ]
    by_fam = {row["family"]: row for row in exp7a["families"]}
    fams = [by_fam[k] for k in order if k in by_fam]

    # Left panel: Page-Skip vs Exact Chunk Reuse vs Embedding Reduction (%)
    left_box = (66, 86, 390, 272)
    draw_panel_frame(
        page, left_box,
        "(a) Page-Skip Collapse vs Chunk-Level Reuse",
        "Rate (%)", 105.0,
        [(0, "0%"), (25, "25%"), (50, "50%"), (75, "75%"), (100, "100%")],
    )
    x0, y0, x1, y1 = left_box
    n = len(fams)
    slot = (x1 - x0) / n
    bar_w = 18.0
    for idx, fam in enumerate(fams):
        p3 = fam["proposition3_summary"]
        cx = x0 + slot * (idx + 0.5)
        vals = [
            (p3["page_skip_rate_pct"], LIGHT_GRAY),
            (p3["exact_chunk_reuse_rate_pct"], BLUE),
            (p3["embedding_reduction_pct"], GREEN),
        ]
        for b_idx, (val, col) in enumerate(vals):
            bx0 = cx + (b_idx - 1.5) * (bar_w + 2.5) + 1.25
            h = (y1 - y0) * (val / 105.0)
            if h < 1.2:
                page.draw_line((bx0, y1 - 0.6), (bx0 + bar_w, y1 - 0.6), color=col, width=1.4)
            else:
                page.draw_rect((bx0, y1 - h, bx0 + bar_w, y1), color=col, fill=col, width=0.3)
            label(page, bx0 + bar_w / 2.0, y1 - max(h, 2.0) - 3.5, f"{val:.1f}", align="center", size=6.6, color=DARK)
        multiline_label(page, cx, y1 + 12, SHORT_NAMES[fam["family"]], size=7.3)

    # Legend left panel
    lx, ly = x0 + 6, 314
    for col, name in [(LIGHT_GRAY, "Layout Page Skip"), (BLUE, "Exact Chunk Reuse"), (GREEN, "Embed Items Saved")]:
        page.draw_rect((lx, ly - 6, lx + 9, ly + 2), color=col, fill=col)
        label(page, lx + 13, ly + 1, name, size=7.6)
        lx += 108

    # Right panel: Citation Drift Rate Among Exact-Reused Chunks (%) + CSR Align Latency Annotation
    right_box = (456, 86, 732, 272)
    draw_panel_frame(
        page, right_box,
        "(b) Citation Drift Among Reused Chunks",
        "Shifted / Reused (%)", 105.0,
        [(0, "0%"), (25, "25%"), (50, "50%"), (75, "75%"), (100, "100%")],
    )
    rx0, ry0, rx1, ry1 = right_box
    rslot = (rx1 - rx0) / n
    rbar_w = 34.0
    for idx, fam in enumerate(fams):
        p3 = fam["proposition3_summary"]
        cx = rx0 + rslot * (idx + 0.5)
        drift = p3["reused_citation_drift_rate_pct"]
        h = (ry1 - ry0) * (drift / 105.0)
        page.draw_rect((cx - rbar_w / 2.0, ry1 - h, cx + rbar_w / 2.0, ry1), color=ORANGE, fill=ORANGE, width=0.3)
        label(page, cx, ry1 - h - 4, f"{drift:.1f}%", align="center", size=7.6, bold=True, color=ORANGE)
        align_s = p3["csr_align_ms"] / 1000.0
        align_txt = f"CSR {p3['csr_align_ms']:.0f}ms" if align_s < 1.0 else f"CSR {align_s:.1f}s"
        label(page, cx, ry1 + 31, align_txt, align="center", size=6.9, color=PURPLE)
        multiline_label(page, cx, ry1 + 12, SHORT_NAMES[fam["family"]], size=7.1)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)
    doc.close()


def plot_exp7b(exp7b: dict, out_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=760, height=345)
    header(
        page,
        "Exp 7B: Zero-LLM Evolution-Aware Merkle Tree Diff & Calibrated Ranking",
        "Left: Exp 5 frozen cross_version_diff 4-arm ablation (0 LLM tokens) | Right: Held-out 2,551-page spurious churn reduction",
    )

    # Left panel: Exp 5 4-arm ablation + PageIndex LLM reference line
    left_box = (66, 86, 390, 268)
    draw_panel_frame(
        page, left_box,
        "(a) Exp 5 Cross-Version Diff Macro F1",
        "Macro F1 (%)", 65.0,
        [(0, "0%"), (15, "15%"), (30, "30%"), (45, "45%"), (60, "60%")],
    )
    x0, y0, x1, y1 = left_box
    arms_data = exp7b["part1_exp5_frozen_ablation"]["arms"]
    arm_specs = [
        ("merkle_v1_uncalibrated", "Merkle v1\n(Top-5)", LIGHT_GRAY),
        ("merkle_v1_calibrated", "Merkle v1\n(+Calib)", GRAY),
        ("evo_merkle_uncalibrated", "Evo-Merkle\n(Top-5)", PURPLE),
        ("evo_merkle_calibrated", "Evo-Merkle\n(+Calib)", BLUE),
    ]
    # Draw PageIndex LLM reference dashed line (57.14%)
    pi_val = 57.14
    pi_y = y1 - (y1 - y0) * (pi_val / 65.0)
    page.draw_line((x0, pi_y), (x1, pi_y), color=ORANGE, width=1.2, dashes="[4 3]")
    label(page, x1 - 4, pi_y - 4, "PageIndex LLM: 57.1% (14.3k tok/q)", align="right", size=7.3, bold=True, color=ORANGE)

    slot = (x1 - x0) / len(arm_specs)
    bw = 38.0
    for idx, (key, title, col) in enumerate(arm_specs):
        val = arms_data[key]["macro_f1"] * 100.0
        hits = arms_data[key]["queries_hit"]
        cx = x0 + slot * (idx + 0.5)
        h = (y1 - y0) * (val / 65.0)
        page.draw_rect((cx - bw / 2.0, y1 - h, cx + bw / 2.0, y1), color=col, fill=col, width=0.3)
        label(page, cx, y1 - h - 4, f"{val:.1f}%", align="center", size=8.0, bold=True, color=col if col != LIGHT_GRAY else DARK)
        label(page, cx, y1 - h - 14, f"({hits}/7 hit)", align="center", size=6.8, color=GRAY)
        multiline_label(page, cx, y1 + 12, title, size=7.4)

    label(page, (x0 + x1) / 2.0, 316, "All 4 DeltaRAG arms use 0 LLM tokens (~10-51 ms/query)", align="center", size=7.6, color=GREEN)

    # Right panel: Held-out spurious added+removed churn (Baseline Exact-Merkle vs Evolution-Aware Merkle)
    right_box = (456, 86, 732, 268)
    draw_panel_frame(
        page, right_box,
        "(b) Held-Out Spurious Add+Remove Churn",
        "Added + Removed Nodes", 2800.0,
        [(0, "0"), (700, "700"), (1400, "1,400"), (2100, "2,100"), (2800, "2,800")],
    )
    rx0, ry0, rx1, ry1 = right_box
    fams_by_id = {f["family"]: f for f in exp7b["part2_held_out_intake_2551pp"]["families"]}
    show_fams = [
        ("nist-sp800-63-digital-identity", "NIST 800-63\n(76->96 pp)"),
        ("nist-sp800-53-controls", "NIST 800-53\n(463->492 pp)"),
        ("riscv-isa-unprivileged", "RISC-V ISA\n(670->696 pp)"),
    ]
    rslot = (rx1 - rx0) / len(show_fams)
    rbw = 24.0
    for idx, (fid, lbl) in enumerate(show_fams):
        row = fams_by_id[fid]
        base_v = row["baseline_merkle"]["added_plus_removed"]
        evo_v = row["evolution_aware_merkle"]["added_plus_removed"]
        cut_pct = row["spurious_add_remove_reduction_pct"]
        cx = rx0 + rslot * (idx + 0.5)
        for j, (v, col) in enumerate([(base_v, LIGHT_GRAY), (evo_v, GREEN)]):
            bx0 = cx + (j - 1.0) * (rbw + 4.0) + 2.0
            h = (ry1 - ry0) * (v / 2800.0)
            page.draw_rect((bx0, ry1 - h, bx0 + rbw, ry1), color=col, fill=col, width=0.3)
            label(page, bx0 + rbw / 2.0, ry1 - h - 3.5, f"{v:,}", align="center", size=7.1, color=DARK)
        top_h = (ry1 - ry0) * (base_v / 2800.0)
        label(page, cx, ry1 - top_h - 14, f"-{cut_pct:.1f}%", align="center", size=7.6, bold=True, color=GREEN)
        multiline_label(page, cx, ry1 + 12, lbl, size=7.3)

    # Legend right panel
    lx, ly = rx0 + 14, 316
    for col, name in [(LIGHT_GRAY, "Exact-Merkle Baseline"), (GREEN, "Evolution-Aware Merkle")]:
        page.draw_rect((lx, ly - 6, lx + 9, ly + 2), color=col, fill=col)
        label(page, lx + 13, ly + 1, name, size=7.6)
        lx += 128

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)
    doc.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    args = parser.parse_args()
    exp7a = json.loads((args.dir / "exp7a_livingdocbench_scale.json").read_text(encoding="utf-8"))
    exp7b = json.loads((args.dir / "exp7b_evolution_tree_diff.json").read_text(encoding="utf-8"))
    plot_exp7a(exp7a, args.dir / "exp7a_proposition3_scale.pdf")
    plot_exp7b(exp7b, args.dir / "exp7b_evolution_tree_diff.pdf")
    print(f"Rendered vector figures into {args.dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
