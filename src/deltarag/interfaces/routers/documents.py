from __future__ import annotations

import asyncio
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.routing import APIRoute

from deltarag.connectors.importing.sources import attach_document_sources
from deltarag.directory_binding import CommitPendingError
from deltarag.engine.api_keys import document_delete_scope
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    UpsertTextRequest,
)
from deltarag.interfaces.routers import connector_imports
from deltarag.metadata_filter import KEEP_METADATA
from deltarag.models import (
    ConcurrencyConflictError,
    DeleteReceipt,
    DiffReceipt,
    DocLineage,
    IngestJobList,
    IngestJobRecord,
    PublicationStatus,
)

MAX_DOCUMENT_UPLOAD_BYTES = 100 * 1024 * 1024
DOCUMENT_MULTIPART_OVERHEAD_BYTES = 256 * 1024
MAX_CONCURRENT_DOCUMENT_UPLOADS = 4


async def check_document_upload(file: UploadFile) -> None:
    size = file.size
    if size is None:
        size = await asyncio.to_thread(file.file.seek, 0, 2)
        await file.seek(0)
    if size > MAX_DOCUMENT_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Document uploads are limited to 100 MiB.")


def _copy_upload(file: UploadFile, dest: Path) -> None:
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)


async def ingest_upload(
    svc: DeltaRAGService, name: str, file: UploadFile, external_id: str | None,
    title: str | None, valid_from: datetime | None, valid_to: datetime | None,
    async_embed: bool, publication_status: PublicationStatus | None = None,
) -> DiffReceipt:
    reject_in_demo_mode(svc, "Document ingestion")
    await check_document_upload(file)
    filename = file.filename or "upload.txt"
    suffix = Path(filename).suffix or ".txt"
    ext_id = external_id or filename
    with tempfile.TemporaryDirectory(prefix="deltarag_up_") as tmpdir:
        dest = Path(tmpdir) / f"doc{suffix}"
        await asyncio.to_thread(_copy_upload, file, dest)
        try:
            return await svc.upsert_file(
                collection_name=name,
                external_id=ext_id,
                file_path=dest,
                source_filename=filename,
                publication_status=publication_status,
                title=title or Path(filename).stem,
                valid_from=valid_from,
                valid_to=valid_to,
                async_embed=async_embed,
            )
        except ConcurrencyConflictError:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

def create_upload_router(
    authorize: Callable[[Request], Awaitable[None]], *, text_fields: int,
) -> APIRouter:
    class AuthorizedUploadRoute(APIRoute):
        def get_route_handler(self):
            handle = super().get_route_handler()

            async def upload(request: Request) -> Response:
                await authorize(request)
                async with _document_upload_slot():
                    return await handle(request)

            return upload

    return APIRouter(
        route_class=AuthorizedUploadRoute,
        max_body_size=MAX_DOCUMENT_UPLOAD_BYTES + DOCUMENT_MULTIPART_OVERHEAD_BYTES,
        form_limits={"max_files": 1, "max_fields": text_fields, "max_part_size": 16 * 1024},
    )


