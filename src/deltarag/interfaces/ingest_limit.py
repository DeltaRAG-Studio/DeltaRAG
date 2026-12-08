"""Bound JSON ingest before FastAPI collects the request body."""

from __future__ import annotations

from fastapi import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# An escaped non-BMP character can occupy 12 bytes in JSON.
MAX_DOCUMENT_TEXT_CHARS = 1024 * 1024
MAX_DOCUMENT_JSON_BYTES = 12 * MAX_DOCUMENT_TEXT_CHARS + 64 * 1024
_TOO_LARGE = "The document request is too large. Upload it as a file instead."


class IngestJsonLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or not scope["path"].startswith("/api/v1/collections/")
            or not scope["path"].endswith("/documents/upsert-text")
        ):
            await self.app(scope, receive, send)
            return
        size_header = dict(scope["headers"]).get(b"content-length", b"")
        if size_header.isdigit() and int(size_header) > MAX_DOCUMENT_JSON_BYTES:
            await JSONResponse({"detail": _TOO_LARGE}, status_code=413)(scope, receive, send)
            return
        size = 0

        async def bounded_receive() -> Message:
            nonlocal size
            message = await receive()
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > MAX_DOCUMENT_JSON_BYTES:
                    raise HTTPException(status_code=413, detail=_TOO_LARGE)
            return message

        await self.app(scope, bounded_receive, send)
