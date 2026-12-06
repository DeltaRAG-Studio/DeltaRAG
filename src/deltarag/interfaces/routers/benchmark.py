"""Retrieval benchmarks over built-in datasets, with per-query traces."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from deltarag.engine.benchmark_inputs import BenchmarkQuery, CustomBenchmarkDataset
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


async def start_benchmark(
    svc: DeltaRAGService, access: RequestAccess, request: Request, body: BenchmarkRequest
) -> dict[str, Any]:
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
        await access.authorize_programmatic(request, scope="benchmark:run")
        return {"datasets": svc.benchmark_datasets()}

    @router.get("/api/v1/benchmark/runs")
    async def recent_runs(request: Request) -> dict[str, Any]:
        ctx = await access.authorize_programmatic(request, scope="benchmark:run")
        return {"runs": svc.benchmark_runner().recent(ctx["tenant_id"], usage_actor(ctx["tenant_id"]))}

    @router.post("/api/v1/benchmark/runs")
    async def start_run(body: BenchmarkRequest, request: Request) -> dict[str, Any]:
        return await start_benchmark(svc, access, request, body)

    @router.get("/api/v1/benchmark/runs/{run_id}")
    async def get_run(run_id: str, request: Request) -> dict[str, Any]:
        ctx = await access.authorize_programmatic(request, scope="benchmark:run")
        run = svc.benchmark_runner().get(run_id, ctx["tenant_id"], usage_actor(ctx["tenant_id"]))
        if run is None:
            raise HTTPException(status_code=404, detail="Benchmark run not found.")
        return svc.benchmark_runner().public_view(run)

    return router
