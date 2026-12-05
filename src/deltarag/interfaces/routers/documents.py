from __future__ import annotations

import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    UpsertTextRequest,
)
from deltarag.models import (
    DeleteReceipt,
    DiffReceipt,
    DocLineage,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/collections/{name}/documents", response_model=list[DocLineage])
    async def list_documents(
        name: str, request: Request, include_deleted: bool = True
    ) -> list[DocLineage]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        return await svc.list_documents(name, include_deleted=include_deleted)

    @router.post("/api/v1/collections/{name}/documents/upsert-text", response_model=DiffReceipt)
    async def upsert_text(name: str, req: UpsertTextRequest, request: Request) -> DiffReceipt:
        await access.assert_collection_access(request, name, required_permission="docs:write")
        try:
            return await svc.upsert_text(
                collection_name=name,
                external_id=req.external_id,
                text_content=req.content,
                title=req.title,
                source_format=req.source_format,
                valid_from=req.valid_from,
                valid_to=req.valid_to,
                async_embed=req.async_embed,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/collections/{name}/documents/upsert-file", response_model=DiffReceipt)
    async def upsert_file(
        name: str,
        request: Request,
        file: UploadFile = File(...),
        external_id: str | None = Form(default=None),
        title: str | None = Form(default=None),
        valid_from: str | None = Form(default=None),
        valid_to: str | None = Form(default=None),
        async_embed: bool = Form(default=False),
    ) -> DiffReceipt:
        await access.assert_collection_access(request, name, required_permission="docs:write")
        filename = file.filename or "upload.txt"
        suffix = Path(filename).suffix or ".txt"
        ext_id = external_id or filename
        parsed_vf = datetime.fromisoformat(valid_from) if valid_from else None
        parsed_vt = datetime.fromisoformat(valid_to) if valid_to else None
        with tempfile.TemporaryDirectory(prefix="deltarag_up_") as tmpdir:
            dest = Path(tmpdir) / f"doc{suffix}"
            with dest.open("wb") as out:
                shutil.copyfileobj(file.file, out)
            try:
                return await svc.upsert_file(
                    collection_name=name,
                    external_id=ext_id,
                    file_path=dest,
                    title=title or Path(filename).stem,
                    valid_from=parsed_vf,
                    valid_to=parsed_vt,
                    async_embed=async_embed,
                )
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete(
        "/api/v1/collections/{name}/documents/{external_id:path}", response_model=DeleteReceipt
    )
    async def delete_document(
        name: str,
        external_id: str,
        request: Request,
        hard_delete: bool = Query(default=False),
    ) -> DeleteReceipt:
        await access.assert_collection_access(request, name, required_permission="docs:write")
        try:
            return await svc.delete_document(
                collection_name=name,
                external_id=external_id,
                hard_delete=hard_delete,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
