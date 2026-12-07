"""Opt-in client for the official Docling Serve v1.41.0 sidecar.

POST /v1/convert/file is multipart/form-data. List fields are repeated
(`to_formats`, and `page_range` as two integers). A 200 response is
`{document: {filename, json_content}, status, errors, processing_time}`.
`json_content` is a DoclingDocument. Picture bytes are not requested
(`include_images=false`); PDF crops happen locally from provenance boxes.
`do_ocr=false` so scanned pages stay on DeltaRAG's region OCR.

The installed `docling` package wins over this client. PDF failures, including
the 600s sync wait, fall back to PyMuPDF. `pdf_backend` is omitted, so the
server default `docling_parse` applies. Heading hierarchy stays off; an item
`level` is kept and a missing level is 1. A successful sidecar parse is
fingerprinted as `docling-serve:{dpi}`. The historical `docling:{dpi}`
signature still covers the installed SDK and the PyMuPDF fallback, so a
failed sidecar request is replanned under that signature and is not stored
as sidecar pages.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx

from deltarag.config import ParserConfig
from deltarag.models import ParsedUnit
from deltarag.parsers.docling_serve_document import opened_pdf, units_from_document

DOCLING_SERVE_IMAGE = "ghcr.io/docling-project/docling-serve:v1.41.0"
SIDECAR_FINGERPRINT_NAME = "docling-serve"
CONVERT_PATH = "/v1/convert/file"
SYNC_WAIT_SECONDS = 600.0


class DoclingServeError(RuntimeError):
    """The sidecar did not return a usable DoclingDocument."""


def docling_serve_url() -> str:
    return os.getenv("DELTARAG_DOCLING_SERVE_URL", "").strip().rstrip("/")


def convert_form_fields(
    *, page_range: tuple[int, int] | None, do_table_structure: bool
) -> list[tuple[str, str]]:
    fields = [
        ("to_formats", "json"),
        ("do_ocr", "false"),
        ("force_ocr", "false"),
        ("include_images", "false"),
        ("image_export_mode", "placeholder"),
        ("do_table_structure", "true" if do_table_structure else "false"),
        ("document_timeout", str(int(SYNC_WAIT_SECONDS))),
    ]
    if page_range is not None:
        fields.append(("page_range", str(page_range[0])))
        fields.append(("page_range", str(page_range[1])))
    return fields


def parse_convert_payload(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise DoclingServeError("Docling Serve returned a non-object response.")
    status = str(payload.get("status") or "")
    if status != "success":
        raise DoclingServeError(f"Docling Serve status {status or 'missing'}.")
    document = payload.get("document")
    content = document.get("json_content") if isinstance(document, dict) else None
    if not isinstance(content, dict):
        raise DoclingServeError("Docling Serve response has no document.json_content.")
    return content


def _form_data(fields: list[tuple[str, str]]) -> dict[str, str | list[str]]:
    """httpx repeats a field when its value is a list. A list of pairs is not form data."""
    data: dict[str, str | list[str]] = {}
    for key, value in fields:
        current = data.get(key)
        if current is None:
            data[key] = value
        elif isinstance(current, list):
            current.append(value)
        else:
            data[key] = [current, value]
    return data


def fetch_document(
    url: str,
    file_path: Path,
    fields: list[tuple[str, str]],
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    try:
        # Stream the file once. trust_env stays off so HTTP(S)_PROXY cannot
        # redirect the configured sidecar URL.
        with file_path.open("rb") as handle, httpx.Client(
            transport=transport, timeout=SYNC_WAIT_SECONDS + 20, trust_env=False
        ) as client:
            response = client.post(
                f"{url}{CONVERT_PATH}",
                data=_form_data(fields),
                files={"files": (file_path.name, handle, "application/octet-stream")},
            )
            response.raise_for_status()
            payload = response.json()
    except DoclingServeError:
        raise
    except Exception as exc:
        raise DoclingServeError(str(exc)) from exc
    return parse_convert_payload(payload)


def parse_with_docling_serve(
    file_path: Path,
    page_ranges: list[tuple[int, int]] | None,
    *,
    root_section: str,
    cfg: ParserConfig,
) -> tuple[list[ParsedUnit], list[tuple]]:
    url = docling_serve_url()
    if not url:
        raise DoclingServeError("DELTARAG_DOCLING_SERVE_URL is not set.")
    ranges = page_ranges if page_ranges is not None else [None]
    units: list[ParsedUnit] = []
    headings: list[tuple] = []
    tables = cfg.docling_do_table_structure is not False
    with opened_pdf(file_path) as pdf:
        for page_range in ranges:
            fields = convert_form_fields(page_range=page_range, do_table_structure=tables)
            document = fetch_document(url, file_path, fields)
            page_units, page_headings = units_from_document(
                document,
                file_path,
                root_section=root_section,
                cfg=cfg,
                pdf=pdf,
                page_range=page_range,
            )
            units.extend(page_units)
            headings.extend(page_headings)
    from deltarag.parsers.docling_parser import stitch_cross_page_tables

    return stitch_cross_page_tables(units), headings
