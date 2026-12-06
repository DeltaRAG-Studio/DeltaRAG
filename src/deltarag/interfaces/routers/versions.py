from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.models import (
    ChunkRecord,
    DocVersion,
    VersionCompareResult,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/collections/{name}/lineages/{lineage_id}/versions", response_model=list[DocVersion]
    )
    async def list_versions(name: str, lineage_id: str, request: Request) -> list[DocVersion]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.list_versions(lineage_id, collection_name=name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get(
        "/api/v1/collections/{name}/lineages/{lineage_id}/diff", response_model=VersionCompareResult
    )
    async def compare_versions(
        name: str,
        lineage_id: str,
        request: Request,
        from_v: int | None = Query(default=None),
        to_v: int | None = Query(default=None),
    ) -> VersionCompareResult:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.compare_versions(
                collection_name=name,
                lineage_id=lineage_id,
                version_a=from_v,
                version_b=to_v,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/v1/collections/{name}/lineages/{lineage_id}/tree")
    async def browse_tree(
        name: str,
        lineage_id: str,
        request: Request,
        version: int | None = Query(default=None),
        section_path: str = Query(default=""),
        at_time: datetime | None = Query(default=None),
        at_tx_time: datetime | None = Query(default=None),
    ) -> dict[str, Any]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.browse_doc_tree(
                collection_name=name,
                lineage_id=lineage_id,
                version=version,
                section_path=section_path,
                at_time=at_time,
                at_tx_time=at_tx_time,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/v1/collections/{name}/anchors/{anchor_id}", response_model=list[ChunkRecord])
    async def anchor_chain(name: str, anchor_id: str, request: Request) -> list[ChunkRecord]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        return await svc.get_anchor_chain(name, anchor_id)

    return router
