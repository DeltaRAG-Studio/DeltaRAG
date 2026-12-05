"""Reading order, weak headings, and structure-confidence gating. No generative model."""

from __future__ import annotations

from pathlib import Path

import pymupdf as fitz
import pytest

from deltarag.config import DeltaRAGConfig, ParserConfig
from deltarag.engine.retrieval import blend_rerank_with_tree_prior
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.toc_semantics import (
    score_toc_soft_scoping,
    select_toc_recall_sections,
)
from deltarag.models import BBox, ParsedUnit, TocNodeVector
from deltarag.parsers import docling_parser as parser_mod
from deltarag.parsers.docling_parser import DoclingParser
from deltarag.parsers.heading_infer import (
    TextBlockObs,
    judge_heading,
    refine_numbering_continuity,
)


def _parser() -> DoclingParser:
    return DoclingParser(ParserConfig())


def _cfg(tmp_path: Path) -> DeltaRAGConfig:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "weak.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.storage.default_embedding_dim = 1024
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "mock"
    return cfg


def _write_pdf(path: Path, pages: list[list[tuple]]) -> None:
    doc = fitz.open()
    for lines in pages:
        page = doc.new_page(width=600, height=800)
        for item in lines:
            x, y, text, size = item[:4]
            font = item[4] if len(item) > 4 else "helv"
            page.insert_text((x, y), text, fontname=font, fontsize=size)
    doc.save(str(path))
    doc.close()


def test_merge_sort_follows_reading_order_not_y():
    units = [
        ParsedUnit(
            modality="text",
            text_content="right-column",
            page_num=1,
            reading_order=2,
            bbox=BBox(l=0.6, t=0.1, r=0.9, b=0.2),
            exact_hash="r",
        ),
        ParsedUnit(
            modality="text",
            text_content="left-column",
            page_num=1,
            reading_order=1,
            bbox=BBox(l=0.1, t=0.5, r=0.4, b=0.7),
            exact_hash="l",
        ),
    ]
    units.sort(key=lambda unit: (unit.page_num or 0, unit.reading_order))
    assert [unit.text_content for unit in units] == ["left-column", "right-column"]


