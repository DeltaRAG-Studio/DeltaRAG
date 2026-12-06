from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pymupdf

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.models import BBox, ParsedUnit
from deltarag.parsers import docling_parser
from deltarag.parsers.base import ParseResult
from deltarag.parsers.page_skip import parse_page_manifest


def write_revision(path: Path, heading: str) -> None:
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 70), heading, fontsize=21)
        page.insert_text(
            (72, 115),
            "The document provides procedures and safety guidance for hardware maintenance.",
            fontsize=11,
        )
        page = document.new_page()
        page.insert_text((72, 70), "1.1 Power Supply", fontsize=16)
        page.insert_text(
            (72, 115),
            "Circuit breakers and power supplies must be checked before maintenance.",
            fontsize=11,
        )
        document.save(path)


async def test_skip_does_not_reuse_subsection_under_renamed_parent(tmp_path, monkeypatch):
    monkeypatch.setattr("deltarag.parsers.docling_parser.is_docling_installed", lambda: False)
    draft, final = tmp_path / "draft.pdf", tmp_path / "final.pdf"
    write_revision(draft, "1. Legacy Maintenance")
    write_revision(final, "1. Updated Maintenance")
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(tmp_path / "index.db")
    config.storage.cas_dir = str(tmp_path / "blobs")
    config.models.embedding.provider = "mock"
    config.parser.enable_page_skip = True
    service = DeltaRAGService(config)
    await service.start()
    try:

        async def publish(path):
            return await service.upsert_file(
                collection_name="default", external_id="manual.pdf", file_path=path, title="Manual"
            )

        old = await publish(draft)
        fingerprint_calls = []
        fingerprint = docling_parser.compute_pdf_page_fingerprints

        def track_fingerprints(path, **kwargs):
            fingerprint_calls.append(path)
            return fingerprint(path, **kwargs)

        monkeypatch.setattr(docling_parser, "compute_pdf_page_fingerprints", track_fingerprints)
        actual = await publish(final)
        assert fingerprint_calls == [final]
        old_chunks = await service.storage.get_chunks_for_version(old.lineage_id, old.version)
        current_chunks = await service.storage.get_chunks_for_version(
            actual.lineage_id, actual.version
        )
        reference = service.parser.parse_file(final, title="Manual")
        assert any(
            chunk.page_num == 2 and chunk.section_path == "1. Legacy Maintenance > 1.1 Power Supply"
            for chunk in old_chunks
        )
        assert any(
            chunk.page_num == 2
            and chunk.section_path == "1. Updated Maintenance > 1.1 Power Supply"
            for chunk in current_chunks
        )
        assert actual.summary.pages_skipped == 0
        assert sorted(
            (chunk.page_num, chunk.section_path, chunk.text_content) for chunk in current_chunks
        ) == sorted(
            (unit.page_num, unit.section_path, unit.text_content) for unit in reference.units
        )
    finally:
        await service.stop()


_AUDIT = "Archive the quarterly cryptographic audit record after verifying its signature."
_CALIBRATION = "Calibrate the voltage meter against a certified standard before inspection."


def _write_cross_page_revision(path: Path, *, revised: bool) -> None:
    with pymupdf.open() as document:
        page = document.new_page()
        heading = "1. Revised Inspection" if revised else "1. Legacy Inspection"
        page.insert_text((72, 70), heading, fontsize=21)
        if revised:
            page = document.new_page()
            page.insert_text((72, 70), "1.1 Inspection Log", fontsize=16)
        order = (_CALIBRATION, _AUDIT) if revised else (_AUDIT, _CALIBRATION)
        for i, text in enumerate(order):
            page.insert_text((98 if revised else 72, 140 + i * 100), text, fontsize=11)
        page = document.new_page()
        page.insert_text((72, 70), "1.2 Power Supply", fontsize=16)
        page.insert_text(
            (72, 130),
            "Circuit breakers and power supplies must be checked before maintenance.",
            fontsize=11,
        )
        document.save(path)


