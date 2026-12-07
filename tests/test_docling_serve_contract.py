"""Contract for the official Docling Serve v1.41.0 multipart convert API."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pymupdf as fitz
import pytest
import yaml

import deltarag.engine.service  # noqa: F401  # service must load before the parsers package
from deltarag.config import ParserConfig
from deltarag.models import ChunkRecord
from deltarag.parsers import docling_parser as parser_mod
from deltarag.parsers.docling_parser import DoclingParser
from deltarag.parsers.docling_serve import (
    CONVERT_PATH,
    DOCLING_SERVE_IMAGE,
    DoclingServeError,
    convert_form_fields,
    fetch_document,
    parse_convert_payload,
)
from deltarag.parsers.docling_serve_document import (
    accepted_page_numbers,
    clip_rect,
    units_from_document,
)
from deltarag.parsers.factory import active_parser_backend, health_parser_backend

ROOT = Path(__file__).resolve().parents[1]


def _pdf(path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=200, height=100)
    page.draw_rect(fitz.Rect(20, 20, 80, 60), color=(1, 0, 0), fill=(1, 0, 0))
    doc.save(path)
    doc.close()


def _document() -> dict:
    return {
        "body": {
            "children": [
                {"$ref": "#/groups/0"},
                {"$ref": "#/texts/0"},
                {"$ref": "#/pictures/0"},
                {"$ref": "#/tables/0"},
            ]
        },
        "groups": [{"children": [{"$ref": "#/texts/1"}]}],
        "texts": [
            {
                "label": "section_header",
                "text": "Methods",
                "level": 2,
                "prov": [{
                    "page_no": 1,
                    "bbox": {"l": 10, "t": 90, "r": 80, "b": 80, "coord_origin": "BOTTOMLEFT"},
                }],
            },
            {"label": "text", "text": "Grouped intro", "prov": [{"page_no": 1, "bbox": {
                "l": 10, "t": 70, "r": 90, "b": 60, "coord_origin": "BOTTOMLEFT",
            }}]},
            {"label": "caption", "text": "Red square"},
        ],
        "pictures": [{
            "label": "picture",
            "captions": [{"$ref": "#/texts/2"}],
            "prov": [{"page_no": 1, "bbox": {
                "l": 20, "t": 80, "r": 80, "b": 40, "coord_origin": "BOTTOMLEFT",
            }}],
        }],
        "tables": [{
            "label": "table",
            "data": {"grid": [[{"text": "A"}, {"text": "B"}], [{"text": "1"}, {"text": "2"}]]},
            "prov": [{"page_no": 1, "bbox": {
                "l": 10, "t": 30, "r": 90, "b": 10, "coord_origin": "BOTTOMLEFT",
            }}],
        }],
    }


def _payload(document: dict, status: str = "success") -> dict:
    return {
        "document": {"filename": "sample.pdf", "json_content": document},
        "status": status,
        "errors": [],
        "processing_time": 0.2,
    }


def test_form_fields_repeat_lists_and_keep_ocr_local():
    fields = convert_form_fields(page_range=(2, 4), do_table_structure=True)
    assert fields.count(("page_range", "2")) == 1
    assert fields.count(("page_range", "4")) == 1
    assert ("to_formats", "json") in fields
    assert ("do_ocr", "false") in fields
    assert ("include_images", "false") in fields
    assert ("image_export_mode", "placeholder") in fields
    assert all(name != "do_pdf_heading_hierarchy" for name, _value in fields)
    assert all(name != "pdf_backend" for name, _value in fields)


def test_multipart_request_matches_documented_file_endpoint(tmp_path: Path):
    pdf = tmp_path / "sample.pdf"
    _pdf(pdf)
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = request.content
        return httpx.Response(200, json=_payload(_document()))

    content = fetch_document(
        "http://docling:5001",
        pdf,
        convert_form_fields(page_range=(1, 2), do_table_structure=False),
        transport=httpx.MockTransport(handler),
    )
    body = seen["body"]
    assert seen["path"] == CONVERT_PATH
    assert content["texts"][0]["text"] == "Methods"
    assert b'name="files"' in body
    assert b'filename="sample.pdf"' in body
    assert body.count(b'name="to_formats"') == 1
    assert body.count(b'name="page_range"') == 2
    assert b"name=\"do_ocr\"" in body and b"false" in body


def test_response_requires_json_content_and_success_status():
    assert parse_convert_payload(_payload(_document()))["pictures"]
    with pytest.raises(DoclingServeError, match="partial_success"):
        parse_convert_payload(_payload(_document(), "partial_success"))
    with pytest.raises(DoclingServeError, match="failure"):
        parse_convert_payload(_payload(_document(), "failure"))
    with pytest.raises(DoclingServeError, match="json_content"):
        parse_convert_payload({"document": {"filename": "x"}, "status": "success"})


def test_page_numbers_stay_absolute_inside_the_request_and_pdf():
    assert accepted_page_numbers([2], (2, 2), page_count=2) == [2]
    assert accepted_page_numbers([5, 6, 7], (5, 7), page_count=7) == [5, 6, 7]
    # v1.41.0 does not restart a range at 1, so an absolute page 1 is not moved.
    assert accepted_page_numbers([1, 2, 3], (5, 7), page_count=7) == []
    assert accepted_page_numbers([1, 2], None, page_count=2) == [1, 2]
    assert accepted_page_numbers([0, 2, 4], (1, 2), page_count=3) == [2]


def test_provenance_boxes_convert_to_pymupdf_top_left():
    absolute = clip_rect(200, 100, {"l": 20, "t": 80, "r": 80, "b": 40, "coord_origin": "BOTTOMLEFT"})
    normalized = clip_rect(200, 100, {"l": 0.1, "t": 0.8, "r": 0.4, "b": 0.4, "coord_origin": "BOTTOMLEFT"})
    top_left = clip_rect(200, 100, {"l": 20, "t": 20, "r": 80, "b": 60, "coord_origin": "TOPLEFT"})
    assert absolute == pytest.approx((20, 20, 80, 60))
    assert normalized == pytest.approx((20, 20, 80, 60))
    assert top_left == pytest.approx((20, 20, 80, 60))
    # Edges inside 0..1 are normalized even when they were meant as points.
    tiny = clip_rect(200, 100, {"l": 0.2, "t": 0.2, "r": 0.4, "b": 0.8, "coord_origin": "BOTTOMLEFT"})
    assert tiny[0] == pytest.approx(40)


def test_sidecar_document_crops_locally_and_names_the_backend(monkeypatch, tmp_path: Path):
    pdf = tmp_path / "sample.pdf"
    _pdf(pdf)
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    monkeypatch.setenv("DELTARAG_DOCLING_SERVE_URL", "http://docling:5001")
    monkeypatch.setattr(
        "deltarag.parsers.docling_serve.fetch_document", lambda *_args, **_kwargs: _document()
    )
    parsed = DoclingParser(ParserConfig()).parse_file(pdf)
    assert parsed.parser_used == "docling-serve"
    texts = [unit.text_content for unit in parsed.units]
    assert "Grouped intro" in texts
    picture = next(unit for unit in parsed.units if unit.modality == "visual_region")
    assert picture.text_content == "Red square"
    assert picture.image_bytes
    assert picture.bbox is not None
    assert (picture.bbox.l, picture.bbox.t, picture.bbox.r, picture.bbox.b) == (0.1, 0.2, 0.4, 0.6)
    table = next(unit for unit in parsed.units if unit.text_content.startswith("| A |"))
    assert "\n| --- | --- |\n" in table.text_content
    assert "Methods" in [node.title for node in parsed.toc_tree]


def test_installed_docling_wins_and_pdf_sidecar_errors_fall_back(monkeypatch, tmp_path: Path):
    pdf = tmp_path / "sample.pdf"
    _pdf(pdf)
    calls: list[str] = []
    monkeypatch.setenv("DELTARAG_DOCLING_SERVE_URL", "http://docling:5001")
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: True)
    monkeypatch.setattr(
        DoclingParser, "_parse_with_docling_sdk", lambda self, *_args, **_kwargs: calls.append("sdk") or ([], [])
    )
    monkeypatch.setattr(
        "deltarag.parsers.docling_serve.fetch_document", lambda *_a, **_k: calls.append("serve")
    )
    native = DoclingParser(ParserConfig()).parse_file(pdf)
    assert native.parser_used == "docling"
    assert calls == ["sdk"]

    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)

    def fail(*_args, **_kwargs):
        raise DoclingServeError("timeout")

    monkeypatch.setattr("deltarag.parsers.docling_serve.fetch_document", fail)
    fallback = DoclingParser(ParserConfig()).parse_file(pdf)
    assert fallback.parser_used == "pymupdf-xycut-fallback"


def test_active_backend_follows_install_then_sidecar_then_pymupdf(monkeypatch):
    monkeypatch.setattr("deltarag.parsers.factory.is_docling_installed", lambda: False)
    monkeypatch.delenv("DELTARAG_DOCLING_SERVE_URL", raising=False)
    assert active_parser_backend() == "pymupdf"
    assert health_parser_backend("docling") == "pymupdf"
    monkeypatch.setenv("DELTARAG_DOCLING_SERVE_URL", "http://docling:5001/")
    assert active_parser_backend() == "docling-serve"
    assert health_parser_backend("mineru") == "mineru"
    monkeypatch.setattr("deltarag.parsers.factory.is_docling_installed", lambda: True)
    assert active_parser_backend() == "docling"
    assert health_parser_backend("docling") == "docling"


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


def test_convert_streams_the_pdf_and_ignores_proxy_env(monkeypatch, tmp_path: Path):
    pdf = tmp_path / "sample.pdf"
    _pdf(pdf)
    seen: dict = {}
    original = httpx.Client

    def recording(*args, **kwargs):
        seen["trust_env"] = kwargs.get("trust_env")
        client = original(*args, **kwargs)
        post = client.post

        def wrapped(url, **post_kwargs):
            upload = post_kwargs["files"]["files"]
            seen["upload"] = upload[1]
            assert not isinstance(upload[1], (bytes, bytearray))
            assert upload[1].read(5) == b"%PDF-"
            upload[1].seek(0)
            return post(url, **post_kwargs)

        client.post = wrapped
        return client

    monkeypatch.setattr("deltarag.parsers.docling_serve.httpx.Client", recording)

    def refuse_buffer(self: Path) -> bytes:
        raise AssertionError("the PDF must be streamed from a file handle")

    monkeypatch.setattr(Path, "read_bytes", refuse_buffer)

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content
        return httpx.Response(200, json=_payload(_document()))

    fetch_document(
        "http://docling:5001",
        pdf,
        convert_form_fields(page_range=(2, 2), do_table_structure=False),
        transport=httpx.MockTransport(handler),
    )
    assert seen["trust_env"] is False
    assert b"%PDF-" in seen["body"]
    assert b'filename="sample.pdf"' in seen["body"]


def test_region_crops_open_the_pdf_once(monkeypatch, tmp_path: Path):
    pdf = tmp_path / "sample.pdf"
    _pdf(pdf)
    opens = 0
    real_open = fitz.open

    def counting(*args, **kwargs):
        nonlocal opens
        opens += 1
        return real_open(*args, **kwargs)

    monkeypatch.setattr("deltarag.parsers.docling_serve_document.fitz.open", counting)
    units, _headings = units_from_document(
        _document(), pdf, root_section="Doc", cfg=ParserConfig()
    )
    assert opens == 1
    assert any(unit.modality == "visual_region" for unit in units)
    assert any(unit.text_content.startswith("| A |") for unit in units)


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
    _pdf(pdf)
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: True)
    monkeypatch.setattr(DoclingParser, "_parse_with_docling_sdk", lambda self, *_a, **_k: ([], []))
    native = DoclingParser(ParserConfig()).parse_file(pdf)
    monkeypatch.setattr(parser_mod, "is_docling_installed", lambda: False)
    monkeypatch.delenv("DELTARAG_DOCLING_SERVE_URL", raising=False)
    fallback = DoclingParser(ParserConfig()).parse_file(pdf)
    monkeypatch.setenv("DELTARAG_DOCLING_SERVE_URL", "http://docling:5001")
    monkeypatch.setattr(
        "deltarag.parsers.docling_serve.fetch_document", lambda *_a, **_k: _document()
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


def test_compose_sidecar_is_internal_and_pinned_with_deploy_scripts():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    service = compose["services"]["docling"]
    assert service["image"] == DOCLING_SERVE_IMAGE
    assert service["profiles"] == ["docling"]
    assert "ports" not in service
    assert service["environment"]["DOCLING_SERVE_MAX_SYNC_WAIT"] == "600"
    assert compose["services"]["app"]["depends_on"]["docling"]["required"] is False
    published = " ".join(str(item) for item in compose["services"]["app"]["ports"])
    assert "5001" not in published
    for relative in ("scripts/deploy.sh", "scripts/deploy.ps1", "docker-compose.yml"):
        assert DOCLING_SERVE_IMAGE in (ROOT / relative).read_text(encoding="utf-8")
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "publish-docling-image" not in workflow
    assert "-docling" not in workflow
