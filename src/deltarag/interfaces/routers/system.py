from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.release_check import ReleaseChecker
from deltarag.interfaces.repository_info import RepositoryInfo
from deltarag.models import (
    SystemHealth,
)


def create_router(svc: DeltaRAGService) -> APIRouter:
    router = APIRouter()
    release_checker = ReleaseChecker()
    repository_info = RepositoryInfo()

    @router.get("/api/v1/system/health", response_model=SystemHealth)
    async def system_health(probe: bool = Query(default=False)) -> SystemHealth:
        return await svc.health(probe_embedder=probe)

    @router.get("/api/v1/system/infrastructure")
    async def system_infrastructure() -> list[dict[str, Any]]:
        return svc.infrastructure_status()

    @router.get("/api/v1/system/check-update")
    async def system_check_update() -> dict[str, Any]:
        return await release_checker.check()

    @router.get("/api/v1/system/repository")
    async def repository() -> dict[str, str | int | None]:
        return await repository_info.get()

    return router
