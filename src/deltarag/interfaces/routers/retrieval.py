from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from deltarag.engine.demo_mode import enforce_demo_rate_limit
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    RoutedSearchRequest,
    SearchRequest,
)
from deltarag.models import (
    FusionMode,
    RoutedSearchResponse,
    SearchLatencyMode,
    SearchResponse,
    SearchTemporalMode,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/collections/{name}/retrieve", response_model=RoutedSearchResponse)
    async def retrieve(
        name: str, body: RoutedSearchRequest, request: Request,
    ) -> RoutedSearchResponse:
        enforce_demo_rate_limit(svc, request, bucket="search")
        await access.assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.routed_search(collection_name=name, request=body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/v1/collections/{name}/search", response_model=SearchResponse)
    async def search_json(name: str, req: SearchRequest, request: Request) -> SearchResponse:
        enforce_demo_rate_limit(svc, request, bucket="search")
        await access.assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.search(
                collection_name=name,
                query=req.query,
                temporal_mode=req.temporal_mode,
                latency_mode=req.latency_mode,
                fusion_mode=req.fusion_mode,
                tree_boost_enabled=req.tree_boost_enabled,
                historical_tree_boost=(
                    req.historical_tree_boost if "historical_tree_boost" in req.model_fields_set else None
                ),
                at_time=req.at_time,
                at_tx_time=req.at_tx_time,
                top_k=req.top_k,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/v1/collections/{name}/search-multimodal", response_model=SearchResponse)
    async def search_multimodal(
        name: str,
        request: Request,
        query: str = Form(default=""),
        temporal_mode: SearchTemporalMode = Form(default="latest"),
        latency_mode: SearchLatencyMode = Form(default="accurate"),
        fusion_mode: FusionMode | None = Form(default=None),
        tree_boost_enabled: bool = Form(default=True),
        historical_tree_boost: bool | None = Form(default=None),
        at_time: str | None = Form(default=None),
        at_tx_time: str | None = Form(default=None),
        top_k: int = Form(default=5),
        image: UploadFile | None = File(default=None),
    ) -> SearchResponse:
        enforce_demo_rate_limit(svc, request, bucket="search")
        await access.assert_collection_access(request, name, required_permission="docs:read")
        img_bytes: bytes | None = None
        if image is not None:
            if svc.cfg.demo.enabled:
                max_bytes = svc.cfg.demo.max_upload_bytes
                raw = await image.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Demo query image must be under {max_bytes // (1024 * 1024)} MB.",
                    )
                img_bytes = raw
            else:
                img_bytes = await image.read()
        parsed_time = datetime.fromisoformat(at_time) if at_time else None
        parsed_tx = datetime.fromisoformat(at_tx_time) if at_tx_time else None
        try:
            return await svc.search(
                collection_name=name,
                query=query,
                image_bytes=img_bytes,
                temporal_mode=temporal_mode,
                latency_mode=latency_mode,
                fusion_mode=fusion_mode or svc.cfg.engine.default_fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                historical_tree_boost=historical_tree_boost,
                at_time=parsed_time,
                at_tx_time=parsed_tx,
                top_k=top_k,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
