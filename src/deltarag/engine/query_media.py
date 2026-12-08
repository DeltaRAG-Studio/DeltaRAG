"""Bounded attachment queries shared by Studio chat and MCP clients."""

from __future__ import annotations

import asyncio
import base64
import io
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from PIL import Image
from pydantic import BaseModel, Field

from deltarag.models import SearchHealth
from deltarag.parsers.base import BaseParser

MAX_MEDIA_BYTES = 6 * 1024 * 1024
MAX_QUERY_FILES = 4
_MAX_IMAGES = 3
_MAX_TEXT = 6000
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_DOC_EXTS = {".pdf", ".txt", ".md", ".markdown", ".docx", ".csv"}


class QueryAttachment(BaseModel):
    filename: str = Field(min_length=1, max_length=200, description="Filename including its extension.")
    data_base64: str = Field(min_length=4, max_length=MAX_MEDIA_BYTES * 4 // 3, description="Standard base64 file bytes.")


@dataclass(frozen=True)
class QueryMedia:
    text: str = ""
    images: tuple[bytes, ...] = ()

    def with_query(self, query: str) -> str:
        return "\n\n".join(part for part in (query.strip(), self.text) if part)


def is_query_image(filename: str) -> bool:
    return Path(filename).suffix.lower() in _IMAGE_EXTS


def _image(data: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP", "GIF", "BMP")) as image:
            if image.width * image.height > 20_000_000:
                raise ValueError("Query image exceeds 20 megapixels.")
            image.thumbnail((1536, 1536))
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="JPEG", quality=90)
            return buffer.getvalue()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Query image is unsupported or damaged.") from exc


def _docx_fallback(payload: bytes) -> QueryMedia:
    with ZipFile(io.BytesIO(payload)) as archive:
        try:
            xml = ElementTree.fromstring(archive.read("word/document.xml"))
        except (KeyError, ElementTree.ParseError) as exc:
            raise ValueError("The DOCX has no readable document body.") from exc
        text = "\n".join(value for value in xml.itertext() if value.strip())
        images = tuple(_image(archive.read(name)) for name in islice((
            name for name in archive.namelist() if name.startswith("word/media/") and is_query_image(name)
        ), _MAX_IMAGES))
        return QueryMedia(text[:_MAX_TEXT], images)


def _parse(parser: BaseParser, filename: str, payload: bytes) -> QueryMedia:
    suffix = Path(filename).suffix.lower()
    if suffix in _IMAGE_EXTS:
        return QueryMedia(images=(_image(payload),))
    if suffix not in _DOC_EXTS:
        raise ValueError("Unsupported query attachment. Use an image, PDF, DOCX, Markdown, CSV or text file.")
    if suffix in {".txt", ".md", ".markdown", ".csv"}:
        return QueryMedia(text=payload.decode("utf-8", errors="replace").strip()[:_MAX_TEXT])
    if suffix == ".pdf":
        import pymupdf

        try:
            with pymupdf.open(stream=payload, filetype="pdf") as pdf:
                if pdf.needs_pass or pdf.page_count > 24:
                    raise ValueError("Use an unlocked PDF with at most 24 pages as a query attachment.")
        except RuntimeError as exc:
            raise ValueError("Query PDF is damaged.") from exc
    if suffix == ".docx":
        try:
            with ZipFile(io.BytesIO(payload)) as archive:
                if sum(entry.file_size for entry in archive.infolist()) > 32 * 1024 * 1024:
                    raise ValueError("Expanded query DOCX exceeds 32 MiB.")
        except BadZipFile as exc:
            raise ValueError("Query DOCX is damaged.") from exc
    with TemporaryDirectory(prefix="deltarag-query-") as tmp:
        path = Path(tmp) / f"attachment{suffix}"
        path.write_bytes(payload)
        try:
            parsed = parser.parse_file(path, title=Path(filename).stem)
        except RuntimeError:
            if suffix == ".docx":
                return _docx_fallback(payload)
            raise
    texts = "\n".join(unit.text_content for unit in parsed.units if unit.text_content).strip()
    visuals = (unit.image_bytes for unit in parsed.units if unit.image_bytes)
    images = tuple(_image(data) for data in islice(visuals, _MAX_IMAGES))
    if not texts and not images:
        raise ValueError("No readable text or images were found in the attachment.")
    return QueryMedia(text=texts[:_MAX_TEXT], images=images)


async def parse_query_file(parser: BaseParser, filename: str, payload: bytes) -> QueryMedia:
    if not payload or len(payload) > MAX_MEDIA_BYTES:
        raise ValueError("Query attachments must contain at most 6 MiB each.")
    return await asyncio.to_thread(_parse, parser, filename, payload)


def combine_query_media(media: list[QueryMedia]) -> QueryMedia:
    texts = "\n\n".join(item.text for item in media if item.text)[:_MAX_TEXT]
    images = tuple(dict.fromkeys(image for item in media for image in item.images))[:_MAX_IMAGES]
    return QueryMedia(texts, images)


async def decode_query_media(parser: BaseParser, attachments: list[QueryAttachment] | None) -> QueryMedia:
    if not attachments:
        return QueryMedia()
    if len(attachments) > MAX_QUERY_FILES:
        raise ValueError("Use at most four query attachments.")
    remaining = MAX_MEDIA_BYTES
    media = []
    for file in attachments:
        try:
            data = base64.b64decode(file.data_base64, validate=True)
        except ValueError as exc:
            raise ValueError("Query attachment requires standard base64.") from exc
        remaining -= len(data)
        if remaining < 0:
            raise ValueError("Query attachments exceed 6 MiB in total.")
        media.append(await parse_query_file(parser, file.filename, data))
    return combine_query_media(media)


async def search_attachment_queries(
    service: Any, media: QueryMedia, *, query: str, health: SearchHealth, **options: Any,
):
    """Search each visual and combine ranked candidates without comparing score scales."""
    query = media.with_query(query)
    if not query and not media.images:
        raise ValueError("Provide a query or a readable attachment.")
    if len(media.images) <= 1:
        return await service.search_multi(
            query=query, image_bytes=media.images[0] if media.images else None, health=health, **options,
        )
    groups: list[SearchHealth] = []
    ranked: dict[str, tuple[float, tuple[str, Any]]] = {}
    elapsed = 0.0
    names: list[str] = []
    for image in media.images:
        group = SearchHealth()
        pairs, ms, names = await service.search_multi(query=query, image_bytes=image, health=group, **options)
        groups.append(group)
        elapsed += ms
        for rank, pair in enumerate(pairs, start=1):
            key = pair[1].chunk.chunk_id
            previous, _ = ranked.get(key, (0, pair))
            ranked[key] = (previous + 1 / (60 + rank), pair)
    merged = [pair for _, pair in sorted(ranked.values(), key=lambda entry: -entry[0])[:options["top_k"]]]
    service._merge_group_health(health, groups, len(merged))
    return merged, elapsed, names
