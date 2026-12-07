"""DoclingDocument walk, provenance boxes, and local PDF crops for the sidecar."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pymupdf as fitz

from deltarag.config import ParserConfig
from deltarag.engine.hasher import (
    compute_phash,
    compute_text_exact_hash,
    compute_visual_exact_hash,
    normalize_text,
)
from deltarag.models import BBox, ParsedUnit


def accepted_page_numbers(
    page_numbers: list[int],
    requested: tuple[int, int] | None,
    *,
    page_count: int | None = None,
) -> list[int]:
    """Keep absolute page numbers from pinned Docling Serve v1.41.0.

    `page_range=2` then `page_range=2` returns `page_no` 2, not a range
    restarted at 1. Numbers below 1, outside the requested inclusive range,
    or past the open PDF are dropped.
    """
    accepted: list[int] = []
    for page in page_numbers:
        if page < 1:
            continue
        if requested is not None and (page < requested[0] or page > requested[1]):
            continue
        if page_count is not None and page > page_count:
            continue
        accepted.append(page)
    return accepted


@contextmanager
def opened_pdf(file_path: Path) -> Iterator[fitz.Document | None]:
    """Open a PDF once at the sidecar document boundary."""
    if file_path.suffix.lower() != ".pdf":
        yield None
        return
    pdf = fitz.open(file_path)
    try:
        yield pdf
    finally:
        pdf.close()


def clip_rect(
    page_width: float, page_height: float, bbox: dict
) -> tuple[float, float, float, float]:
    """Map a Docling provenance box onto PyMuPDF's top-left point space.

    Edges all within 0..1 are treated as normalized. Missing coord_origin is
    BOTTOMLEFT, which is Docling's PDF provenance default. A point-sized box
    inside the unit square is not distinguished from a normalized box.
    """
    left, top = float(bbox.get("l", 0.0)), float(bbox.get("t", 0.0))
    right, bottom = float(bbox.get("r", 0.0)), float(bbox.get("b", 0.0))
    origin = str(bbox.get("coord_origin") or "BOTTOMLEFT").upper()
    if max(abs(left), abs(top), abs(right), abs(bottom)) <= 1.0:
        left, right = left * page_width, right * page_width
        top, bottom = top * page_height, bottom * page_height
    if origin == "BOTTOMLEFT":
        top, bottom = page_height - top, page_height - bottom
    x0, x1 = sorted((left, right))
    y0, y1 = sorted((top, bottom))
    return x0, y0, x1, y1


def _resolve(document: dict, ref: object) -> dict | None:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return None
    node: object = document
    for part in ref[2:].split("/"):
        if isinstance(node, list) and part.isdigit():
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node if isinstance(node, dict) else None


def _leaves(document: dict) -> list[dict]:
    found: list[dict] = []

    def visit(children: list) -> None:
        for child in children:
            if not isinstance(child, dict):
                continue
            item = _resolve(document, child.get("$ref")) or child
            nested = item.get("children")
            if isinstance(nested, list) and nested:
                visit(nested)
                continue
            found.append(item)

    body = document.get("body") if isinstance(document.get("body"), dict) else {}
    children = body.get("children") if isinstance(body.get("children"), list) else []
    visit(children)
    return found


def _page_no(item: dict) -> tuple[int, dict | None]:
    prov = item.get("prov") or []
    if not prov or not isinstance(prov[0], dict):
        return 1, None
    raw = prov[0].get("bbox")
    return int(prov[0].get("page_no") or 1), raw if isinstance(raw, dict) else None


def _caption(document: dict, item: dict) -> str:
    parts: list[str] = []
    for ref in item.get("captions") or []:
        pointer = ref.get("$ref") if isinstance(ref, dict) else ref
        target = _resolve(document, pointer)
        text = normalize_text((target or {}).get("text") or "")
        if text:
            parts.append(text)
    return normalize_text(" ".join(parts) or str(item.get("text") or ""))


def _table_markdown(item: dict) -> str:
    """Grid text plus a synthetic header separator. Merged cells stay flattened."""
    grid = (item.get("data") or {}).get("grid") or []
    rows: list[str] = []
    for raw in grid:
        cells = [
            str((cell.get("text") if isinstance(cell, dict) else cell) or "").replace("|", "\\|").strip()
            for cell in raw
        ]
        if any(cells):
            rows.append("| " + " | ".join(cells) + " |")
    if not rows:
        return normalize_text(item.get("text") or "")
    width = max(1, rows[0].count("|") - 1)
    separator = "| " + " | ".join("---" for _ in range(width)) + " |"
    return normalize_text("\n".join((rows[0], separator, *rows[1:])))


def _norm_bbox(
    pdf: fitz.Document | None,
    page_no: int,
    bbox: dict | None,
    dpi: int,
    *,
    crop: bool,
) -> tuple[BBox | None, bytes | None]:
    if not bbox or pdf is None or page_no < 1 or page_no > pdf.page_count:
        return None, None
    page = pdf[page_no - 1]
    width, height = float(page.rect.width), float(page.rect.height)
    x0, y0, x1, y1 = clip_rect(width, height, bbox)
    if x1 - x0 < 1 or y1 - y0 < 1 or width <= 0 or height <= 0:
        return None, None
    png = None
    if crop:
        png = page.get_pixmap(
            matrix=fitz.Matrix(dpi / 72.0, dpi / 72.0), clip=fitz.Rect(x0, y0, x1, y1)
        ).tobytes("png")
    norm = BBox(
        l=round(x0 / width, 4),
        t=round(y0 / height, 4),
        r=round(x1 / width, 4),
        b=round(y1 / height, 4),
    )
    return norm, png


def units_from_document(
    document: dict,
    file_path: Path,
    *,
    root_section: str,
    cfg: ParserConfig,
    pdf: fitz.Document | None = None,
    page_range: tuple[int, int] | None = None,
) -> tuple[list[ParsedUnit], list[tuple]]:
    from deltarag.parsers.docling_parser import _split_paragraph_v02

    def walk(open_pdf: fitz.Document | None) -> tuple[list[ParsedUnit], list[tuple]]:
        return _units_from_open_document(
            document,
            root_section=root_section,
            cfg=cfg,
            pdf=open_pdf,
            page_range=page_range,
            split_paragraph=_split_paragraph_v02,
        )

    if pdf is not None or file_path.suffix.lower() != ".pdf":
        return walk(pdf)
    with opened_pdf(file_path) as owned:
        return walk(owned)


def _units_from_open_document(
    document: dict,
    *,
    root_section: str,
    cfg: ParserConfig,
    pdf: fitz.Document | None,
    page_range: tuple[int, int] | None,
    split_paragraph: Callable[[str, int], list[str]],
) -> tuple[list[ParsedUnit], list[tuple]]:
    units: list[ParsedUnit] = []
    headings: list[tuple] = []
    stack: list[tuple[int, str]] = []
    section = root_section
    orders: dict[int, int] = {}
    page_count = pdf.page_count if pdf is not None else None
    for item in _leaves(document):
        label = str(item.get("label") or "").lower()
        raw_page, raw_box = _page_no(item)
        if accepted_page_numbers([raw_page], page_range, page_count=page_count) != [raw_page]:
            continue
        page_no = raw_page
        if "section_header" in label or "title" in label:
            title = normalize_text(item.get("text") or "")
            if not title:
                continue
            level = int(item.get("level") or 1)
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            section = " > ".join(name for _, name in stack)
            headings.append((level, title, section, page_no, 1.0))
            continue
        order = orders.get(page_no, 0)

        def take_order(current: int = order, page: int = page_no) -> int:
            orders[page] = current + 1
            return current

        if "picture" in label or "table" in label:
            text = _table_markdown(item) if "table" in label else _caption(document, item)
            norm, png = _norm_bbox(pdf, page_no, raw_box, cfg.render_dpi, crop=True)
            if png is not None:
                units.append(ParsedUnit(
                    modality="visual_region", section_path=section,
                    text_content=text or f"[{label} on page {page_no}]", page_num=page_no,
                    reading_order=take_order(), bbox=norm, image_bytes=png,
                    exact_hash=compute_visual_exact_hash(png, text), perceptual_hash=compute_phash(png),
                ))
            elif text:
                units.append(ParsedUnit(
                    modality="text", section_path=section, text_content=text, page_num=page_no,
                    reading_order=take_order(), bbox=norm, exact_hash=compute_text_exact_hash(text),
                ))
            continue
        text = normalize_text(item.get("text") or "")
        if not text:
            continue
        norm, _png = _norm_bbox(pdf, page_no, raw_box, cfg.render_dpi, crop=False)
        for piece in split_paragraph(text, cfg.max_text_chunk_chars):
            units.append(ParsedUnit(
                modality="text", section_path=section, text_content=piece, page_num=page_no,
                reading_order=take_order(orders.get(page_no, 0)), bbox=norm,
                exact_hash=compute_text_exact_hash(piece),
            ))
    return units, headings
