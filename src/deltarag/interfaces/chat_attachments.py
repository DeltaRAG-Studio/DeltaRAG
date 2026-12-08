"""Prepare upload attachments for a single chat turn."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from fastapi import HTTPException, UploadFile

from deltarag.engine.chat_engine import encode_image_data_uri
from deltarag.engine.query_media import (
    MAX_MEDIA_BYTES,
    MAX_QUERY_FILES,
    QueryMedia,
    combine_query_media,
    is_query_image,
    parse_query_file,
)
from deltarag.engine.service import DeltaRAGService


@dataclass
class ChatAttachments:
    metadata: list[dict[str, Any]]
    media: QueryMedia

    def image_uris(self) -> list[str]:
        return [encode_image_data_uri(image, "image/jpeg") for image in self.media.images]


async def prepare_chat_attachments(
    service: DeltaRAGService, files: list[UploadFile], *, conversation_id: str,
    tenant_id: str, user_id: str, collection_name: str, save_to_kb: bool,
) -> ChatAttachments:
    if len(files) > MAX_QUERY_FILES:
        raise HTTPException(status_code=413, detail="Attach at most four files per turn.")
    parsed = []
    remaining = MAX_MEDIA_BYTES
    for file in files:
        payload = await file.read(remaining + 1)
        remaining -= len(payload)
        if remaining < 0:
            raise HTTPException(status_code=413, detail="Chat attachments exceed 6 MiB in total.")
        name = Path((file.filename or "attachment.txt").replace("\\", "/")).name[:200]
        try:
            media = await parse_query_file(service.parser, name, payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail="The chat attachment could not be parsed.") from exc
        parsed.append((name, payload, media))

    metadata = []
    for name, payload, media in parsed:
        is_image = is_query_image(name)
        row = {
            "name": name,
            "size": len(payload),
            "kind": "image" if is_image else "document",
            "mime_type": "image/jpeg" if is_image else "application/octet-stream",
        }
        if is_image:
            uri, _, _ = await asyncio.to_thread(service.cas.put_bytes, media.images[0], ext=".jpg")
            await service.storage.add_blob_acl(
                blob_uri=uri, resource_kind="chat_attachment", resource_id=conversation_id,
                tenant_id=tenant_id, owner_user_id=user_id,
            )
            row["preview_uri"] = f"/{uri}"
        elif save_to_kb:
            with TemporaryDirectory(prefix="deltarag-chat-") as temp:
                path = Path(temp) / f"attachment{Path(name).suffix.lower()}"
                await asyncio.to_thread(path.write_bytes, payload)
                await service.upsert_file(
                    collection_name=collection_name, external_id=f"chat-uploads/{name}",
                    file_path=path, title=Path(name).stem,
                )
            row["indexed_to_kb"] = True
        metadata.append(row)
    return ChatAttachments(metadata, combine_query_media([item[2] for item in parsed]))
