from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.public_sample_catalog import SampleDatasetInfo
from deltarag.engine.public_samples import list_sample_datasets
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.storage.tenant_context import system_rls_bypass


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/system/activate-staged",
        dependencies=[Depends(access.require_settings_access)],
    )
    async def activate_staged() -> dict[str, int]:
        reject_in_demo_mode(svc, "Activating staged revisions")
        with system_rls_bypass("Platform administrator promotes due staged revisions"):
            promoted = await svc.activate_due_staged()
        return {"promoted_chunks": promoted}

    @router.get("/api/v1/system/sample-datasets", response_model=list[SampleDatasetInfo])
    @router.get("/api/v1/collections/sample-datasets", response_model=list[SampleDatasetInfo])
    async def sample_datasets() -> list[dict[str, Any]]:
        return list_sample_datasets(svc.embedder.supports_vision)

    return router