def test_two_column_pdf_keeps_column_reading_order(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    pdf = tmp_path / "twocol.pdf"
    _write_pdf(
        pdf,
        [[
            (40, 60, "Quarterly banner across the top of the page.", 11),
            (40, 160, "Left column revenue summary paragraph one.", 11),
            (40, 460, "Left column operating margin paragraph two.", 11),
            (340, 150, "Right column cash flow outlook paragraph three.", 11),
            (340, 440, "Right column capital expenditure paragraph four.", 11),
            (297, 768, "17", 10),
        ]],
    )
    parsed = _parser().parse_file(pdf, title="Two Column")
    assert parsed.parser_used == "pymupdf-xycut-fallback"
    texts = [unit.text_content for unit in parsed.units if unit.modality == "text"]
    orders = [unit.reading_order for unit in parsed.units if unit.modality == "text"]
    assert orders == sorted(orders)
    left_bottom = next(i for i, text in enumerate(texts) if "operating margin" in text)
    right_top = next(i for i, text in enumerate(texts) if "cash flow" in text)
    assert left_bottom < right_top
    y_order = sorted(
        (unit for unit in parsed.units if unit.modality == "text" and unit.bbox),
        key=lambda unit: unit.bbox.t if unit.bbox else 0.0,
    )
    assert [unit.text_content for unit in y_order] != texts


async def test_pdf_snapshot_and_skipped_page_keep_reading_order(monkeypatch, tmp_path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    path = tmp_path / "columns.pdf"
    columns = [
        (40, 160, "The first left paragraph explains local sales results.", 11),
        (40, 450, "The second left paragraph details quarterly changes.", 11),
        (340, 150, "The first right paragraph summarizes market effects.", 11),
        (340, 440, "The second right paragraph discusses external risks.", 11),
        (297, 768, "17", 10),
    ]
    svc = DeltaRAGService(_cfg(tmp_path))
    await svc.start()
    try:
        def write(detail):
            path.unlink(missing_ok=True)
            _write_pdf(
                path, [columns, [(40, 110, detail, 11)]]
            )

        async def ingest():
            return await svc.upsert_file(
                collection_name="columns", external_id="paper", file_path=path
            )

        write("The appendix includes the financial totals for the past fiscal year.")
        first = await ingest()
        columns[0] = (40, 160, "The revised left paragraph explains local sales results.", 11)
        write("The appendix includes the financial totals for the past fiscal year.")
        await ingest()
        write("The appendix now includes operating debt for the past three years.")
        third = await ingest()
        assert third.summary.pages_skipped == 1
        for version in (2, 3):
            chunks = await svc.storage.get_chunks_for_version(first.lineage_id, version)
            text = [
                chunk.text_content for chunk in chunks
                if chunk.page_num == 1 and chunk.modality == "text"
            ]
            assert text[:4] == [row[2] for row in columns[:4]]
    finally:
        await svc.stop()


def test_twelve_point_bold_heading_over_ten_point_body(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    pdf = tmp_path / "styled.pdf"
    body = (
        "The settlement window remains ten business days for every counterparty listed here."
    )
    preface = "This introduction applies to the entire document, independent of later sections."
    _write_pdf(
        pdf,
        [[
            (72, 40, preface, 10, "helv"),
            (72, 90, "Policy Scope", 12, "hebo"),
            (72, 150, body, 10, "helv"),
        ]],
    )
    parsed = _parser().parse_file(pdf, title="Memo")
    titles = [node.title for node in parsed.toc_tree]
    assert "Policy Scope" in titles
    assert all(body not in node.title for node in parsed.toc_tree)
    node = next(node for node in parsed.toc_tree if node.title == "Policy Scope")
    assert 0.45 <= node.structure_confidence <= 0.82
    assert next(unit for unit in parsed.units if preface in unit.text_content).section_path == "Memo"
    assert next(unit for unit in parsed.units if body in unit.text_content).section_path == "Policy Scope"


def test_numbering_continuity_and_chapter_markers():
    body = TextBlockObs(1, 0, "ignored", 11, 0.0, 0.1, 4, 0.2, 1, 80)
    chapter = judge_heading(
        TextBlockObs(1, 0, "第3章 总则", 12, 0.0, 0.1, 20, 0.08, 1, 6),
        body_size=11,
        page_body_size=11,
    )
    assert chapter.is_heading and chapter.level == 1
    appendix = judge_heading(
        TextBlockObs(1, 1, "Appendix A Definitions", 11, 0.0, 0.1, 16, 0.2, 1, 22),
        body_size=11,
        page_body_size=11,
    )
    assert appendix.is_heading and appendix.level == 1
    parent = judge_heading(
        TextBlockObs(1, 0, "1. Fees", 11, 0.0, 0.1, 18, 0.1, 1, 7),
        body_size=11,
        page_body_size=11,
    )
    child = judge_heading(
        TextBlockObs(1, 1, "1.1 Late payment", 11, 0.0, 0.1, 14, 0.2, 1, 16),
        body_size=11,
        page_body_size=11,
    )
    refined = refine_numbering_continuity(
        [
            TextBlockObs(1, 0, "1. Fees", 11, 0.0, 0.1, 18, 0.1, 1, 7),
            TextBlockObs(1, 1, "1.1 Late payment", 11, 0.0, 0.1, 14, 0.2, 1, 16),
        ],
        [parent, child],
    )
    assert refined[1].confidence > child.confidence
    assert body.char_count == 80


def test_toc_prior_decays_with_structure_confidence_and_recall_closes():
    vector = [1.0, 0.0, 0.0]
    full = TocNodeVector(
        lineage_id="L",
        collection_id="C",
        version=1,
        section_path="Document",
        title="Document",
        level=1,
        anchor_embedding=vector,
        structure_confidence=1.0,
    )
    weak = full.model_copy(update={"structure_confidence": 0.0})
    half = full.model_copy(update={"structure_confidence": 0.5})
    assert score_toc_soft_scoping(vector, [weak])[("L", "Document")] == 0.0
    full_score = score_toc_soft_scoping(vector, [full])[("L", "Document")]
    half_score = score_toc_soft_scoping(vector, [half])[("L", "Document")]
    assert full_score == pytest.approx(1.0)
    assert half_score == pytest.approx(full_score * 0.5)
    priors = {("L", "Document"): 0.92}
    assert select_toc_recall_sections(priors, [weak]) == []
    assert select_toc_recall_sections(priors, [full]) == [("L", "Document")]
    assert blend_rerank_with_tree_prior(1.0, 0.0) == pytest.approx(0.92)
    assert blend_rerank_with_tree_prior(1.0, full_score) == pytest.approx(1.0)


@pytest.mark.asyncio
async def test_untitled_pdf_confidence_roundtrip_and_prior_is_off(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    pdf = tmp_path / "plain.pdf"
    _write_pdf(
        pdf,
        [[
            (72, 110, "This page has no title and uses one uniform font for every sentence here.", 11),
            (72, 160, "A second sentence continues in the same size without numbering or bold.", 11),
        ]],
    )
    parsed = _parser().parse_file(pdf, title="Plain Memo")
    assert parsed.toc_tree
    assert all(node.structure_confidence <= 0.05 for node in parsed.toc_tree)

    svc = DeltaRAGService(_cfg(tmp_path))
    await svc.start()
    try:
        receipt = await svc.upsert_file(
            collection_name="default",
            external_id="docs/plain.pdf",
            file_path=pdf,
            title="Plain Memo",
        )
        assert all(node.structure_confidence <= 0.05 for node in receipt.toc_tree)
        col = await svc.storage.get_collection("default")
        assert col is not None
        vectors = await svc.storage.get_active_toc_vectors(col.collection_id)
        assert vectors
        assert all(item.structure_confidence <= 0.05 for item in vectors)
        found = await svc.search(
            collection_name="default",
            query="uniform font sentence",
            latency_mode="fast",
            top_k=3,
        )
        assert found.hits
        assert all((hit.tree_prior_score or 0.0) == 0.0 for hit in found.hits)
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_reflow_keeps_exact_hash_and_anchor_id(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    marker = "STABLE_ANCHOR_PARAGRAPH keeps its cryptographic identity when a preface page is inserted."
    preface = "INSERTED_PREFACE_PAGE opens the memo before the unchanged paragraph continues."
    v1 = tmp_path / "v1.pdf"
    v2 = tmp_path / "v2.pdf"
    _write_pdf(v1, [[(72, 120, marker, 11)]])
    _write_pdf(v2, [[(72, 120, preface, 11)], [(72, 200, marker, 11)]])

    parser = _parser()
    first = parser.parse_file(v1, title="Memo")
    second = parser.parse_file(v2, title="Memo")
    hash_a = next(unit.exact_hash for unit in first.units if "STABLE_ANCHOR" in unit.text_content)
    moved = next(unit for unit in second.units if "STABLE_ANCHOR" in unit.text_content)
    assert moved.exact_hash == hash_a
    assert moved.page_num == 2
    assert moved.bbox is not None and moved.bbox.t != next(
        unit.bbox.t for unit in first.units if unit.bbox and "STABLE_ANCHOR" in unit.text_content
    )

    svc = DeltaRAGService(_cfg(tmp_path))
    await svc.start()
    try:
        await svc.upsert_file(
            collection_name="default", external_id="docs/reflow.pdf", file_path=v1, title="Memo"
        )
        await svc.upsert_file(
            collection_name="default", external_id="docs/reflow.pdf", file_path=v2, title="Memo"
        )
        lineage = await svc.get_document_by_external_id("default", "docs/reflow.pdf")
        assert lineage is not None
        old = await svc.storage.get_chunks_for_version(lineage.lineage_id, 1)
        new = await svc.storage.get_chunks_for_version(lineage.lineage_id, 2)
        old_hit = next(chunk for chunk in old if "STABLE_ANCHOR" in chunk.text_content)
        new_hit = next(chunk for chunk in new if "STABLE_ANCHOR" in chunk.text_content)
        assert old_hit.exact_hash == new_hit.exact_hash == hash_a
        assert old_hit.anchor_id == new_hit.anchor_id
        assert old_hit.page_num != new_hit.page_num
    finally:
        await svc.stop()
