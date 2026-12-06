"""Inline editor images backed by collection-owned CAS assets."""

from __future__ import annotations

import asyncio
import io
import re
from typing import TYPE_CHECKING

from PIL import Image, ImageOps, UnidentifiedImageError

from deltarag.models import CollectionInfo, ParsedUnit

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService
    from deltarag.parsers.base import ParseResult

EDITOR_IMAGE = "editor_image"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
_IMAGE = re.compile(r"^\s*!\[([^\]\n]*)\]\(/(blobs/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}\.png)\)\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")


def normalize_editor_image(raw: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > 16_000_000 or image.is_animated:
                raise ValueError("Use a still image with at most 16 megapixels.")
            output = io.BytesIO()
            ImageOps.exif_transpose(image).convert("RGBA").save(output, format="PNG")
            if output.tell() > MAX_IMAGE_BYTES:
                raise ValueError("The normalized image exceeds 10 MB.")
            return output.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Use a valid PNG, JPEG, or WebP image.") from exc


async def parse_inline_images(
    service: DeltaRAGService, collection: CollectionInfo, text: str,
    title: str, source_format: str, actor: str,
) -> ParseResult | None:
    units: list[ParsedUnit] = []
    lines: list[str] = []
    headings: list[tuple[int, str]] = []
    fence = ""
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token.startswith(fence) and line.strip() == token:
                fence = ""
            lines.append(line)
            continue
        match = _IMAGE.fullmatch(line) if not fence else None
        heading = _HEADING.match(line) if not fence else None
        if heading:
            level = len(heading[1])
            headings = [item for item in headings if item[0] < level]
            headings.append((level, heading[2]))
        if not match:
            lines.append(line)
            continue
        alt, uri = match.groups()
        acls = await service.storage.list_blob_acls(uri)
        if not any(
            acl["tenant_id"] == collection.tenant_id and (
                acl["resource_kind"] == "doc_chunk" and acl["resource_id"] == collection.collection_id
                or acl["resource_kind"] == EDITOR_IMAGE and acl["resource_id"] == f"{collection.collection_id}:{actor}"
                and acl["owner_user_id"] == actor
            )
            for acl in acls
        ):
            raise ValueError("An inline image is unavailable in this document's knowledge base.")
        image = await asyncio.to_thread(service.cas.read_bytes, uri)
        if image is None:
            raise ValueError("An inline image is missing. Upload it again.")
        units.append(ParsedUnit(
            modality="visual_region", image_bytes=image, text_content=alt,
            section_path=" > ".join(part for _, part in headings) or title, page_num=1,
        ))
        lines.append(alt)
    if not units:
        return None
    parsed = service.parser.parse_text("\n".join(lines), title=title, source_format=source_format)
    for unit in units:
        unit.reading_order = len(parsed.units)
        parsed.units.append(unit)
    return parsed
