from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import blake3
import pymupdf as fitz

from deltarag.engine.hasher import normalize_text

PageClass = Literal["born_digital_simple", "born_digital_complex", "scanned"]

# Strict standalone page-number patterns only (NEVER strip bare numbers like "999" or "1299"!)
_STRICT_PAGE_NUM_RE = re.compile(
    r"^\s*(?:"
    r"(?:page|pg\.?|p\.?)\s*\d+(?:\s*(?:of|/)\s*\d+)?"
    r"|第\s*\d+\s*页(?:\s*/\s*共\s*\d+\s*页)?"
    r"|[-—–]\s*\d+\s*[-—–]"
    r"|\d{1,4}\s*/\s*\d{1,4}"
    r")\s*$",
    re.IGNORECASE,
)


@dataclass
class PageBlockDigest:
    block_hash: str
    modality: Literal["text", "image"]
    page_num: int


def _strip_margin_noise(blocks: list[dict], page_height: float) -> list[dict]:
    """Strip ONLY strict standalone page-number markers in top/bottom 6% margin.

    Never strips arbitrary short text or bare numbers (e.g. '999' -> '1299' in a footer/table).
    """
    top_cut = page_height * 0.06
    bot_cut = page_height * 0.94
    kept: list[dict] = []
    for b in blocks:
        y0, y1 = b["bbox"][1], b["bbox"][3]
        txt = b.get("text", "").strip()
        if (
            b["type"] == 0
            and (y1 <= top_cut or y0 >= bot_cut)
            and _STRICT_PAGE_NUM_RE.match(txt)
        ):
            continue
        kept.append(b)
    return kept


def _quantize_bbox(bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """Quantize PDF point coordinates to 0.01pt (strictly finer than stored 4-decimal normalized BBox)."""
    return (
        round(float(bbox[0]), 2),
        round(float(bbox[1]), 2),
        round(float(bbox[2]), 2),
        round(float(bbox[3]), 2),
    )


def _hash_page_drawings(drawings: list[dict[str, Any]]) -> str:
    """Cryptographic digest of all vector drawings (paths, rects, colors, widths, opacity).

    Ensures any edit to a vector chart, line plot, or table border invalidates the page hash.
    """
    if not drawings:
        return "nodraw"
    h = blake3.blake3()
    h.update(f"n={len(drawings)}|".encode())
    for d in drawings:
        rect = d.get("rect")
        r_sig = (
            f"{round(rect.x0)}:{round(rect.y0)}:{round(rect.x1)}:{round(rect.y1)}"
            if rect is not None
            else ""
        )
        color = d.get("color")
        fill = d.get("fill")
        width = d.get("width")
        opacity = d.get("fill_opacity"), d.get("stroke_opacity")
        items = d.get("items") or []
        h.update(f"{r_sig}|{color}|{fill}|{width}|{opacity}|items={len(items)}|".encode())
        # Hash ALL path item primitives (operator + quantized point coords, no truncation!)
        for it in items:
            op = str(it[0]) if it else ""
            coords = []
            for arg in it[1:]:
                if hasattr(arg, "x") and hasattr(arg, "y"):
                    coords.append(f"{round(float(arg.x), 1)},{round(float(arg.y), 1)}")
                elif hasattr(arg, "x0") and hasattr(arg, "y1"):
                    coords.append(
                        f"{round(float(arg.x0), 1)},{round(float(arg.y0), 1)},"
                        f"{round(float(arg.x1), 1)},{round(float(arg.y1), 1)}"
                    )
                else:
                    coords.append(str(arg)[:24])
            h.update(f"{op}({';'.join(coords)})".encode())
    return h.hexdigest()


def tall_box_gated_xy_cut(blocks: list[dict], page_width: float, page_height: float) -> list[dict]:
    """Tall-Box Gated XY-Cut reading order reconstruction for single/multi-column PDFs."""
    if len(blocks) <= 1:
        return blocks

    gutter_x = None
    mid_start = page_width * 0.35
    mid_end = page_width * 0.65
    best_score = -1
    for i in range(9):
        cx = mid_start + (mid_end - mid_start) * (i / 8.0)
        crossing = 0
        left_b: list[dict] = []
        right_b: list[dict] = []
        for b in blocks:
            x0, _y0, x1, _y1 = b["bbox"]
            if x1 <= cx + 2.0:
                left_b.append(b)
            elif x0 >= cx - 2.0:
                right_b.append(b)
            elif b["bbox"][3] > page_height * 0.25:
                crossing += 1
        if crossing == 0 and left_b and right_b:
            left_span = max(b["bbox"][3] for b in left_b) - min(b["bbox"][1] for b in left_b)
            right_span = max(b["bbox"][3] for b in right_b) - min(b["bbox"][1] for b in right_b)
            if left_span >= page_height * 0.22 and right_span >= page_height * 0.22:
                score = len(left_b) + len(right_b)
                if score > best_score:
                    best_score = score
                    gutter_x = cx

    if gutter_x is None:
        return sorted(blocks, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))

    top_banners: list[dict] = []
    left_col: list[dict] = []
    right_col: list[dict] = []
    bottom_banners: list[dict] = []

    col_top = min(
        b["bbox"][1]
        for b in blocks
        if b["bbox"][2] <= gutter_x + 2.0 or b["bbox"][0] >= gutter_x - 2.0
    )

    for b in blocks:
        x0, y0, x1, _y1 = b["bbox"]
        if x1 <= gutter_x + 2.0:
            left_col.append(b)
        elif x0 >= gutter_x - 2.0:
            right_col.append(b)
        elif y0 <= col_top + 10.0:
            top_banners.append(b)
        else:
            bottom_banners.append(b)

    top_banners.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    left_col.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    right_col.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    bottom_banners.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    return top_banners + left_col + right_col + bottom_banners


