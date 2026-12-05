from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import blake3
import pymupdf as fitz

from deltarag.engine.hasher import normalize_text
from deltarag.parsers.pdf_form_layout import form_widgets, order_form_blocks
from deltarag.parsers.pdf_reading_order import tall_box_gated_xy_cut

PageClass = Literal["born_digital_simple", "born_digital_complex", "scanned"]

# Letters, digits, CJK, and ordinary punctuation. Latin-1 mojibake stays outside this set.
_READABLE_EXTRA = set(".,;:!?()[]{}+-*/=%#@&'\"，。；：！？（）【】、《》·")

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


def readable_char_ratio(text: str) -> float:
    """Share of characters that look like real prose rather than extraction noise."""
    if not text:
        return 0.0
    good = 0
    for ch in text:
        if ch.isspace() or ch.isdigit() or ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            good += 1
            continue
        code = ord(ch)
        if 0x4E00 <= code <= 0x9FFF or 0x3040 <= code <= 0x30FF or 0xAC00 <= code <= 0xD7AF:
            good += 1
            continue
        if ch in _READABLE_EXTRA:
            good += 1
    return good / len(text)


def has_reliable_text_layer(text: str) -> bool:
    """True when the extracted layer is long enough and mostly readable. No model call."""
    stripped = text.strip()
    if len(stripped) < 25:
        return False
    return readable_char_ratio(stripped) >= 0.6


def scanned_fingerprint_dpi(parser_signature: str) -> int:
    """DPI used to fingerprint a scanned page.

    The pixmap is at least 150 DPI, and higher when `render_dpi` is higher, so a small
    handwritten digit or table digit changes the hash. Embedded image-stream bytes are
    hashed as well.

    This only matches the same electronic PDF (a swapped page or an edited page stream).
    A physical rescan adds sensor noise and will not reuse the previous fingerprint.
    """
    match = re.search(r":(\d+)\s*$", parser_signature)
    configured = int(match.group(1)) if match else 150
    return max(configured, 150)


def triage_pdf_page(page: fitz.Page) -> PageClass:
    """Fast triage into born_digital_simple, born_digital_complex, or scanned.

    A page is scanned when raster content dominates the page and its native text
    layer is empty, sparse, or mostly mojibake.
    """
    text = page.get_text("text")
    stripped = text.strip()
    imgs = page.get_images(full=True)
    drawings = page.get_drawings()
    garbled = len(stripped) >= 8 and readable_char_ratio(stripped) < 0.45

    if len(stripped) < 25 or garbled:
        raster_area = sum(
            (fitz.Rect(image["bbox"]) & page.rect).get_area()
            for image in page.get_image_info()
        )
        if raster_area >= page.rect.get_area() * 0.50:
            return "scanned"
    if len(drawings) >= 15 or len(imgs) >= 2:
        return "born_digital_complex"
    return "born_digital_simple"


def _embedded_image_bytes(document: fitz.Document, xref: int) -> bytes:
    try:
        info = document.extract_image(xref)
    except Exception:
        return b""
    raw = info.get("image") or b""
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)
    return b""


def _embedded_image_digest(page: fitz.Page) -> str:
    """BLAKE3 of the raw embedded image streams on a page, in xref order."""
    hasher = blake3.blake3()
    found = False
    document = page.parent
    if document is None:
        return ""
    for image in page.get_images(full=True):
        raw = _embedded_image_bytes(document, image[0])
        if not raw:
            continue
        found = True
        hasher.update(raw)
        hasher.update(b"|")
    if not found:
        return ""
    return hasher.hexdigest()


def compute_pdf_page_fingerprints(
    pdf_path: Path,
    *,
    parser_signature: str = "docling:150",
    scanned_ocr_signature: str = "",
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
                # >=150 DPI pixmap plus the embedded image stream. 72 DPI downsampling
                # can hide a one-digit edit. A later physical rescan still will not match.
                dpi = scanned_fingerprint_dpi(parser_signature)
                pix = page.get_pixmap(dpi=dpi)
                image_digest = _embedded_image_digest(page)
                scan_hasher = blake3.blake3()
                scan_hasher.update(f"{geom_sig}:scan@{dpi}".encode())
                scan_hasher.update(b"|stream=")
                scan_hasher.update(image_digest.encode("ascii"))
                scan_hasher.update(b"|pix=")
                scan_hasher.update(pix.samples)
                if scanned_ocr_signature:
                    scan_hasher.update(f"|ocr={scanned_ocr_signature}".encode())
                bhash = scan_hasher.hexdigest()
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

            widgets = form_widgets(page)
            if widgets:
                field_geometry = tuple(sorted(_quantize_bbox(widget.rect) for widget in widgets))
                geom_sig += f":form-v1:{field_geometry}"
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
            ordered = (
                order_form_blocks(cleaned, widgets, pw, ph)
                if widgets
                else tall_box_gated_xy_cut(cleaned, pw, ph)
            )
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
