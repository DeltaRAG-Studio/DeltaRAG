"""Load frozen page targets and query inputs for the local MaxSim evaluation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from .research_closeout_evidence import digest
else:
    from research_closeout_evidence import digest

ROOT = Path(__file__).resolve().parents[1]
DATASETS = ROOT / "benchmarks/datasets"
EXP3 = ROOT / "benchmarks/fixtures/multimodal-e2e-frozen.json"
TATDQA = DATASETS / "vidore_tatdqa_full/manifest.json"


@dataclass(frozen=True)
class Image:
    path: Path
    page: int | None = None
    bbox: tuple[float, ...] | None = None

    def load(self):
        from PIL import Image as PillowImage

        if self.page is None:
            with PillowImage.open(self.path) as image:
                return image.convert("RGB")
        import pymupdf

        with pymupdf.open(self.path) as pdf:
            page = pdf[self.page - 1]
            bounds = page.rect
            l, t, r, b = self.bbox or (0, 0, 1, 1)
            clip = pymupdf.Rect(bounds.x0 + l * bounds.width, bounds.y0 + t * bounds.height,
                                bounds.x0 + r * bounds.width, bounds.y0 + b * bounds.height)
            zoom = 768 / max(clip.width, clip.height)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)
            return PillowImage.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


@dataclass(frozen=True)
class Query:
    id: str
    mode: str
    relevant: frozenset[str]
    text: str | None = None
    image: Image | None = None


def page_id(doc: str, page: int) -> str:
    return f"{doc}:{page}"


def exp3() -> tuple[dict[str, Image], list[Query], dict]:
    frozen = json.loads(EXP3.read_text())
    if not frozen["frozen"] or frozen["exact_query_image_matches"]:
        raise ValueError("Expected the frozen Exp 3 manifest")
    base = DATASETS / "multimodal-e2e"
    pages, queries, hashes = {}, [], {}

    def verified(name: str, expected: str) -> Path:
        path = base / name
        if path not in hashes:
            hashes[path] = digest(path)
        if hashes[path] != expected:
            raise ValueError(f"SHA-256 mismatch: {path}")
        return path

    for doc in frozen["documents"]:
        path = verified(doc.get("pdf", doc["id"] + ".pdf"), doc["sha256"])
        for page in range(doc["first"], doc["last"] + 1):
            pages[page_id(doc["id"], page)] = Image(path, page)
    for group in frozen["groups"]:
        spec = group["image"]
        crop = Image(verified(spec["pdf"], spec["sha256"]), spec["page"], tuple(spec["bbox"]))
        primary = page_id(group["document"], group["page"])
        extra = {page_id(row.get("document", group["document"]), row["page"])
                 for row in group.get("image_additional_relevance", [])}
        queries.extend([
            Query(group["id"] + ":text", "text", frozenset({primary}), group["text"]),
            Query(group["id"] + ":image", "image", frozenset({primary} | extra), image=crop),
            Query(group["id"] + ":joint", "joint", frozenset({primary}), group["joint"], crop),
        ])
    if (len(frozen["documents"]), len(pages), len(queries)) != (9, 180, 216):
        raise ValueError("Unexpected Exp 3 corpus cardinality")
    return pages, queries, hashes


def tatdqa() -> tuple[dict[str, Image], list[Query], dict]:
    frozen = json.loads(TATDQA.read_text())
    pages, queries, hashes = {}, [], {}
    for row in frozen["pages"]:
        path = TATDQA.parent / "images" / Path(row["image_path"]).name
        pages[row["doc_id"]] = Image(path)
        hashes[path] = digest(path)
    for row in frozen["queries"]:
        queries.append(Query(row["query_id"], "text", frozenset({row["relevant_doc_id"]}), row["query"]))
    if not frozen["complete"] or (len(pages), len(queries)) != (277, 1663):
        raise ValueError("Expected the full TAT-DQA split with 277 pages and 1,663 queries")
    return pages, queries, hashes


def validate(pages: dict[str, Image], queries: list[Query]) -> None:
    if len({query.id for query in queries}) != len(queries):
        raise ValueError("Duplicate query ID")
    if any(not query.relevant or not query.relevant <= pages.keys() for query in queries):
        raise ValueError("A query target is absent from the page corpus")
