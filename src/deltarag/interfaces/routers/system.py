from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.release_check import ReleaseChecker
from deltarag.interfaces.repository_info import RepositoryInfo
from deltarag.models import (
    SystemHealth,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()
    release_checker = ReleaseChecker()
    repository_info = RepositoryInfo()

    @router.get("/api/v1/system/health", response_model=SystemHealth)
    async def system_health(request: Request, probe: bool = Query(default=False)) -> SystemHealth:
        if probe:
            await access.require_platform_admin(request)
        health = await svc.health(probe_embedder=probe)
        if not probe:
            for provider in health.providers:
                provider.base_url = ""
        return health

    @router.get("/api/v1/system/infrastructure", dependencies=[Depends(access.require_platform_admin)])
    async def system_infrastructure() -> list[dict[str, Any]]:
        return await asyncio.to_thread(svc.infrastructure_status)

    @router.get("/api/v1/system/check-update")
    async def system_check_update() -> dict[str, Any]:
        return await release_checker.check()

    @router.get("/api/v1/system/repository")
    async def repository() -> dict[str, str | int | None]:
        return await repository_info.get()

    return router
