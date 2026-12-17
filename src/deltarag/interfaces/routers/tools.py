"""HTTP equivalents of the built-in MCP tools, callable with a workspace API key.

Every endpoint here mirrors a tool the chat agent already has, so the same retrieval,
outline and time-travel behaviour is available to external platforms without an MCP
client. Authorization is either a scoped API key or a signed-in workspace member.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from deltarag.auth import has_permission
from deltarag.engine.api_keys import document_delete_scope, looks_like_api_key
from deltarag.engine.demo_mode import enforce_demo_rate_limit, reject_in_demo_mode
from deltarag.engine.resource_scopes import tool_scope_denied
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.web_fetch import execute_web_fetch
from deltarag.interfaces.catalog_listing import (
    MAX_LISTING_LIMIT,
    list_collection_files,
    list_workspace_collections,
)
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import RoutedSearchRequest, UpsertTextRequest
from deltarag.interfaces.routers.benchmark import BenchmarkRequest, start_benchmark
from deltarag.interfaces.routers.documents import create_upload_router, ingest_upload
from deltarag.interfaces.routers.tool_search import (
    MAX_TOOL_SEARCH_JSON_BYTES,
    ToolSearch,
    ToolTimeTravel,
    run_tool_search,
)
from deltarag.models import ConcurrencyConflictError, PublicationStatus, RoutedSearchResponse
from deltarag.retrieval_budget import MAX_SEARCH_JSON_BYTES

TOOL_CATALOG: list[dict[str, str]] = [
    {
        "name": "list_collections",
        "method": "GET",
        "path": "/api/v1/tools/collections",
        "scope": "docs:read",
        "description": "List the knowledge bases this credential may read in its workspace, with counters.",
    },
    {
        "name": "list_files",
        "method": "GET",
        "path": "/api/v1/tools/files",
        "scope": "docs:read",
        "description": "List one knowledge base's documents newest-first, paged by limit and offset.",
    },
    {
        "name": "search",
        "method": "POST",
        "path": "/api/v1/tools/search",
        "scope": "search:read",
        "description": "Hybrid retrieval over one or more knowledge bases, with explicit degradation reporting.",
    },
    {
        "name": "routed_search",
        "method": "POST",
        "path": "/api/v1/tools/routed-search",
        "scope": "search:read",
        "description": "Route a query to hybrid search, outline drilldown, or both.",
    },
    {
        "name": "time_travel",
        "method": "POST",
        "path": "/api/v1/tools/time-travel",
        "scope": "time_travel:read",
        "description": "Bi-temporal retrieval: what the knowledge base said at a past business time.",
    },
    {
        "name": "documents",
        "method": "GET",
        "path": "/api/v1/tools/documents",
        "scope": "docs:read",
        "description": "List document lineages with version, format and chunk counts.",
    },
    {
        "name": "tree",
        "method": "GET",
        "path": "/api/v1/tools/tree",
        "scope": "tree:read",
        "description": "Browse a document outline, optionally at a historical snapshot.",
    },
    {
        "name": "ingest_text",
        "method": "POST",
        "path": "/api/v1/tools/ingest-text",
        "scope": "ingest:write",
        "description": "Commit a new revision from Markdown or plain text.",
    },
    {"name": "ingest_file", "method": "POST", "path": "/api/v1/tools/ingest-file",
     "scope": "ingest:write", "description": "Commit a new revision from a multipart file upload."},
    {"name": "compare_versions", "method": "GET", "path": "/api/v1/tools/compare-versions",
     "scope": "docs:read", "description": "Compare two versions of a document."},
    {"name": "archive_document", "method": "DELETE", "path": "/api/v1/tools/documents",
     "scope": "docs:delete", "description": "Archive a document and retain version history."},
    {"name": "purge_document", "method": "DELETE", "path": "/api/v1/tools/documents?hard_delete=true",
     "scope": "docs:purge", "description": "Permanently purge a document and its history."},
    {"name": "web_fetch", "method": "POST", "path": "/api/v1/tools/web-fetch",
     "scope": "web:fetch", "description": "Fetch a public URL using the configured web fetch provider."},
    {
        "name": "benchmark",
        "method": "POST",
        "path": "/api/v1/tools/benchmark",
        "scope": "benchmark:run",
        "description": "Start a retrieval benchmark run on a built-in dataset.",
    },
]

class ToolRoutedSearch(RoutedSearchRequest):
    collection: str = Field(min_length=1)


class ToolIngestText(UpsertTextRequest):
    collection: str = Field(min_length=1)
    source_digest: str = ""
    expect_version: int | None = None


class FetchRequest(BaseModel):
    url: str = Field(min_length=1, max_length=4096)


class ToolCollectionBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    async def authorize_upload(request: Request) -> None:
        reject_in_demo_mode(svc, "Document ingestion")
        token = access.extract_session_token(request)
        # Collection write grants can be more specific than the session's workspace role.
        # Check the selected collection again after the size-bounded parser returns it.
        scope = "ingest:write" if token and looks_like_api_key(token) else None
        ctx = await access.authorize_programmatic(request, scope=scope)
        if not scope and await tool_scope_denied(svc, ctx["tenant_id"], "ingest:write"):
            raise HTTPException(status_code=403, detail="This tool is disabled by workspace policy.")

    uploads = create_upload_router(authorize_upload, text_fields=7)

    @router.get("/api/v1/tools")
    async def tool_catalog(request: Request) -> dict[str, Any]:
        ctx = await access.authorize_programmatic(request, scope=None)
        catalog = []
        for tool in TOOL_CATALOG:
            if ctx.get("api_key_id"):
                allowed = svc.api_key_can({"scopes": ctx["scopes"]}, tool["scope"])
            else:
                user = ctx.get("user") or {}
                allowed = bool(user) and has_permission(
                    user.get("effective_role") or user.get("role"),
                    access.SCOPE_PERMISSIONS[tool["scope"]],
                )
            allowed = allowed and not await tool_scope_denied(svc, ctx["tenant_id"], tool["scope"])
            if svc.cfg.demo.enabled and tool["scope"] == "web:fetch":
                allowed = False
            catalog.append({**tool, "allowed": allowed})
        return {"tools": catalog, "actor": ctx.get("actor", "")}

    @router.post("/api/v1/tools/search", max_body_size=MAX_TOOL_SEARCH_JSON_BYTES)
    async def tool_search(body: ToolSearch, request: Request) -> dict[str, Any]:
        return await run_tool_search(svc, access, request, body, scope="search:read")

    @router.post(
        "/api/v1/tools/routed-search", response_model=RoutedSearchResponse,
        max_body_size=MAX_SEARCH_JSON_BYTES,
    )
    async def tool_routed_search(body: ToolRoutedSearch, request: Request) -> RoutedSearchResponse:
        enforce_demo_rate_limit(svc, request, bucket="search")
        await access.authorize_programmatic(request, scope="search:read", collection=body.collection)
        try:
            return await svc.routed_search(collection_name=body.collection, request=body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/v1/tools/time-travel", max_body_size=MAX_TOOL_SEARCH_JSON_BYTES)
    async def tool_time_travel(body: ToolTimeTravel, request: Request) -> dict[str, Any]:
        result = await run_tool_search(svc, access, request, body, scope="time_travel:read")
        return {
            **result, "at_time": body.at_time.isoformat(),
            "as_known_at": body.at_tx_time.isoformat() if body.at_tx_time else None,
        }

    @router.post("/api/v1/tools/collections")
    async def create_tool_collection(body: ToolCollectionBody, request: Request) -> dict[str, Any]:
        ctx = await access.authorize_programmatic(request, scope="ingest:write")
        owner = await access.lookup_collection_owner(body.name)
        if owner is not None:
            raise HTTPException(status_code=409, detail=f"Knowledge base {body.name} already exists.")
        actor = ctx.get("key_actor") or ctx.get("user") or {}
        created = await svc.ensure_collection(
            body.name,
            description=body.description,
            tenant_id=ctx["tenant_id"],
            created_by=str(actor.get("user_id") or ""),
        )
        await svc.rbac.assign_collection(created.name, ctx["tenant_id"])
        return {
            "name": created.name,
            "description": created.description,
            "document_count": created.document_count,
        }

    @router.patch("/api/v1/tools/collections")
    async def update_tool_collection(body: ToolCollectionBody, request: Request) -> dict[str, Any]:
        ctx = await access.authorize_programmatic(
            request, scope="ingest:write", collection=body.name,
        )
        updated = await svc.update_collection(body.name, description=body.description)
        if updated.tenant_id != ctx["tenant_id"]:
            raise HTTPException(status_code=403, detail="The API key belongs to a different workspace.")
        return {
            "name": updated.name,
            "description": updated.description,
            "document_count": updated.document_count,
        }

    @router.delete("/api/v1/tools/collections")
    async def delete_tool_collection(request: Request, name: str = Query(...)) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="ingest:write", collection=name)
        if name == "default":
            raise HTTPException(status_code=400, detail="Cannot delete the default collection.")
        await svc.delete_collection(name)
        return {"deleted": name}

    @router.get("/api/v1/tools/collections")
    async def tool_collections(request: Request) -> dict[str, Any]:
        ctx = await access.authorize_programmatic(request, scope="docs:read")
        return await list_workspace_collections(
            svc, ctx["tenant_id"], ctx.get("key_actor") or ctx.get("user"),
        )

    @router.get("/api/v1/tools/files")
    async def tool_files(
        request: Request,
        collection: str = Query(...),
        include_deleted: bool = Query(default=False),
        limit: int = Query(default=100, ge=1, le=MAX_LISTING_LIMIT),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="docs:read", collection=collection)
        try:
            return await list_collection_files(
                svc, collection, include_deleted=include_deleted, limit=limit, offset=offset,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/v1/tools/document")
    async def tool_document(
        request: Request,
        collection: str = Query(...),
        external_id: str = Query(...),
        version: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="docs:read", collection=collection)
        try:
            content = await svc.document_editor_content(collection, external_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if version and version != content["version"]:
            lineage = await svc.get_document_by_external_id(collection, external_id)
            if lineage is None:
                raise HTTPException(status_code=404, detail="Document not found.")
            markdown = await svc.storage.get_version_markdown(lineage.lineage_id, version)
            content = {**content, "version": version, "content": markdown or ""}
        return content

    @router.get("/api/v1/tools/history")
    async def tool_history(
        request: Request,
        collection: str = Query(...),
        external_id: str = Query(...),
    ) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="docs:read", collection=collection)
        lineage = await svc.get_document_by_external_id(collection, external_id)
        if lineage is None:
            raise HTTPException(status_code=404, detail=f"Document {external_id} does not exist.")
        versions = await svc.list_versions(lineage.lineage_id, collection_name=collection)
        return {
            "external_id": lineage.external_id,
            "lineage_id": lineage.lineage_id,
            "versions": [
                {
                    "version": item.version,
                    "committed_at": item.committed_at.isoformat(),
                    "valid_from": item.valid_from.isoformat() if item.valid_from else "",
                    "valid_to": item.valid_to.isoformat() if item.valid_to else "",
                }
                for item in versions
            ],
        }

    @router.get("/api/v1/tools/source")
    async def tool_source(
        request: Request,
        collection: str = Query(...),
        external_id: str = Query(...),
    ) -> Response:
        await access.authorize_programmatic(request, scope="docs:read", collection=collection)
        lineage = await svc.get_document_by_external_id(collection, external_id)
        if lineage is None or not lineage.source_blob_uri:
            raise HTTPException(status_code=404, detail="This document has no stored original file.")
        data = await asyncio.to_thread(svc.cas.read_bytes, lineage.source_blob_uri)
        if data is None:
            raise HTTPException(status_code=404, detail="This document has no stored original file.")
        return Response(content=data, media_type="application/octet-stream")

    @router.get("/api/v1/tools/documents")
    async def tool_documents(
        request: Request,
        collection: str = Query(...),
        include_deleted: bool = Query(default=False),
    ) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="docs:read", collection=collection)
        docs = await svc.list_documents(collection, include_deleted=include_deleted)
        return {
            "collection": collection,
            "documents": [
                {
                    "lineage_id": doc.lineage_id,
                    "external_id": doc.external_id,
                    "title": doc.title,
                    "version": doc.current_version,
                    "format": doc.source_format,
                    "source_digest": doc.source_digest,
                    "has_source_blob": bool(doc.source_blob_uri),
                    "deleted": doc.is_deleted,
                    "updated_at": doc.updated_at.isoformat()
                    if getattr(doc, "updated_at", None)
                    else None,
                }
                for doc in docs
            ],
        }

    @router.get("/api/v1/tools/tree")
    async def tool_tree(
        request: Request,
        collection: str = Query(...),
        external_id: str | None = Query(default=None),
        version: int | None = Query(default=None),
        section_path: str = Query(default=""),
        at_time: str | None = Query(default=None),
        as_known_at: str | None = Query(default=None),
    ) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="tree:read", collection=collection)
        try:
            parsed_at = datetime.fromisoformat(at_time) if at_time else None
            parsed_tx = datetime.fromisoformat(as_known_at) if as_known_at else None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid ISO-8601 timestamp.") from exc
        try:
            return await svc.browse_doc_tree(
                collection_name=collection,
                external_id=external_id,
                version=version,
                section_path=section_path,
                at_time=parsed_at,
                at_tx_time=parsed_tx,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/tools/ingest-text")
    async def tool_ingest_text(body: ToolIngestText, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Document ingestion")
        await access.authorize_programmatic(request, scope="ingest:write", collection=body.collection)
        try:
            receipt = await svc.upsert_text(
                collection_name=body.collection, external_id=body.external_id,
                title=body.title, text_content=body.content, source_format=body.source_format,
                publication_status=body.publication_status,
                valid_from=body.valid_from, valid_to=body.valid_to, async_embed=body.async_embed,
                source_digest=body.source_digest,
                expect_version=body.expect_version,
            )
        except ConcurrencyConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return receipt.model_dump(mode="json")

    @uploads.post("/api/v1/tools/ingest-file")
    async def tool_ingest_file(
        request: Request, collection: str = Form(...), file: UploadFile = File(...),
        external_id: str | None = Form(default=None), title: str | None = Form(default=None),
        valid_from: datetime | None = Form(default=None), valid_to: datetime | None = Form(default=None),
        async_embed: bool = Form(default=False),
        publication_status: PublicationStatus | None = Form(default=None),
    ) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="ingest:write", collection=collection)
        receipt = await ingest_upload(
            svc, collection, file, external_id, title, valid_from, valid_to, async_embed, publication_status,
        )
        return receipt.model_dump(mode="json")

    @router.get("/api/v1/tools/compare-versions")
    async def compare_versions(
        request: Request, collection: str, external_id: str,
        version_a: int | None = Query(default=None, ge=1),
        version_b: int | None = Query(default=None, ge=1),
    ) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="docs:read", collection=collection)
        try:
            result = await svc.compare_versions(
                collection_name=collection, external_id=external_id,
                version_a=version_a, version_b=version_b,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return result.model_dump(mode="json")

    @router.delete("/api/v1/tools/documents")
    async def archive_document(
        request: Request, collection: str, external_id: str,
        hard_delete: bool = False,
    ) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Document deletion")
        scope = document_delete_scope(hard_delete=hard_delete)
        await access.authorize_programmatic(request, scope=scope, collection=collection)
        try:
            result = await svc.delete_document(
                collection_name=collection, external_id=external_id, hard_delete=hard_delete,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return result.model_dump(mode="json")

    @router.post("/api/v1/tools/web-fetch")
    async def web_fetch(body: FetchRequest, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Web fetch")
        await access.authorize_programmatic(request, scope="web:fetch")
        return await execute_web_fetch(svc.cfg.models.web_fetch, body.url)

    @router.post("/api/v1/tools/benchmark")
    async def tool_benchmark(body: BenchmarkRequest, request: Request) -> dict[str, Any]:
        run = await start_benchmark(svc, access, request, body)
        return {
            "run": run,
            "poll": f"/api/v1/benchmark/runs/{run['run_id']}",
            "hint": "Poll the run endpoint until status is completed, then read result.metrics.",
        }

    router.include_router(uploads)
    return router
