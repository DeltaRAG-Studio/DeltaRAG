"""Bound JSON ingest before FastAPI collects the request body."""

from __future__ import annotations

from fastapi import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from deltarag.engine.query_media import MAX_MEDIA_BYTES

# An escaped non-BMP character can occupy 12 bytes in JSON.
MAX_DOCUMENT_TEXT_CHARS = 1024 * 1024
MAX_DOCUMENT_JSON_BYTES = 12 * MAX_DOCUMENT_TEXT_CHARS + 64 * 1024
_TOO_LARGE = "The document request is too large. Upload it as a file instead."


class IngestJsonLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        path = scope["path"].rstrip("/")
        if path.startswith("/api/v1/collections/") and path.endswith("/documents/upsert-text"):
            limit, detail = MAX_DOCUMENT_JSON_BYTES, _TOO_LARGE
        elif path.startswith("/api/v1/chat/conversations/") and path.endswith("/stream"):
            limit = MAX_MEDIA_BYTES + 256 * 1024
            detail = "Chat request exceeded the attachment size limit."
        else:
            await self.app(scope, receive, send)
            return
        size_header = dict(scope["headers"]).get(b"content-length", b"")
        if size_header.isdigit() and int(size_header) > limit:
            await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
            return
        size = 0

        async def bounded_receive() -> Message:
            nonlocal size
            message = await receive()
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > limit:
                    raise HTTPException(status_code=413, detail=detail)
            return message

        await self.app(scope, bounded_receive, send)
