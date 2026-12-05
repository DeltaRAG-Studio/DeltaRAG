"""Numbered PDF field locations survive parsing, index writes, and search."""

from pathlib import Path

import pymupdf as fitz

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.parsers import docling_parser as parser_mod


def _form_pdf(path: Path) -> None:
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        for y in [100, 180, 260, 340]:
            page.draw_line(fitz.Point(35, y), fitz.Point(555, y))
        for label, x, y, text in (
            ("1a", 47, 113, "Primary applicant registration name and mailing details"),
            ("1b", 316, 113, "Identifier for the primary applicant"),
            ("2", 47, 202, "Previous address used on the last registration"),
            ("3", 47, 282, "Reference number for the transcript application"),
        ):
            page.insert_text((x, y), f"{label} {text}", fontsize=10)
            widget = fitz.Widget()
            widget.field_name = f"field-{label}"
            widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
            widget.rect = fitz.Rect(x, y + 3, x + 165, y + 19)
            page.add_widget(widget)
        doc.save(path)


async def test_form_line_is_an_indexed_citation_location(monkeypatch, tmp_path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "forms.sqlite")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    pdf = tmp_path / "form.pdf"
    _form_pdf(pdf)
    service = DeltaRAGService(cfg)
    await service.start()
    try:
        receipt = await service.upsert_file(
            collection_name="forms",
            external_id="form",
            file_path=pdf,
        )
        chunks = await service.storage.get_chunks_for_version(receipt.lineage_id, 1)
        assert {chunk.bbox.form_line for chunk in chunks if chunk.bbox} == {"1a", "1b", "2", "3"}
        response = await service.search(
            collection_name="forms",
            query="Identifier for the primary applicant",
            latency_mode="fast",
            top_k=4,
        )
        found = next(hit for hit in response.hits if hit.chunk.text_content.startswith("1b"))
        assert "Form line: 1b" in found.context_envelope
        assert "Form line" not in found.chunk.section_path
    finally:
        await service.stop()
