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
from deltarag.storage.chat_previews import PreviewLimitExceeded

MAX_TENANT_PREVIEWS = 256


async def _collect_preview(service: DeltaRAGService, uri: str) -> None:
    async with service.storage.chat_previews.guard_collection(uri) as unreferenced:
        if unreferenced:
            await asyncio.to_thread(service.cas.delete_blob, uri)


async def delete_chat_with_previews(service: DeltaRAGService, conversation_id: str) -> bool:
    uris = await service.storage.chat_previews.delete_conversation(conversation_id)
    if uris is None:
        return False
    for uri in uris:
        await _collect_preview(service, uri)
    return True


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

    images = {
        service.cas.address(media.images[0], ".jpg")[0]: media.images[0]
        for name, _, media in parsed if is_query_image(name)
    }
    if sum(map(len, images.values())) > MAX_MEDIA_BYTES:
        raise HTTPException(status_code=413, detail="Chat previews exceed 6 MiB in total.")
    if images:
        attempted = []
        try:
            async with service.storage.chat_previews.reserve(
                conversation_id, tenant_id, user_id, set(images), MAX_TENANT_PREVIEWS,
            ):
                for uri, data in images.items():
                    attempted.append(uri)
                    write = asyncio.create_task(asyncio.to_thread(service.cas.put_bytes, data, ext=".jpg"))
                    try:
                        await asyncio.shield(write)
                    except asyncio.CancelledError:
                        # Finish the worker before rolling back and checking for orphaned bytes.
                        await write
                        raise
        except PreviewLimitExceeded as exc:
            raise HTTPException(status_code=413, detail="Workspace chat preview limit reached.") from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Conversation not found.") from exc
        except BaseException:
            for uri in attempted:
                await _collect_preview(service, uri)
            raise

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
            uri, _ = service.cas.address(media.images[0], ".jpg")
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