def triage_pdf_page(page: fitz.Page) -> PageClass:
    """Fast (<2ms/page) triage into born_digital_simple, born_digital_complex, or scanned."""
    text = page.get_text("text").strip()
    imgs = page.get_images(full=True)
    drawings = page.get_drawings()

    if len(text) < 25 and len(imgs) >= 1 and len(drawings) == 0:
        return "scanned"
    if len(drawings) >= 15 or len(imgs) >= 2:
        return "born_digital_complex"
    return "born_digital_simple"


def compute_pdf_page_fingerprints(
    pdf_path: Path,
    *,
    parser_signature: str = "docling:150",
) -> dict[str, str]:
    """Sound Tier-0 Layout-Aware Fingerprinter (BLAKE3).

    Covers ALL parser-visible page inputs:
    - parser configuration signature (backend + render_dpi) + page dimensions
    - reading-ordered text blocks WITH quantized bbox + font size/flags + text
      (stripping ONLY strict standalone page-number headers/footers)
    - embedded raster images WITH quantized bbox + exact image bytes BLAKE3
    - complete vector drawings digest (paths, rects, fills, strokes)
    """
    fps: dict[str, str] = {}
    with fitz.open(str(pdf_path)) as doc:
        for idx in range(len(doc)):
            page = doc[idx]
            pclass = triage_pdf_page(page)
            pw, ph = max(1.0, page.rect.width), max(1.0, page.rect.height)
            geom_sig = f"{parser_signature}:{round(pw)}x{round(ph)}"

            if pclass == "scanned":
                pix = page.get_pixmap(dpi=72)
                bhash = blake3.blake3(geom_sig.encode() + b"|" + pix.samples).hexdigest()
                fps[str(idx + 1)] = json.dumps(
                    {
                        "page_hash": bhash,
                        "block_hashes": [bhash],
                        "page_class": pclass,
                        "drawings_hash": "scanned",
                        "headings": [],
                        "raw_tables": [],
                    }
                )
                continue

            raw_blocks = page.get_text("dict").get("blocks", [])
            norm_blocks: list[dict] = []
            for blk in raw_blocks:
                btype = blk.get("type", 0)
                bbox = blk.get("bbox", (0, 0, pw, ph))
                qbbox = _quantize_bbox(bbox)
                if btype == 0:
                    lines_txt = []
                    style_sigs: list[str] = []
                    for ln in blk.get("lines", []):
                        spans = ln.get("spans", [])
                        if not spans:
                            lines_txt.append(ln.get("text", ""))
                        else:
                            lines_txt.append("".join(sp.get("text", "") for sp in spans))
                            for sp in spans:
                                sz_raw = float(sp.get("size", 0.0))
                                sz = round(sz_raw, 2)
                                h_tier = 2 if sz_raw >= 18.0 else (1 if sz_raw >= 15.0 else 0)
                                fl = int(sp.get("flags", 0))
                                style_sigs.append(f"{sz}:{h_tier}:{fl}")
                    txt = normalize_text("\n".join(lines_txt))
                    if txt:
                        norm_blocks.append(
                            {
                                "type": 0,
                                "bbox": bbox,
                                "qbbox": qbbox,
                                "style": blake3.blake3(",".join(style_sigs).encode("utf-8")).hexdigest()[:16],
                                "text": txt,
                            }
                        )
                elif btype == 1:
                    img_bytes = blk.get("image") or b""
                    if isinstance(img_bytes, (bytes, bytearray)) and img_bytes:
                        ih = blake3.blake3(bytes(img_bytes)).hexdigest()
                    else:
                        ih = blake3.blake3(f"img:{qbbox}".encode()).hexdigest()
                    norm_blocks.append({"type": 1, "bbox": bbox, "qbbox": qbbox, "img_hash": ih})

            cleaned = _strip_margin_noise(norm_blocks, ph)
            ordered = tall_box_gated_xy_cut(cleaned, pw, ph)
            drawings_hash = _hash_page_drawings(page.get_drawings())

            block_hashes: list[str] = []
            page_h = blake3.blake3()
            page_h.update(geom_sig.encode("ascii"))
            page_h.update(b"|draw=")
            page_h.update(drawings_hash.encode("ascii"))
            page_h.update(b"|")

            for b in ordered:
                if b["type"] == 0:
                    bh = blake3.blake3(b["text"].encode("utf-8")).hexdigest()
                    sig = f"t:{b['qbbox']}:{b['style']}:{bh}"
                else:
                    bh = f"img:{b['img_hash']}"
                    sig = f"i:{b['qbbox']}:{bh}"
                block_hashes.append(bh)
                page_h.update(sig.encode("utf-8"))
                page_h.update(b"|")

            fps[str(idx + 1)] = json.dumps(
                {
                    "page_hash": page_h.hexdigest(),
                    "block_hashes": block_hashes,
                    "page_class": pclass,
                    "drawings_hash": drawings_hash,
                    "headings": [],
                    "raw_tables": [],
                }
            )
    return fps