@asynccontextmanager
async def _document_upload_slot():
    loop = asyncio.get_running_loop()
    slots = getattr(loop, "_deltarag_document_upload_slots", None)
    if slots is None:
        slots = asyncio.Semaphore(MAX_CONCURRENT_DOCUMENT_UPLOADS)
        loop._deltarag_document_upload_slots = slots
    if slots.locked():
        raise HTTPException(
            status_code=429, detail="Document upload capacity is busy. Retry shortly.",
            headers={"Retry-After": "1"},
        )
    async with slots:
        yield


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    async def authorize_upload(request: Request) -> None:
        reject_in_demo_mode(svc, "Document ingestion")
        await access.assert_collection_access(
            request, request.path_params["name"], required_permission="docs:write"
        )

    uploads = create_upload_router(authorize_upload, text_fields=6)

    @router.get("/api/v1/collections/{name}/documents", response_model=list[DocLineage])
    async def list_documents(
        name: str, request: Request, include_deleted: bool = True
    ) -> list[DocLineage]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        documents = await svc.list_documents(name, include_deleted=include_deleted)
        return await attach_document_sources(svc.storage, documents)

    @router.get("/api/v1/collections/{name}/documents/{external_id:path}/content")
    async def document_content(
        name: str, external_id: str, request: Request
    ) -> dict[str, Any]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        try:
            content = await svc.document_editor_content(name, external_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if content["editable"]:
            try:
                await access.assert_collection_access(request, name, required_permission="docs:write")
            except HTTPException as exc:
                if exc.status_code != 403:
                    raise
                content.update(editable=False, reason="Write permission is required to edit this document.")
        return content

    @router.post("/api/v1/collections/{name}/documents/upsert-text", response_model=DiffReceipt)
    async def upsert_text(name: str, req: UpsertTextRequest, request: Request) -> DiffReceipt:
        reject_in_demo_mode(svc, "Document ingestion")
        await access.assert_collection_access(request, name, required_permission="docs:write")
        _, _, _, user = await access.resolve_tenant_context(request)
        if "metadata" in req.model_fields_set and req.metadata is None:
            raise HTTPException(
                status_code=400,
                detail="Send metadata as an object, omit it to keep the previous version, or send {} to clear it.",
            )
        try:
            return await svc.upsert_text(
                collection_name=name,
                external_id=req.external_id,
                text_content=req.content,
                editor_actor=(user or {}).get("user_id", ""),
                title=req.title,
                source_format=req.source_format,
                publication_status=req.publication_status,
                valid_from=req.valid_from,
                valid_to=req.valid_to,
                async_embed=req.async_embed,
                metadata=req.metadata if "metadata" in req.model_fields_set else KEEP_METADATA,
            )
        except CommitPendingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @uploads.post(
        "/api/v1/collections/{name}/documents/upsert-file", response_model=DiffReceipt | IngestJobRecord,
        responses={202: {"model": IngestJobRecord}},
    )
    async def upsert_file(
        name: str,
        request: Request,
        response: Response,
        file: UploadFile = File(...),
        external_id: str | None = Form(default=None),
        title: str | None = Form(default=None),
        valid_from: str | None = Form(default=None),
        valid_to: str | None = Form(default=None),
        publication_status: PublicationStatus | None = Form(default=None),
        async_embed: bool = Form(default=False),
    ) -> DiffReceipt | IngestJobRecord:
        try:
            parsed_vf = datetime.fromisoformat(valid_from) if valid_from else None
            parsed_vt = datetime.fromisoformat(valid_to) if valid_to else None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Use ISO-8601 validity timestamps.") from exc
        if svc.cfg.lab.async_ingest_pipeline:
            await check_document_upload(file)
            job = await queue_upload(
                name, request, file, external_id, title, parsed_vf, parsed_vt, async_embed, publication_status,
            )
            response.status_code = 202
            return job
        return await ingest_upload(
            svc, name, file, external_id, title, parsed_vf, parsed_vt, async_embed, publication_status,
        )

    @uploads.post(
        "/api/v1/collections/{name}/documents/upsert-file-async",
        status_code=202, response_model=IngestJobRecord,
    )
    async def upsert_file_async(
        name: str,
        request: Request,
        file: UploadFile = File(...),
        external_id: str | None = Form(default=None),
        title: str | None = Form(default=None),
        valid_from: datetime | None = Form(default=None),
        valid_to: datetime | None = Form(default=None),
        publication_status: PublicationStatus | None = Form(default=None),
        async_embed: bool = Form(default=True),
    ) -> IngestJobRecord:
        await check_document_upload(file)
        return await queue_upload(
            name, request, file, external_id, title, valid_from, valid_to, async_embed, publication_status,
        )

    async def queue_upload(
        name: str, request: Request, file: UploadFile, external_id: str | None,
        title: str | None, valid_from: datetime | None, valid_to: datetime | None, async_embed: bool,
        publication_status: PublicationStatus | None,
    ) -> IngestJobRecord:
        _, _, _, user = await access.resolve_tenant_context(request)
        filename = file.filename or "upload.txt"
        try:
            return await svc.enqueue_file_ingest(
                collection_name=name, external_id=external_id or filename, upload=file.file,
                publication_status=publication_status,
                source_filename=filename, title=title, valid_from=valid_from, valid_to=valid_to,
                async_embed=async_embed, initiator_user_id=(user or {}).get("user_id", ""),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/v1/collections/{name}/ingest-jobs", response_model=IngestJobList)
    async def list_ingest_jobs(
        name: str, request: Request, limit: int = Query(default=50, ge=1, le=200),
    ) -> IngestJobList:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        try:
            return IngestJobList(
                jobs=await svc.list_ingest_jobs(name, limit),
                metrics=await svc.ingest_job_metrics(name),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/v1/collections/{name}/ingest-jobs/{job_id}", response_model=IngestJobRecord)
    async def get_ingest_job(name: str, job_id: str, request: Request) -> IngestJobRecord:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.get_ingest_job(name, job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete(
        "/api/v1/collections/{name}/documents/{external_id:path}", response_model=DeleteReceipt
    )
    async def delete_document(
        name: str,
        external_id: str,
        request: Request,
        hard_delete: bool = Query(default=False),
    ) -> DeleteReceipt:
        reject_in_demo_mode(svc, "Document deletion")
        scope = document_delete_scope(hard_delete=hard_delete)
        # A collection write grant permits archiving, not workspace-level purge.
        await access.assert_collection_access(request, name, required_permission=access.SCOPE_PERMISSIONS[scope])
        try:
            return await svc.delete_document(
                collection_name=name,
                external_id=external_id,
                hard_delete=hard_delete,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    router.include_router(connector_imports.create_router(svc, access))
    router.include_router(uploads)
    return router
