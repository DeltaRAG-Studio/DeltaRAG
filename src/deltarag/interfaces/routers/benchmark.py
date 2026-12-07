"""Retrieval benchmarks over built-in datasets, with per-query traces."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from deltarag.engine.benchmark_inputs import BenchmarkQuery, CustomBenchmarkDataset
from deltarag.engine.benchmark_research import (
    ResearchError,
    download_verified_report,
    is_recorded_study,
)
from deltarag.engine.benchmark_research import (
    catalog as research_catalog,
)
from deltarag.engine.benchmark_research import (
    replay as research_replay,
)
from deltarag.engine.demo_mode import DEMO_BENCHMARK_DATASET, enforce_demo_rate_limit
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.usage import usage_actor
from deltarag.interfaces.deps import RequestAccess


class BenchmarkRequest(BaseModel):
    dataset: str = "deltarag_core"
    custom_dataset: CustomBenchmarkDataset | None = None
    collection: str | None = Field(default=None, min_length=1, max_length=128)
    queries: list[BenchmarkQuery] | None = Field(default=None, min_length=1, max_length=100)
    mode: Literal["sample", "full"] = "sample"
    top_k: int = Field(default=10, ge=10, le=50)
    latency_mode: Literal["fast", "accurate"] = "accurate"
    fusion_mode: Literal["rrf", "potas"] = "rrf"

    @field_validator("dataset")
    @classmethod
    def recorded_evidence_is_not_a_run(cls, value: str) -> str:
        if is_recorded_study(value):
            raise ValueError("Recorded research evidence cannot be launched as a benchmark run.")
        return value


async def start_benchmark(
    svc: DeltaRAGService, access: RequestAccess, request: Request, body: BenchmarkRequest
) -> dict[str, Any]:
    if svc.cfg.demo.enabled:
        if body.dataset != DEMO_BENCHMARK_DATASET:
            raise HTTPException(
                status_code=403,
                detail="Online demo mode only allows running the built-in 'deltarag_core' benchmark.",
            )
        enforce_demo_rate_limit(svc, request, bucket="benchmark_run", limit=6, window_seconds=60)
        ctx = await access.authorize_programmatic(request, scope="docs:read")
    else:
        ctx = await access.authorize_programmatic(
            request, scope="benchmark:run",
            collection=body.collection if body.dataset == "knowledge_base" else None,
        )
    tenant_id = ctx["tenant_id"]
    try:
        return await svc.benchmark_runner().start(
            **body.model_dump(exclude={"custom_dataset", "queries"}),
            custom_dataset=body.custom_dataset, queries=body.queries,
            tenant_id=tenant_id, user_id=usage_actor(tenant_id)
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/benchmark/datasets")
    async def datasets(request: Request) -> dict[str, Any]:
        scope = "docs:read" if svc.cfg.demo.enabled else "benchmark:run"
        await access.authorize_programmatic(request, scope=scope)
        items = svc.benchmark_datasets()
        if svc.cfg.demo.enabled:
            items = [
                {
                    **item,
                    "available": item["id"] == DEMO_BENCHMARK_DATASET,
                    "demo_restricted": item["id"] != DEMO_BENCHMARK_DATASET,
                }
                for item in items
            ]
        return {"datasets": items}

    @router.get("/api/v1/benchmark/runs")
    async def recent_runs(request: Request) -> dict[str, Any]:
        scope = "docs:read" if svc.cfg.demo.enabled else "benchmark:run"
        ctx = await access.authorize_programmatic(request, scope=scope)
        return {"runs": svc.benchmark_runner().recent(ctx["tenant_id"], usage_actor(ctx["tenant_id"]))}

    @router.post("/api/v1/benchmark/runs")
    async def start_run(body: BenchmarkRequest, request: Request) -> dict[str, Any]:
        return await start_benchmark(svc, access, request, body)

    @router.get("/api/v1/benchmark/runs/{run_id}")
    async def get_run(run_id: str, request: Request) -> dict[str, Any]:
        scope = "docs:read" if svc.cfg.demo.enabled else "benchmark:run"
        ctx = await access.authorize_programmatic(request, scope=scope)
        run = svc.benchmark_runner().get(run_id, ctx["tenant_id"], usage_actor(ctx["tenant_id"]))
        if run is None:
            raise HTTPException(status_code=404, detail="Benchmark run not found.")
        return svc.benchmark_runner().public_view(run)

    @router.get("/api/v1/benchmark/runs/{run_id}/stream")
    async def stream_run(run_id: str, request: Request) -> StreamingResponse:
        scope = "docs:read" if svc.cfg.demo.enabled else "benchmark:run"
        ctx = await access.authorize_programmatic(request, scope=scope)
        runner = svc.benchmark_runner()
        sub = runner.subscribe(run_id, ctx["tenant_id"], usage_actor(ctx["tenant_id"]))
        if sub is None:
            raise HTTPException(status_code=404, detail="Benchmark run not found.")
        initial, queue = sub

        async def event_gen() -> AsyncIterator[str]:
            try:
                yield f"event: snapshot\ndata: {json.dumps(initial, ensure_ascii=False)}\n\n"
                if initial["status"] in {"completed", "failed"}:
                    return
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    etype = msg["type"]
                    yield f"event: {etype}\ndata: {json.dumps(msg['data'], ensure_ascii=False)}\n\n"
                    if etype in {"completed", "failed"}:
                        break
            finally:
                runner.unsubscribe(run_id, queue)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/api/v1/benchmark/research")
    async def research(request: Request) -> dict[str, Any]:
        scope = "docs:read" if svc.cfg.demo.enabled else "benchmark:run"
        await access.authorize_programmatic(request, scope=scope)
        return research_catalog()

    @router.get("/api/v1/benchmark/research/{study_id}/replay")
    async def research_rows(study_id: str, request: Request) -> dict[str, Any]:
        scope = "docs:read" if svc.cfg.demo.enabled else "benchmark:run"
        await access.authorize_programmatic(request, scope=scope)
        try:
            return research_replay(study_id)
        except ResearchError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc

    @router.post("/api/v1/benchmark/research/{study_id}/report")
    async def research_report(study_id: str, request: Request, report_id: str) -> Response:
        scope = "docs:read" if svc.cfg.demo.enabled else "benchmark:run"
        await access.authorize_programmatic(request, scope=scope)
        if svc.cfg.demo.enabled:
            raise HTTPException(
                status_code=403,
                detail="Online demo mode can view recorded research evidence but cannot download release reports.",
            )
        try:
            body, asset = await download_verified_report(study_id, report_id)
        except ResearchError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
        except (httpx.HTTPError, OSError, ValueError) as exc:
            raise HTTPException(status_code=502, detail="The pinned GitHub release could not be downloaded.") from exc
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{asset}"',
                "X-Content-SHA256": hashlib.sha256(body).hexdigest(),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router
