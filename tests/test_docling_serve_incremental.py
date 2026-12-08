"""PDF page provenance and incremental cache isolation with Docling Serve."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pymupdf as fitz

import deltarag.engine.service  # noqa: F401  # service must load before the parsers package
from deltarag.config import ParserConfig
from deltarag.models import ChunkRecord
from deltarag.parsers import docling_parser as parser_mod
from deltarag.parsers.docling_parser import DoclingParser
from deltarag.parsers.docling_serve import DoclingServeError
from deltarag.parsers.docling_serve_document import units_from_document


def _page_hashes(fingerprints: dict[str, str]) -> dict[str, str]:
    return {page: json.loads(raw)["page_hash"] for page, raw in fingerprints.items()}


def _text_pdf(path: Path, lines: list[str]) -> None:
    doc = fitz.open()
    for line in lines:
        page = doc.new_page(width=300, height=200)
        page.insert_text((36, 72), line, fontsize=12)
    doc.save(path)
    doc.close()


def _pages_document(pages: list[tuple[int, str]]) -> dict:
    texts = []
    children = []
    for index, (page, text) in enumerate(pages):
        texts.append({
            "label": "text",
            "text": text,
            "prov": [{"page_no": page, "bbox": {
                "l": 36, "t": 140, "r": 240, "b": 120, "coord_origin": "BOTTOMLEFT",
            }}],
        })
        children.append({"$ref": f"#/texts/{index}"})
    return {"body": {"children": children}, "texts": texts}


def _chunk(text: str, page: int, exact_hash: str) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=f"{page}:{exact_hash}",
        collection_id="docs",
        lineage_id="line",
        anchor_id=exact_hash,
        version=1,
        modality="text",
        exact_hash=exact_hash,
        text_content=text,
        page_num=page,
        section_path="Doc",
        valid_from=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_later_range_does_not_renumber_an_absolute_first_page(tmp_path: Path):
    pdf = tmp_path / "two.pdf"
    _text_pdf(pdf, ["page one", "page two"])
    units, headings = units_from_document(
        _pages_document([(1, "Must stay page one")]),
        pdf,
        root_section="Doc",
        cfg=ParserConfig(),
        page_range=(2, 2),
    )
    assert units == []
    assert headings == []


def test_fingerprint_signatures_keep_native_and_fallback_together(monkeypatch, tmp_path: Path):
    pdf = tmp_path / "sample.pdf"
    _text_pdf(pdf, ["Example page content."])
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: True)
    monkeypatch.setattr(DoclingParser, "_parse_with_docling_sdk", lambda self, *_a, **_k: ([], []))
    native = DoclingParser(ParserConfig()).parse_file(pdf)
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    monkeypatch.delenv("DELTARAG_DOCLING_SERVE_URL", raising=False)
    fallback = DoclingParser(ParserConfig()).parse_file(pdf)
    monkeypatch.setenv("DELTARAG_DOCLING_SERVE_URL", "http://docling:5001")
    monkeypatch.setattr(
        "deltarag.parsers.docling_serve.fetch_document", lambda *_a, **_k: _pages_document([(1, "Example page content.")])
    )
    sidecar = DoclingParser(ParserConfig()).parse_file(pdf)
    assert _page_hashes(native.page_fingerprints) == _page_hashes(fallback.page_fingerprints)
    assert _page_hashes(sidecar.page_fingerprints) != _page_hashes(fallback.page_fingerprints)


def test_sidecar_failure_is_not_cached_or_mixed_as_sidecar_pages(monkeypatch, tmp_path: Path):
    first = tmp_path / "v1.pdf"
    second = tmp_path / "v2.pdf"
    _text_pdf(first, ["ALPHA-PAGE-ONE stays in the document.", "ALPHA-PAGE-TWO is the old page."])
    _text_pdf(second, ["ALPHA-PAGE-ONE stays in the document.", "BETA-PAGE-TWO replaces the old page."])
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    monkeypatch.setenv("DELTARAG_DOCLING_SERVE_URL", "http://docling:5001")
    monkeypatch.setattr(
        "deltarag.parsers.docling_serve.fetch_document",
        lambda *_a, **_k: _pages_document([
            (1, "SIDECAR-ONLY page one"),
            (2, "SIDECAR-ONLY page two"),
        ]),
    )
    parsed = DoclingParser(ParserConfig()).parse_file(first, title="Doc")
    chunks = [_chunk(unit.text_content, unit.page_num or 1, unit.exact_hash) for unit in parsed.units]
    assert parsed.parser_used == "docling-serve"
    assert any("SIDECAR-ONLY" in unit.text_content for unit in parsed.units)

    monkeypatch.setattr(
        "deltarag.parsers.docling_serve.fetch_document",
        lambda *_a, **_k: (_ for _ in ()).throw(DoclingServeError("down")),
    )
    mixed = DoclingParser(ParserConfig()).parse_file(
        second,
        title="Doc",
        prev_page_fingerprints=parsed.page_fingerprints,
        prev_active_chunks=chunks,
    )
    assert mixed.parser_used == "pymupdf-xycut-fallback"
    assert mixed.pages_skipped == 0
    assert all("SIDECAR-ONLY" not in unit.text_content for unit in mixed.units)
    assert any("ALPHA-PAGE-ONE" in unit.text_content for unit in mixed.units)
    assert any("BETA-PAGE-TWO" in unit.text_content for unit in mixed.units)
    monkeypatch.delenv("DELTARAG_DOCLING_SERVE_URL")
    plain = DoclingParser(ParserConfig()).parse_file(second, title="Doc")
    assert _page_hashes(mixed.page_fingerprints) == _page_hashes(plain.page_fingerprints)

    monkeypatch.setenv("DELTARAG_DOCLING_SERVE_URL", "http://docling:5001")
    monkeypatch.setattr(
        "deltarag.parsers.docling_serve.fetch_document",
        lambda *_a, **_k: _pages_document([
            (1, "SIDECAR-ONLY page one"),
            (2, "SIDECAR-RECOVERED page two"),
        ]),
    )
    recovered = DoclingParser(ParserConfig()).parse_file(
        second, title="Doc", prev_page_fingerprints=mixed.page_fingerprints
    )
    assert recovered.parser_used == "docling-serve"
    assert recovered.pages_skipped == 0
    assert any("SIDECAR-RECOVERED" in unit.text_content for unit in recovered.units)
    assert _page_hashes(recovered.page_fingerprints) != _page_hashes(mixed.page_fingerprints)
