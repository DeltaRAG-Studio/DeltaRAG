"""Build both retrievers' section inputs from the same pinned PDF bookmarks and blocks."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import pymupdf

from deltarag.engine.hasher import compute_text_exact_hash, compute_visual_exact_hash
from deltarag.models import ParsedUnit
from deltarag.parsers.base import ParseResult
from deltarag.parsers.docling_parser import _build_toc_tree_from_headings

ADMIN = "Administrative information"
FRONT = "Front matter"
WITHDRAWAL = "Withdrawal notice"
NUMBER = re.compile(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*\b")


def normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def section_matches(path: str, prefix: str) -> bool:
    for part in path.split(" > "):
        part, label = normalize(part), normalize(prefix)
        if re.fullmatch(r"(?:[a-z]\.)?\d+(?:\.\d+)*", label):
            number = NUMBER.match(part.upper())
            if number and number.group().casefold() == label:
                return True
        elif part == label or part.startswith(label + " "):
            return True
    return False


@dataclass(frozen=True)
class Section:
    node_id: str
    title: str
    path: str
    level: int
    start_page: int
    end_page: int
    position: tuple[int, int, float]


@dataclass(frozen=True)
class Source:
    doc_id: str
    title: str
    version: int
    valid_from: datetime
    known_from: datetime
    sections: tuple[Section, ...]
    pages: tuple[str, ...]
    units: tuple[ParsedUnit, ...]
    origin: str
    source_start: int = 1

    @property
    def identifier(self) -> str:
        return f"{self.doc_id}:v{self.version}"

    def parsed(self) -> ParseResult:
        headings = [(s.level, s.title, s.path, s.start_page, 1.0) for s in self.sections]
        return ParseResult(
            units=list(self.units), toc_tree=_build_toc_tree_from_headings(headings, list(self.units)),
            source_format="pdf", parser_used="exp5-pymupdf-bookmarks", pages_total=len(self.pages),
        )


def _position(page: int, x: float, y: float, *, columns: bool) -> tuple[int, int, float]:
    return page, int(columns and x > 250), round(y, 1)


def _outline(pdf: pymupdf.Document, pages: tuple[str, ...], *, fips: bool) -> tuple[Section, ...]:
    raw = []
    for level, title, page, dest in pdf.get_toc(simple=False):
        title = " ".join(title.split())
        if not title:
            continue
        if dest.get("page", -1) < 0:
            matches = [
                num for num, body in enumerate(pages, 1) if normalize(title) in normalize(body)
            ]
            if not matches:
                raise ValueError(f"Unresolved PDF bookmark {title!r}")
            page = matches[-1]
        point = dest.get("to")
        x, y = (point.x, pdf[page - 1].rect.height - point.y) if point else (0, 0)
        if fips and level == 1:
            continue
        raw.append((_position(page, x, y, columns=not fips), level - int(fips), title))
    if fips:
        if "withdrawn and is provided solely" in normalize(pages[0]):
            raw.append(((1, 0, 0), 1, WITHDRAWAL))
        for page, body in enumerate(pages, 1):
            if all(term in normalize(body) for term in ("category of standard", "approving authority")):
                raw.append(((page, 0, 0), 1, ADMIN))
                break
    if not raw or min(row[0][0] for row in raw) > 1:
        raw.append(((1, 0, 0), 1, FRONT))
    raw.sort(key=lambda entry: entry[0])
    stack: list[Section] = []
    sections: list[Section] = []
    # Use the source's outline end, including a shared boundary page if both sections start on it.
    for idx, (pos, level, title) in enumerate(raw):
        while stack and stack[-1].level >= level:
            stack.pop()
        end = next((p[0] for p, d, _ in raw[idx + 1:] if d <= level), len(pdf))
        path = " > ".join([*(s.title for s in stack), title])
        section = Section(f"n{idx + 1}", title, path, level, pos[0], end, pos)
        sections.append(section)
        stack.append(section)
    return tuple(sections)


def read_pages_and_outline(
    pdf: pymupdf.Document, doc_id: str
) -> tuple[tuple[str, ...], tuple[Section, ...]]:
    pages = tuple(page.get_text() for page in pdf)
    return pages, _outline(pdf, pages, fips=doc_id.startswith("fips"))


def _text_units(text: str, page: int, path: str, order: int) -> list[ParsedUnit]:
    words = text.replace("\x00", "").split()
    units = []
    for start in range(0, len(words), 170):
        passage = " ".join(words[start:start + 170])
        units.append(ParsedUnit(
            modality="text", section_path=path, text_content=passage, page_num=page,
            reading_order=order + len(units), exact_hash=compute_text_exact_hash(passage),
        ))
    return units


def _units(
    pdf: pymupdf.Document, sections: tuple[Section, ...], *, columns: bool
) -> tuple[ParsedUnit, ...]:
    positions = [s.position for s in sections]
    units: list[ParsedUnit] = []
    for page_num, page in enumerate(pdf, 1):
        flags = pymupdf.TEXTFLAGS_DICT | pymupdf.TEXT_PRESERVE_IMAGES
        for block in page.get_text("dict", flags=flags)["blocks"]:
            x0, y0, x1, y1 = block["bbox"]
            # Bookmark destinations sit a few points above the actual first glyph.
            pos = _position(page_num, x0, y0 + 4, columns=columns)
            path = sections[max(0, bisect_right(positions, pos) - 1)].path
            if block["type"] == 0:
                text = "\n".join("".join(span["text"] for span in ln["spans"]) for ln in block["lines"])
                units.extend(_text_units(text, page_num, path, len(units)))
            elif block["type"] == 1 and x1 - x0 >= 100 and y1 - y0 >= 65:
                # Render the actual rectangle to normalize image encoding and preserve overlays.
                png = page.get_pixmap(clip=pymupdf.Rect(x0, y0, x1, y1)).tobytes("png")
                units.append(ParsedUnit(
                    modality="visual_region", section_path=path, page_num=page_num,
                    reading_order=len(units), image_bytes=png,
                    exact_hash=compute_visual_exact_hash(png),
                ))
    return tuple(units)


def read_source(dataset: Path, document: dict, revision: dict) -> Source:
    doc_id = document["doc_id"]
    with pymupdf.open(dataset / revision["path"]) as pdf:
        pages, sections = read_pages_and_outline(pdf, doc_id)
        units = _units(pdf, sections, columns=not doc_id.startswith("fips"))
    return Source(
        doc_id, document["title"], revision["version"], datetime.fromisoformat(revision["valid_from"]),
        datetime.fromisoformat(revision["known_from"]), sections, pages, units, revision["path"],
    )


def scaling_variants(core: list[Source], count: int) -> list[Source]:
    """Give each reconstruction distinct source boundaries and remap physical citations."""
    variants = []
    for idx in range(count):
        source = core[idx % len(core)]
        start, trim = divmod(idx // len(core), 3)
        start += 1
        stop = len(source.pages) - trim - 1
        units = tuple(
            u.model_copy(update={"page_num": u.page_num - start + 1})
            for u in source.units if start <= u.page_num <= stop
        )
        selected = {s.path for s in source.sections if start <= s.start_page <= stop}
        selected.update(u.section_path for u in units)
        # Preserve the ancestry of a branch when its heading predates the extracted window.
        for path in tuple(selected):
            while " > " in path:
                path = path.rpartition(" > ")[0]
                selected.add(path)
        sections = tuple(
            replace(
                s, start_page=max(s.start_page, start) - start + 1,
                end_page=max(start, min(s.end_page, stop)) - start + 1,
                position=(
                    (s.start_page - start + 1, *s.position[1:])
                    if s.start_page >= start else (1, 0, 0)
                ),
            )
            for s in source.sections if s.path in selected
        )
        if len(sections) < 0.65 * len(source.sections):
            raise ValueError("Scaling reconstruction lost too much of its source outline")
        variants.append(replace(
            source, doc_id=f"scale-{idx + 1:02}", title=f"{source.title} — extract {start}–{stop}",
            sections=sections, pages=source.pages[start - 1:stop], units=units, source_start=start,
        ))
    return variants
