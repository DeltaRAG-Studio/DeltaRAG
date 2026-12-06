"""Verify frozen source documents and create the matched Exp 3 indexes."""

from __future__ import annotations

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pymupdf
from mineru_pdf_eval import MinerUEvaluationParser

from deltarag.models import BBox, ParsedUnit
from deltarag.parsers import docling_parser
from deltarag.parsers.base import ParseResult

CATEGORIES = {"financial", "architecture", "screenshot"}


def file_digest(path: Path) -> str:
    with path.open("rb") as handle:
        from hashlib import file_digest as digest

        return digest(handle, "sha256").hexdigest()


def load_manifest(path: Path, data: Path, phase: str) -> dict:
    manifest = json.loads(path.read_text())
    docs = manifest["documents"]
    groups = manifest["groups"]
    if phase == "formal":
        if not manifest.get("frozen"):
            raise ValueError("Formal run requires a frozen, reviewed manifest")
        if manifest.get("exact_query_image_matches") != []:
            raise ValueError("Formal run requires the exact query-image audit to pass")
        if Counter(doc["category"] for doc in docs) != dict.fromkeys(CATEGORIES, 3):
            raise ValueError("Frozen test manifest must contain 3 documents per category")
        if Counter(row["document"] for row in groups) != {doc["id"]: 8 for doc in docs}:
            raise ValueError("Frozen test manifest must contain 8 evidence groups per document")
        reviewed = {
            row["id"]
            for row in groups
            if len(set(row.get("reviewers", []))) >= 2 and row.get("review_passed") is True
        }
        if len(reviewed) < 18:
            raise ValueError(
                "Formal run requires independent review for at least 18 evidence groups"
            )
    if len({row["id"] for row in groups}) != len(groups):
        raise ValueError("Evidence group IDs must be unique")
    by_id = {doc["id"]: doc for doc in docs}
    if len(by_id) != len(docs):
        raise ValueError("Indexed document IDs must be unique")
    for doc in docs:
        if phase == "formal" and doc["category"] == "screenshot":
            clearance = manifest.get("screenshot_cloud_review", {}).get(doc["id"], {})
            if (
                clearance.get("indexed_pages") != [doc["first"], doc["last"]]
                or clearance.get("indexed_pages_cleared") is not True
                or clearance.get("query_crops_cleared") is not True
            ):
                raise ValueError(f"Screenshot cloud clearance is missing for {doc['id']}")
        if not (1 <= doc["first"] <= doc["last"] < doc["first"] + 24):
            raise ValueError(f"Invalid fixed source pages for {doc['id']}")
        if file_digest(data / doc.get("pdf", f"{doc['id']}.pdf")) != doc["sha256"]:
            raise ValueError(f"Source SHA-256 mismatch for {doc['id']}")
    for row in groups:
        doc = by_id[row["document"]]
        if not doc["first"] <= row["page"] <= doc["last"]:
            raise ValueError(f"Evidence target outside its indexed range: {row['id']}")
        image = row["image"]
        if file_digest(data / image["pdf"]) != image["sha256"]:
            raise ValueError(f"Query image source SHA-256 mismatch: {row['id']}")
        for indexed in docs:
            indexed_pdf = indexed.get("pdf", f"{indexed['id']}.pdf")
            if (image["pdf"] == indexed_pdf or image["sha256"] == indexed["sha256"]) and (
                indexed["first"] <= image["page"] <= indexed["last"]
            ):
                raise ValueError(f"Query image overlaps the indexed collection: {row['id']}")
        extra_regions = row.get("image_additional_relevance", [])
        seen_regions = {(row["document"], row.get("version", 1), row["page"], tuple(row["bbox"]))}
        for extra in extra_regions:
            document = extra.get("document", row["document"])
            extra_doc = by_id.get(document)
            if not extra_doc or not extra_doc["first"] <= extra["page"] <= extra_doc["last"]:
                raise ValueError(f"Additional relevance outside its indexed range: {row['id']}")
            location = (
                document,
                extra.get("version", row.get("version", 1)),
                extra["page"],
                tuple(extra["bbox"]),
            )
            if location in seen_regions:
                raise ValueError(f"Duplicate relevance region: {row['id']}")
            seen_regions.add(location)
        for bbox in (row["bbox"], image["bbox"], *(extra["bbox"] for extra in extra_regions)):
            l, t, r, b = bbox
            if not (0 <= l < r <= 1 and 0 <= t < b <= 1):
                raise ValueError(f"Invalid normalized box for {row['id']}")
    return manifest