async def test_full_pdf_fallback_reuses_body_vectors_and_rebuilds_references(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(docling_parser, "is_docling_installed", lambda: False)
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "index.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    service = DeltaRAGService(cfg)
    draft, final = tmp_path / "draft.pdf", tmp_path / "final.pdf"
    _write_cross_page_revision(draft, revised=False)
    _write_cross_page_revision(final, revised=True)
    await service.start()
    try:
        first = await service.upsert_file(
            collection_name="default", external_id="inspection.pdf", file_path=draft,
            title="Inspection Manual",
        )
        old = await service.storage.get_version_chunks_with_embeddings(first.lineage_id, 1)

        embed = AsyncMock(wraps=service.embedder.embed_items)
        monkeypatch.setattr(service.embedder, "embed_items", embed)
        parse_layout = Mock(wraps=service.parser._parse_pdf_pymupdf_fallback)
        monkeypatch.setattr(service.parser, "_parse_pdf_pymupdf_fallback", parse_layout)
        second = await service.upsert_file(
            collection_name="default", external_id="inspection.pdf", file_path=final,
            title="Inspection Manual",
        )
        embedded = {item.text for call in embed.await_args_list for item in call.args[0]}
        assert embedded.isdisjoint(chunk.text_content for chunk in old)
        sparse_parse, full_parse = parse_layout.call_args_list
        assert sparse_parse.args[1] is not None
        assert full_parse.args[1] is None
        assert second.summary.pages_skipped == 0
        assert second.summary.shifted == second.summary.total_new_units == 3
        assert second.summary.reuse_ratio == 1.0

        current = await service.storage.get_version_chunks_with_embeddings(first.lineage_id, 2)
        expected = service.parser.parse_file(final, title="Inspection Manual")
        assert [(c.exact_hash, c.page_num, c.bbox, c.section_path) for c in current] == [
            (u.exact_hash, u.page_num, u.bbox, u.section_path) for u in expected.units
        ]
        assert [c.text_content for c in current if c.page_num == 2] == [_CALIBRATION, _AUDIT]
        lineage = await service.get_document_by_lineage(first.lineage_id)
        assert lineage is not None
        assert parse_page_manifest(lineage.page_fingerprints["2"])["chunk_order"] == [
            c.chunk_id for c in current if c.page_num == 2
        ]
        old_by_hash = {c.exact_hash: c for c in old}
        for chunk in current:
            previous = old_by_hash[chunk.exact_hash]
            assert chunk.embedding is not None and chunk.embedding == previous.embedding
            assert chunk.page_num != previous.page_num
            assert chunk.section_path != previous.section_path

        hit = await service.search(collection_name="default", query=_AUDIT, latency_mode="fast")
        audit = next(c for c in current if c.text_content == _AUDIT)
        previous = old_by_hash[audit.exact_hash]
        assert audit.bbox is not None and audit.bbox != previous.bbox
        assert hit.hits[0].chunk.chunk_id == audit.chunk_id
        assert (hit.hits[0].chunk.page_num, hit.hits[0].chunk.bbox, hit.hits[0].chunk.section_path) == (
            audit.page_num, audit.bbox, audit.section_path
        )
    finally:
        await service.stop()


async def test_shifted_parser_output_can_clear_stale_bbox_without_embedding(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "index.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    service = DeltaRAGService(cfg)
    await service.start()
    try:
        before = ParsedUnit(
            modality="text", text_content=_AUDIT, page_num=1, section_path="Old",
            bbox=BBox(l=0.1, t=0.2, r=0.8, b=0.3),
        )
        after = before.model_copy(update={"page_num": 2, "section_path": "Revised", "bbox": None})

        async def publish(unit: ParsedUnit):
            return await service.upsert_parsed(
                collection_name="default", external_id="inspection.pdf", title="Inspection",
                parsed=ParseResult(units=[unit], source_format="pdf"),
            )

        first = await publish(before)
        embed = AsyncMock(side_effect=AssertionError("exact content was embedded again"))
        monkeypatch.setattr(service.embedder, "embed_items", embed)
        second = await publish(after)
        embed.assert_not_awaited()

        [old] = await service.storage.get_version_chunks_with_embeddings(first.lineage_id, 1)
        [current] = await service.storage.get_version_chunks_with_embeddings(second.lineage_id, 2)
        assert old.bbox == before.bbox
        assert current.embedding is not None and current.embedding == old.embedding
        assert (current.page_num, current.bbox, current.section_path) == (2, None, "Revised")
    finally:
        await service.stop()
