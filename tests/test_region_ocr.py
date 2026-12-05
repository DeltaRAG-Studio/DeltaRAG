"""Scanned-page OCR stays off born-digital pages and reuses unchanged page fingerprints."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from benchmarks.run_ocr_vs_visual_ablation import character_error_rate, digit_accuracy
from deltarag.config import DeltaRAGConfig, ParserConfig
from deltarag.engine.retrieval import format_context_envelope
from deltarag.engine.service import DeltaRAGService
from deltarag.models import BBox, ChunkRecord
from deltarag.parsers import docling_parser as parser_mod
from deltarag.parsers.docling_parser import DoclingParser
from deltarag.parsers.ocr import OCRRegionRequest, OCRRegionResult, resolve_ocr_provider
from deltarag.parsers.page_skip import (
    compute_pdf_page_fingerprints,
    has_reliable_text_layer,
    parse_page_manifest,
    triage_pdf_page,
)


class CountingOCR:
    model_signature = "mock-ocr-v1"
    available = True
    unavailable_reason = ""

    def __init__(self, text: str = "OCRTOKEN 8841", confidence: float = 0.2) -> None:
        self.text = text
        self.confidence = confidence
        self.calls: list[bytes] = []

    def recognize_regions(self, page_png: bytes, regions: list[OCRRegionRequest]) -> list[OCRRegionResult]:
        self.calls.append(page_png)
        return [
            OCRRegionResult(bbox=region.bbox, text=self.text, confidence=self.confidence)
            for region in regions
        ]


def _parser(tmp_path: Path, *, fallback: str = "scanned_only") -> DoclingParser:
    cfg = ParserConfig(
        ocr_fallback=fallback,  # type: ignore[arg-type]
        ocr_cache_dir=str(tmp_path / "ocr-cache"),
        ocr_confidence_threshold=0.55,
    )
    parser = DoclingParser(cfg)
    parser._ocr_provider = CountingOCR()
    return parser


def _pixmap(color: tuple[int, int, int]) -> fitz.Pixmap:
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 90, 120), 0)
    pix.set_rect(pix.irect, color)
    return pix


def _save_scanned(path: Path, colors: list[tuple[int, int, int]]) -> None:
    doc = fitz.open()
    for color in colors:
        page = doc.new_page(width=320, height=420)
        page.insert_image(page.rect, pixmap=_pixmap(color))
    doc.save(path)
    doc.close()


def _save_born_digital(path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=320, height=420)
    page.insert_text(
        (48, 72),
        "This born-digital paragraph is long enough to stay off the OCR path entirely.",
        fontsize=11,
    )
    page.insert_image(fitz.Rect(48, 120, 140, 180), pixmap=_pixmap((20, 40, 60)))
    doc.save(path)
    doc.close()


def test_triage_keeps_readable_pages_and_flags_garbled_text():
    assert has_reliable_text_layer("This sentence is ordinary readable prose for a report.")
    assert not has_reliable_text_layer("")
    assert not has_reliable_text_layer("§¶¤¥§¶¤¥§¶¤¥")

    garbled = fitz.open()
    page = garbled.new_page()
    page.insert_text((72, 72), "§¶¤¥§¶¤¥§¶¤¥§¶¤¥", fontsize=12)
    assert triage_pdf_page(page) != "scanned"
    page.insert_image(page.rect, pixmap=_pixmap((10, 10, 10)), overlay=False)
    assert triage_pdf_page(page) == "scanned"
    garbled.close()

    born = fitz.open()
    page = born.new_page()
    page.insert_text(
        (48, 72),
        "Quarterly revenue remained readable and this sentence is long enough.",
        fontsize=11,
    )
    page.insert_image(fitz.Rect(48, 140, 120, 190), pixmap=_pixmap((10, 10, 10)))
    assert triage_pdf_page(page) != "scanned"
    slide = born.new_page()
    slide.insert_text((48, 72), "Revenue", fontsize=11)
    slide.insert_image(fitz.Rect(48, 140, 120, 190), pixmap=_pixmap((10, 10, 10)))
    assert triage_pdf_page(slide) != "scanned"
    scan = born.new_page()
    scan.insert_image(scan.rect, pixmap=_pixmap((10, 10, 10)))
    scan.insert_text((48, 72), "Page 1", fontsize=11)
    assert triage_pdf_page(scan) == "scanned"
    born.close()


def test_docling_disables_document_wide_ocr():
    cfg = ParserConfig(docling_do_ocr=True)
    assert cfg.ocr_fallback == "scanned_only"
    options = SimpleNamespace(do_ocr=True)
    DoclingParser(cfg)._configure_pdf_pipeline(options)
    assert options.do_ocr is False


def test_scanned_fingerprint_uses_at_least_150_dpi_and_sees_one_pixel(monkeypatch, tmp_path: Path):
    seen: list[int] = []
    original = fitz.Page.get_pixmap

    def _record(self, *args, **kwargs):
        if "dpi" in kwargs and kwargs["dpi"] is not None:
            seen.append(int(kwargs["dpi"]))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(fitz.Page, "get_pixmap", _record)
    first = tmp_path / "scan-a.pdf"
    second = tmp_path / "scan-b.pdf"
    _save_scanned(first, [(255, 255, 255)])
    _save_scanned(second, [(255, 255, 254)])
    left = compute_pdf_page_fingerprints(first, parser_signature="docling:150")
    right = compute_pdf_page_fingerprints(second, parser_signature="docling:150")
    assert seen
    assert min(seen) >= 150
    assert parse_page_manifest(left["1"])["page_hash"] != parse_page_manifest(right["1"])["page_hash"]


def test_born_digital_page_does_not_call_ocr(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    pdf = tmp_path / "born.pdf"
    _save_born_digital(pdf)
    parser = _parser(tmp_path)
    parsed = parser.parse_file(pdf, title="Born")
    provider = parser._ocr_provider
    assert isinstance(provider, CountingOCR)
    assert provider.calls == []
    assert all(not unit.ocr_model for unit in parsed.units)
    assert any(unit.modality == "text" for unit in parsed.units)


def test_scanned_page_keeps_image_bbox_and_low_confidence(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    pdf = tmp_path / "scan.pdf"
    _save_scanned(pdf, [(240, 240, 240)])
    parser = _parser(tmp_path)
    parsed = parser.parse_file(pdf, title="Scan")
    provider = parser._ocr_provider
    assert isinstance(provider, CountingOCR)
    assert len(provider.calls) == 1
    visual = [unit for unit in parsed.units if unit.modality == "visual_region"]
    assert visual
    unit = visual[0]
    assert unit.image_bytes
    assert unit.bbox is not None
    assert unit.ocr_model == "mock-ocr-v1"
    assert unit.ocr_confidence == pytest.approx(0.2)
    assert unit.needs_visual_verification is True
    assert "OCRTOKEN 8841" in unit.text_content

    again = parser.parse_file(pdf, title="Scan")
    assert len(provider.calls) == 1
    assert again.units[0].text_content == unit.text_content


def test_incremental_ocr_reruns_only_the_dirty_page(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    first_pdf = tmp_path / "v1.pdf"
    second_pdf = tmp_path / "v2.pdf"
    _save_scanned(first_pdf, [(255, 0, 0), (0, 0, 255)])
    _save_scanned(second_pdf, [(255, 0, 0), (0, 255, 0)])
    parser = _parser(tmp_path)
    first = parser.parse_file(first_pdf, title="Pages")
    provider = parser._ocr_provider
    assert isinstance(provider, CountingOCR)
    assert len(provider.calls) == 2
    second = parser.parse_file(
        second_pdf,
        title="Pages",
        prev_page_fingerprints=first.page_fingerprints,
        prev_active_chunks=[],
    )
    assert len(provider.calls) == 3
    assert second.pages_skipped == 1


def test_enabling_ocr_invalidates_a_previous_scan_without_ocr(monkeypatch, tmp_path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    pdf = tmp_path / "scan.pdf"
    _save_scanned(pdf, [(255, 0, 0)])
    previous = _parser(tmp_path, fallback="off").parse_file(pdf)
    parser = _parser(tmp_path)
    with_ocr = parser.parse_file(pdf, prev_page_fingerprints=previous.page_fingerprints)
    assert with_ocr.pages_skipped == 0
    assert len(parser._ocr_provider.calls) == 1
    assert with_ocr.units[0].ocr_model == "mock-ocr-v1"


def test_ocr_metrics_and_disabled_provider():
    assert character_error_rate("kitten", "sitting") > 0
    assert character_error_rate("same", "same") == 0
    assert digit_accuracy("total 42 and 7", "42 / 7") == 1
    assert digit_accuracy("total 41", "42") < 1
    missing = resolve_ocr_provider("none")
    assert missing.available is False
    assert missing.unavailable_reason


def _cfg(tmp_path: Path) -> DeltaRAGConfig:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "ocr.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "none"
    cfg.parser.ocr_fallback = "scanned_only"
    cfg.parser.ocr_cache_dir = str(tmp_path / "ocr-cache")
    cfg.parser.ocr_confidence_threshold = 0.55
    return cfg


async def test_search_hit_exposes_ocr_confidence_and_image(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    pdf = tmp_path / "scan.pdf"
    _save_scanned(pdf, [(250, 250, 250)])
    svc = DeltaRAGService(_cfg(tmp_path))
    await svc.start()
    svc.parser._ocr_provider = CountingOCR()
    try:
        await svc.upsert_file(
            collection_name="scans",
            external_id="docs/scan.pdf",
            file_path=pdf,
            title="Scan",
        )
        found = await svc.search(collection_name="scans", query="OCRTOKEN 8841", top_k=3, latency_mode="fast")
        assert found.hits
        hit = found.hits[0]
        assert hit.needs_visual_verification is True
        assert hit.ocr_confidence == pytest.approx(0.2)
        assert hit.chunk.blob_uri
        envelope = hit.context_envelope
        assert "OCRConfidence: 0.20" in envelope
        assert "NeedsVisualVerification: true" in envelope
        assert hit.chunk.blob_uri in envelope
    finally:
        await svc.stop()


def test_envelope_mentions_visual_asset_without_a_live_index():
    chunk = ChunkRecord(
        chunk_id="c",
        collection_id="col",
        lineage_id="lin",
        anchor_id="a",
        version=1,
        modality="visual_region",
        exact_hash="h",
        text_content="OCRTOKEN 8841",
        blob_uri="blobs/page.png",
        valid_from=datetime(2024, 1, 1, tzinfo=UTC),
        ocr_model="mock-ocr-v1",
        ocr_confidence=0.2,
        needs_visual_verification=True,
        bbox=BBox(l=0, t=0, r=1, b=1),
    )
    text = format_context_envelope(chunk)
    assert "OCRConfidence: 0.20" in text
    assert "blobs/page.png" in text
