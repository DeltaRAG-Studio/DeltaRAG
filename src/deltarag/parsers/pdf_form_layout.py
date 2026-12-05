"""Recover physical line locations in fillable PDF forms."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict

import pymupdf as fitz

from deltarag.models import ParsedUnit
from deltarag.parsers.pdf_reading_order import tall_box_gated_xy_cut

_FORM_LINE = re.compile(r"^\s*(\d{1,2}[a-z]?)(?:\s|$)", re.IGNORECASE)
_FIELD_DESCRIPTION = re.compile(r"[A-Z][a-z]{2,}")


def form_widgets(page: fitz.Page) -> list[fitz.Widget]:
    controls = list(page.widgets())
    return controls if len(controls) >= 4 else []


def separate_form_cells(first: dict, second: dict) -> bool:
    """Separate side-by-side fields that PyMuPDF returned in one text block."""
    left, right = first["bbox"], second["bbox"]
    if abs(left[1] - right[1]) > 3 or right[0] - left[2] < 8:
        return False
    marker = _FORM_LINE.match(second["text"])
    return marker is not None and bool(
        _FIELD_DESCRIPTION.match(second["text"][marker.end() :].lstrip())
    )


def order_form_blocks(
    blocks: list[dict], widgets: list[fitz.Widget], width: float, height: float
) -> list[dict]:
    """Check the separate prose area after the last form field for native columns."""
    if not widgets:
        return tall_box_gated_xy_cut(blocks, width, height)
    prose_start = max(widget.rect.y1 for widget in widgets) + height * 0.13
    form = [block for block in blocks if block["bbox"][1] < prose_start]
    tail = [block for block in blocks if block["bbox"][1] >= prose_start]
    return tall_box_gated_xy_cut(form, width, height) + tall_box_gated_xy_cut(tail, width, height)


def _wide_rules(page: fitz.Page) -> list[float]:
    width, height = page.rect.width, page.rect.height
    ys: set[float] = set()
    for path in page.get_drawings():
        for kind, *coords in path["items"]:
            if kind == "l":
                a, b = coords
                if abs(a.y - b.y) <= 1 and abs(a.x - b.x) >= 0.58 * width:
                    ys.add(round(a.y / height, 3))
            elif kind == "re" and coords[0].width >= 0.58 * width:
                ys.update(round(y / height, 3) for y in (coords[0].y0, coords[0].y1))
    return sorted(ys)


def add_form_locations(
    units: list[ParsedUnit], widgets: list[fitz.Widget], page: fitz.Page
) -> None:
    """Propagate an observed line number within its row, without inventing a heading."""
    if not widgets:
        return
    height = page.rect.height
    rules = _wide_rules(page)
    if len(rules) < 3:
        return
    first = min(widget.rect.y0 for widget in widgets) / height
    last = max(widget.rect.y1 for widget in widgets) / height
    anchors: dict[tuple[int, str], list[tuple[float, float, str]]] = defaultdict(list)
    labels: set[str] = set()
    for unit in units:
        box = unit.bbox
        if unit.modality != "text" or box is None or not first - 0.06 <= box.t <= last:
            continue
        match = _FORM_LINE.match(unit.text_content)
        if not match:
            continue
        label = match[1].lower()
        rest = unit.text_content[match.end() :].lstrip()
        if box.l > 0.135 and not _FIELD_DESCRIPTION.match(rest):
            continue
        band = bisect_right(rules, box.t + 0.002)
        anchors[band, unit.section_path].append((box.t, box.l, label))
        labels.add(label)
    if len(labels) < 3:
        return

    for unit in units:
        box = unit.bbox
        if unit.modality != "text" or box is None:
            continue
        band = bisect_right(rules, box.t + 0.002)
        eligible = [
            entry
            for entry in anchors.get((band, unit.section_path), [])
            if entry[0] <= box.t + 0.005 and entry[1] <= box.l + 0.006
        ]
        if not eligible:
            continue
        last_y = max(y for y, _, _ in eligible)
        _, _, label = max(
            (item for item in eligible if item[0] >= last_y - 0.007), key=lambda item: item[1]
        )
        unit.bbox = box.model_copy(update={"form_line": label})