def render(page: pymupdf.Page, box: list[float] | None = None) -> bytes:
    bounds = page.rect
    l, t, r, b = box or [0, 0, 1, 1]
    clip = pymupdf.Rect(
        bounds.x0 + l * bounds.width,
        bounds.y0 + t * bounds.height,
        bounds.x0 + r * bounds.width,
        bounds.y0 + b * bounds.height,
    )
    zoom = 768 / max(clip.width, clip.height)
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)
    return pixmap.tobytes("png")


def normalized_box(bbox: BBox | None, page: pymupdf.Page, backend: str) -> BBox | None:
    if bbox is None:
        return None
    if backend == "mineru":
        return bbox
    rect = page.rect
    if bbox.t > bbox.b:
        # Native PDF origin is bottom-left for Docling's PDF provenance.
        t, b = 1 - bbox.t / rect.height, 1 - bbox.b / rect.height
    else:
        t, b = bbox.t / rect.height, bbox.b / rect.height
    return BBox(l=bbox.l / rect.width, t=t, r=bbox.r / rect.width, b=b, form_line=bbox.form_line)


def create_views(service, source: Path, spec: dict, backend: str, root: Path) -> dict:
    first, last = spec["first"], spec["last"]
    excerpt = root / f"{spec['id']}-excerpt.pdf"
    parser = service.parser if backend == "docling" else MinerUEvaluationParser(service.cfg.parser)
    if backend == "docling" and not docling_parser.is_docling_installed():
        raise RuntimeError("Docling SDK required; fallback is excluded from Exp 3")
    with pymupdf.open(source) as pdf, pymupdf.open() as short:
        short.insert_pdf(pdf, from_page=first - 1, to_page=last - 1)
        short.save(excerpt)
        with patch.object(docling_parser, "is_docling_installed", return_value=True):
            parsed = parser.parse_file(excerpt, title=spec["id"])
        if parsed.parser_used != "docling" or parsed.pages_total != last - first + 1:
            raise RuntimeError(f"Native parser did not cover the declared PDF pages: {spec['id']}")
        text = []
        cropped = []
        for unit in parsed.units:
            if not unit.page_num or not 1 <= unit.page_num <= parsed.pages_total:
                raise ValueError("Native PDF parser returned an out-of-bounds locator")
            page = unit.page_num + first - 1
            bbox = normalized_box(unit.bbox, pdf[page - 1], backend)
            locators = {
                "page_num": page,
                "bbox": bbox,
                "stitched_from_pages": [old + first - 1 for old in unit.stitched_from_pages],
            }
            if unit.modality == "text":
                text.append(unit.model_copy(update=locators))
            elif bbox:
                box = [bbox.l, bbox.t, bbox.r, bbox.b]
                box = [min(1.0, max(0.0, value)) for value in box]
                l, t, r, b = box
                if l < r and t < b:
                    cropped.append(
                        unit.model_copy(
                            update={
                                **locators,
                                "image_bytes": render(pdf[page - 1], box),
                                "hi_res_image_bytes": None,
                                "perceptual_hash": None,
                                "exact_hash": "",
                            }
                        )
                    )
        pages = [
            ParsedUnit(
                modality="visual_region",
                page_num=page,
                section_path=spec["id"],
                bbox=BBox(l=0, t=0, r=1, b=1),
                image_bytes=render(pdf[page - 1]),
            )
            for page in range(first, last + 1)
        ]

    def rebase_nodes(nodes):
        return [
            node.model_copy(
                update={
                    "page_num": node.page_num + first - 1 if node.page_num is not None else None,
                    "children": rebase_nodes(node.children),
                }
            )
            for node in nodes
        ]

    def view(additions):
        return ParseResult(
            units=[unit.model_copy() for unit in text + additions],
            toc_tree=rebase_nodes(parsed.toc_tree),
            pages_total=parsed.pages_total,
            source_format="pdf",
            parser_used=parser.name,
        )

    return {"text": view([]), "page": view(pages), "region": view(cropped)}


def image_input(data: Path, spec: dict) -> bytes:
    with pymupdf.open(data / spec["pdf"]) as pdf:
        return render(pdf[spec["page"] - 1], spec["bbox"])


def image_hash(data: bytes) -> str:
    return sha256(data).hexdigest()
