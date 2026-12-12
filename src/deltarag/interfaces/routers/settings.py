from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from deltarag.engine.config_export import platform_config_snapshot
from deltarag.engine.config_import import MAX_IMPORT_BYTES, StaleConfigImport
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.usage import bind_usage_actor
from deltarag.interfaces.deps import RequestAccess
from deltarag.models import (
    FetchModelsRequest,
    FetchModelsResponse,
    ModelCatalogResponse,
    SystemSettingsResponse,
    SystemSettingsUpdateRequest,
    TestConnectionRequest,
    TestConnectionResponse,
)
from deltarag.storage.tenant_context import tenant_scope


class PlatformConfigImportRequest(BaseModel):
    snapshot: dict[str, Any]
    revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def create_router(
    svc: DeltaRAGService, access: RequestAccess, *, demo: DeltaRAGService | None = None,
) -> APIRouter:
    router = APIRouter()

    async def warning_tenant_id(request: Request) -> str | None:
        token = access.extract_session_token(request)
        if token:
            status = await svc.rbac.get_status(token)
            if status.get("current_user") and (tenant := status.get("active_tenant")):
                return str(tenant["tenant_id"])
        return None

    @router.get("/api/v1/system/settings/export", response_class=JSONResponse)
    async def export_system_settings(
        status: dict[str, Any] = Depends(access.require_platform_admin_session),
    ) -> JSONResponse:
        reject_in_demo_mode(svc, "Platform configuration export")
        snapshot = await platform_config_snapshot(svc, status, demo=demo.cfg.demo if demo else None)
        date = snapshot["exported_at"][:10]
        return JSONResponse(snapshot, headers={
            "Content-Disposition": f'attachment; filename="deltarag-platform-config-{date}.json"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        })

    @router.post(
        "/api/v1/system/settings/import",
        max_body_size=MAX_IMPORT_BYTES,
        dependencies=[Depends(access.require_platform_admin_session)],
    )
    async def import_system_settings(req: PlatformConfigImportRequest) -> JSONResponse:
        reject_in_demo_mode(svc, "Platform configuration import")
        try:
            result = await svc.import_platform_config(req.snapshot, revision=req.revision)
        except StaleConfigImport as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @router.get(
        "/api/v1/system/settings",
        response_model=SystemSettingsResponse,
    )
    async def get_system_settings(
        request: Request, include_lab: bool = Depends(access.require_settings_access),
    ) -> SystemSettingsResponse | JSONResponse:
        settings = await svc.get_masked_settings(warning_tenant_id=await warning_tenant_id(request))
        if not include_lab:
            return JSONResponse(settings.model_dump(mode="json", exclude={"lab"}))
        return settings

    @router.put(
        "/api/v1/system/settings",
        response_model=SystemSettingsResponse,
    )
    async def update_system_settings(
        req: SystemSettingsUpdateRequest,
        request: Request,
        include_lab: bool = Depends(access.require_settings_access),
    ) -> SystemSettingsResponse | JSONResponse:
        reject_in_demo_mode(svc, "Global model and engine configuration")
        if req.lab is not None and not include_lab:
            raise HTTPException(status_code=403, detail="Register a platform administrator to change lab settings.")
        try:
            settings = await svc.update_settings(req, warning_tenant_id=await warning_tenant_id(request))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not include_lab:
            return JSONResponse(settings.model_dump(mode="json", exclude={"lab"}))
        return settings

    @router.post(
        "/api/v1/system/settings/test-connection",
        response_model=TestConnectionResponse,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def test_provider_connection(
        req: TestConnectionRequest, request: Request,
    ) -> TestConnectionResponse:
        reject_in_demo_mode(svc, "External model connection tests")
        status = await svc.rbac.get_status(access.extract_session_token(request))
        tenant_id = (status.get("active_tenant") or {}).get("tenant_id", "default")
        user_id = (status.get("current_user") or {}).get("user_id", "")
        bind_usage_actor(tenant_id, user_id)
        try:
            with tenant_scope(tenant_id):
                return await svc.test_provider_connection(req, usage_tenant_id=tenant_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/v1/system/settings/fetch-models",
        response_model=FetchModelsResponse,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def fetch_provider_models(
        req: FetchModelsRequest,
    ) -> FetchModelsResponse:
        reject_in_demo_mode(svc, "Fetching upstream provider models")
        try:
            return await svc.fetch_provider_models(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get(
        "/api/v1/system/model-catalog",
        response_model=ModelCatalogResponse,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def model_catalog(
        q: str = Query(default="", max_length=200),
        role: str = Query(default="", pattern="^(all|embedding|reranker|llm)$"),
        provider: str = Query(default="", max_length=80),
        limit: int = Query(default=200, ge=1, le=500),
        refresh: bool = Query(default=False),
    ) -> ModelCatalogResponse:
        try:
            return await svc.fetch_model_catalog(
                query=q,
                role=role,
                provider=provider,
                limit=limit,
                refresh=False if svc.cfg.demo.enabled else refresh,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
