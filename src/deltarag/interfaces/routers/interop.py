"""Knowledge-base interoperability: OKF, NLWeb and OpenAI-shaped search."""

from __future__ import annotations

import io
import zipfile
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from deltarag.engine.interop import (
    export_okf_bundle,
    import_okf_bundle,
    interop_manifest,
    nlweb_answer,
    openai_vector_store_page,
)
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.retrieval_budget import MAX_SEARCH_JSON_BYTES, check_query


class OkfImport(BaseModel):
    files: dict[str, str] = Field(min_length=1, max_length=2000)


class NlwebQuery(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class NlwebPreferences(BaseModel):
    mode: str = "list"
    streaming: bool | None = None


class NlwebAsk(BaseModel):
    query: str | NlwebQuery
    collection: str = "default"
    site: str = ""
    mode: str = "list"
    prefer: NlwebPreferences | None = None
    top_k: int = Field(default=10, ge=1, le=50)


class VectorStoreSearch(BaseModel):
    query: str | list[str]
    max_num_results: int = Field(default=10, ge=1, le=50)
    filters: dict[str, Any] | None = None
    rewrite_query: bool = False
    ranking_options: dict[str, Any] | None = None


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/interop/manifest")
    async def manifest(request: Request) -> dict[str, Any]:
        return interop_manifest(base_url=str(request.base_url).rstrip("/"))

    @router.get("/api/v1/interop/okf/{collection}", response_model=None)
    async def okf_export(
        collection: str, request: Request, format: Literal["json", "zip"] = "json",
    ) -> dict[str, Any] | Response:
        await access.authorize_programmatic(request, scope="docs:read", collection=collection)
        bundle = await export_okf_bundle(svc, collection)
        if format == "json":
            return bundle
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for path, content in bundle["files"].items():
                archive.writestr(path, content)
        return Response(
            output.getvalue(), media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="knowledge-base.okf.zip"'},
        )

    @router.post("/api/v1/interop/okf/{collection}/import")
    async def okf_import(collection: str, body: OkfImport, request: Request) -> dict[str, Any]:
        ctx = await access.authorize_programmatic(
            request, scope="ingest:write", collection=collection, allow_new_collection=True
        )
        try:
            return await import_okf_bundle(
                svc, collection, body.files, tenant_id=ctx["tenant_id"],
                created_by=(ctx.get("user") or {}).get("user_id", ""),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def ask(request: Request, query: str, collection: str, site: str, mode: str, top_k: int):
        await access.authorize_programmatic(request, scope="search:read", collection=collection)
        check_query(query)
        if not query.strip():
            raise HTTPException(status_code=400, detail="query is required.")
        hits = []
        if mode == "list":
            response = await svc.search(collection_name=collection, query=query, top_k=top_k)
            hits = response.hits
        return nlweb_answer(
            collection=collection, query=query, hits=hits, site=site, mode=mode,
            base_url=str(request.base_url).rstrip("/"),
        )

    @router.post("/api/v1/interop/ask", max_body_size=MAX_SEARCH_JSON_BYTES)
    async def nlweb_ask(body: NlwebAsk, request: Request) -> dict[str, Any]:
        query = body.query if isinstance(body.query, str) else body.query.text
        mode = body.prefer.mode if body.prefer else body.mode
        return await ask(request, query, body.collection, body.site, mode, body.top_k)

    @router.get("/api/v1/interop/ask")
    async def nlweb_ask_get(
        request: Request,
        query: str = Query(..., min_length=1, max_length=8000),
        collection: str = "default",
        site: str = "",
        mode: str = "list",
        top_k: int = Query(default=10, ge=1, le=50),
    ) -> dict[str, Any]:
        return await ask(request, query, collection, site, mode, top_k)

    @router.post(
        "/api/v1/interop/openai/vector_stores/{collection}/search",
        max_body_size=MAX_SEARCH_JSON_BYTES,
    )
    async def openai_vector_store_search(
        collection: str, body: VectorStoreSearch, request: Request,
    ) -> dict[str, Any]:
        await access.authorize_programmatic(request, scope="search:read", collection=collection)
        queries = [body.query] if isinstance(body.query, str) else body.query
        if len(queries) != 1 or not queries[0].strip():
            raise HTTPException(status_code=400, detail="Provide a single non-empty query.")
        if body.rewrite_query or body.ranking_options:
            raise HTTPException(status_code=400, detail="Query rewriting and custom rankers are unsupported.")
        filters = body.filters or {}
        lineage_ids = filters.get("lineage_ids")
        if filters and (set(filters) != {"lineage_ids"} or not isinstance(lineage_ids, list)
                        or not lineage_ids or not all(isinstance(x, str) and x.strip() for x in lineage_ids)):
            raise HTTPException(status_code=400, detail="Only a non-empty lineage_ids filter is supported.")
        result = await svc.search(
            collection_name=collection, query=queries[0],
            top_k=body.max_num_results, lineage_ids=lineage_ids,
        )
        return openai_vector_store_page(
            collection=collection, query=queries[0], hits=result.hits,
            max_num_results=body.max_num_results,
        )

    return router