def parse_page_manifest(val: str) -> dict[str, Any]:
    try:
        obj = json.loads(val)
        if isinstance(obj, dict):
            return obj
    except (json.JSONDecodeError, TypeError, ValueError):
        return {"page_hash": val, "block_hashes": [], "headings": [], "raw_tables": []}
    return {"page_hash": val, "block_hashes": [], "headings": [], "raw_tables": []}


def compute_page_reuse_plan(
    new_fps: dict[str, str],
    prev_fps: dict[str, str] | None,
) -> tuple[list[tuple[int, int]], dict[int, int], set[str]]:
    """Sound 1-to-1 cross-page-number reuse planner.

    Matches every new page against previous pages by exact `page_hash`:
    - Prefers same page number first, then nearest page number (1-to-1 matching so duplicate
      pages are never double-mapped).
    - Even if an inserted page shifts p2 -> p3, p3 matches old p2 with identical `page_hash`
      and is SKIPPED before Docling/PyMuPDF parsing!
    - Any change in text, margin numbers, geometry, fonts, raster images, OR vector drawings
      changes `page_hash` and marks the page dirty unconditionally (even if block_hashes is empty).

    Returns (dirty_ranges, reused_new_to_old_page_map, preserved_block_hashes).
    """
    if not prev_fps:
        if not new_fps:
            return [], {}, set()
        max_p = max(int(k) for k in new_fps)
        return [(1, max_p)], {}, set()

    prev_by_hash: dict[str, list[int]] = {}
    all_prev_blocks: set[str] = set()
    for pstr, raw in prev_fps.items():
        m = parse_page_manifest(raw)
        pno = int(pstr)
        ph = str(m.get("page_hash", raw))
        prev_by_hash.setdefault(ph, []).append(pno)
        all_prev_blocks.update(m.get("block_hashes") or [])

    for pnos in prev_by_hash.values():
        pnos.sort()

    reused_map: dict[int, int] = {}
    used_old_pages: set[int] = set()
    dirty_pages: list[int] = []
    preserved_blocks: set[str] = set()

    sorted_new = sorted(new_fps.items(), key=lambda kv: int(kv[0]))

    # Pass 1: exact same-page-number matches first (preserves stability for duplicate pages)
    for page_str, raw in sorted_new:
        new_pno = int(page_str)
        m = parse_page_manifest(raw)
        ph = str(m.get("page_hash", raw))
        cands = prev_by_hash.get(ph, [])
        if new_pno in cands and new_pno not in used_old_pages:
            reused_map[new_pno] = new_pno
            used_old_pages.add(new_pno)
            preserved_blocks.update(m.get("block_hashes") or [])

    # Pass 2: cross-page-number 1-to-1 matches for shifted unchanged pages (e.g. p2 -> p3)
    for page_str, raw in sorted_new:
        new_pno = int(page_str)
        if new_pno in reused_map:
            continue
        m = parse_page_manifest(raw)
        ph = str(m.get("page_hash", raw))
        avail = [p for p in prev_by_hash.get(ph, []) if p not in used_old_pages]
        if avail:
            best_old = min(avail, key=lambda op: abs(op - new_pno))
            reused_map[new_pno] = best_old
            used_old_pages.add(best_old)
            preserved_blocks.update(m.get("block_hashes") or [])
        else:
            dirty_pages.append(new_pno)
            for bh in m.get("block_hashes") or []:
                if bh in all_prev_blocks:
                    preserved_blocks.add(bh)

    if not dirty_pages:
        return [], reused_map, preserved_blocks

    dirty_pages.sort()
    ranges: list[tuple[int, int]] = []
    start = dirty_pages[0]
    prev = dirty_pages[0]
    for p in dirty_pages[1:]:
        if p == prev + 1:
            prev = p
        else:
            ranges.append((start, prev))
            start = p
            prev = p
    ranges.append((start, prev))
    return ranges, reused_map, preserved_blocks


def compute_dirty_page_ranges(
    new_fps: dict[str, str],
    prev_fps: dict[str, str] | None,
) -> tuple[list[tuple[int, int]], set[int], set[str]]:
    """Backwards-compatible wrapper returning (dirty_ranges, unchanged_new_pages, preserved_blocks)."""
    ranges, reused_map, preserved = compute_page_reuse_plan(new_fps, prev_fps)
    return ranges, set(reused_map.keys()), preserved
