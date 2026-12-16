"""Typed search requests shared by the HTTP tool endpoints."""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.models import FusionMode, SearchHealth, SearchLatencyMode, SearchTemporalMode
from deltarag.retrieval_budget import MAX_SEARCH_JSON_BYTES, check_query

_MAX_TOOL_IMAGE_BASE64_CHARS = 14_000_000
MAX_TOOL_SEARCH_JSON_BYTES = _MAX_TOOL_IMAGE_BASE64_CHARS + MAX_SEARCH_JSON_BYTES


class ToolSearch(BaseModel):
    collection: str = ""
    collections: list[str] = Field(default_factory=list, max_length=32)
    query: str = Field(default="", max_length=8000)
    top_k: int = Field(default=5, ge=1, le=50)
    temporal_mode: SearchTemporalMode = "latest"
    latency_mode: SearchLatencyMode = "accurate"
    fusion_mode: FusionMode | None = None
    tree_boost: bool = True
    historical_tree_boost: bool | None = None
    at_time: datetime | None = None
    at_tx_time: datetime | None = None
    lineage_ids: list[str] | None = Field(default=None, max_length=200)
    image_base64: str = Field(default="", max_length=_MAX_TOOL_IMAGE_BASE64_CHARS)

    @model_validator(mode="after")
    def validate_query(self) -> ToolSearch:
        if not any(name.strip() for name in [self.collection, *self.collections]):
            raise ValueError("Provide a knowledge base name.")
        if "*" in {name.strip() for name in [self.collection, *self.collections]}:
            raise ValueError("Provide explicit knowledge base names.")
        if not self.query.strip() and not self.image_base64:
            raise ValueError("Provide query text or an image.")
        if self.temporal_mode == "point_in_time" and self.at_time is None:
            raise ValueError("Point-in-time search requires at_time.")
        return self


class ToolTimeTravel(ToolSearch):
    at_time: datetime
    as_known_at: datetime | None = None
    temporal_mode: SearchTemporalMode = "point_in_time"

    @model_validator(mode="after")
    def set_temporal_mode(self) -> ToolTimeTravel:
        self.temporal_mode = "point_in_time"
        self.at_tx_time = self.as_known_at or self.at_tx_time
        return self


def _hits_payload(pairs: list[tuple[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "collection": collection,
            "lineage_id": hit.chunk.lineage_id,
            "external_id": hit.chunk.external_id,
            "document": hit.chunk.doc_title or hit.chunk.external_id,
            "version": hit.chunk.version,
            "section": hit.chunk.section_path,
            "page": hit.chunk.page_num,
            "modality": hit.chunk.modality,
            "score": hit.final_score,
            "text": hit.chunk.text_content[:1200],
            **({"definitions": [item.model_dump() for item in hit.definitions]} if hit.definitions else {}),
            "blob_uri": hit.chunk.blob_uri,
            "cross_refs": [ref.model_dump() for ref in hit.cross_refs],
        }
        for collection, hit in pairs
    ]


async def run_tool_search(
    service: DeltaRAGService, access: RequestAccess, request: Request,
    body: ToolSearch, *, scope: str,
) -> dict[str, Any]:
    collections = list(dict.fromkeys(
        name.strip() for name in [body.collection, *body.collections] if name.strip()
    ))
    for name in collections:
        await access.authorize_programmatic(request, scope=scope, collection=name)

    check_query(body.query)
    try:
        image = base64.b64decode(body.image_base64, validate=True) if body.image_base64 else None
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(status_code=400, detail="image_base64 is not valid base64.") from exc

    def normalized(value: datetime | None) -> datetime | None:
        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value

    options = {
        "query": body.query.strip(),
        "image_bytes": image,
        "temporal_mode": body.temporal_mode,
        "latency_mode": body.latency_mode,
        "fusion_mode": body.fusion_mode,
        "tree_boost_enabled": body.tree_boost,
        "historical_tree_boost": body.historical_tree_boost,
        "at_time": normalized(body.at_time),
        "at_tx_time": normalized(body.at_tx_time),
        "top_k": body.top_k,
        "lineage_ids": body.lineage_ids or None,
    }
    try:
        if body.collections:
            health = SearchHealth()
            pairs, elapsed, searched = await service.search_multi(
                collection_names=collections, health=health, **options,
            )
            return {
                "collections": searched, "query": body.query, "elapsed_ms": elapsed,
                "retrieval_health": health.model_dump(), "results": _hits_payload(pairs),
            }
        result = await service.search(collection_name=collections[0], **options)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "collection": result.collection, "query": result.query, "elapsed_ms": result.timings.total_ms,
        "index_freshness": result.index_freshness,
        "retrieval_health": {
            "result_status": result.result_status, "vector_readiness": result.vector_readiness,
            "channels": result.channels.model_dump(),
            "degradations": [item.model_dump() for item in result.degradations],
            "counts": result.chunk_counts,
        },
        "results": _hits_payload([(result.collection, hit) for hit in result.hits]),
        **({"section_changes": result.section_changes.model_dump()} if result.section_changes else {}),
    }
