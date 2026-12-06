"""Workspace API keys for calling DeltaRAG tools over HTTP."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from deltarag.engine.api_keys import API_SCOPES
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess


class CreateApiKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = Field(min_length=1, max_length=16)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    async def workspace_admin(request: Request) -> tuple[str, dict[str, Any]]:
        _, tenant_id, _, user = await access.resolve_tenant_context(
            request, required_permission="settings:write"
        )
        if user is None:
            raise HTTPException(status_code=401, detail="Workspace administrator sign-in required.")
        return tenant_id, user

    @router.get("/api/v1/api-keys/scopes")
    async def list_scopes(request: Request) -> list[dict[str, Any]]:
        await workspace_admin(request)
        return [
            {"scope": scope, "description": description}
            for scope, description in API_SCOPES.items()
        ]

    @router.get("/api/v1/api-keys")
    async def list_keys(request: Request) -> list[dict[str, Any]]:
        tenant_id, _ = await workspace_admin(request)
        return await svc.list_api_keys(tenant_id)

    @router.post("/api/v1/api-keys")
    async def create_key(body: CreateApiKeyRequest, request: Request) -> dict[str, Any]:
        tenant_id, user = await workspace_admin(request)
        try:
            key, plaintext = await svc.create_api_key(
                name=body.name,
                scopes=body.scopes,
                tenant_id=tenant_id,
                created_by=user["user_id"],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # The plaintext is returned exactly once and never stored.
        return {"key": key, "plaintext": plaintext}

    @router.delete("/api/v1/api-keys/{key_id}")
    async def revoke_key(key_id: str, request: Request) -> dict[str, Any]:
        tenant_id, _ = await workspace_admin(request)
        revoked = await svc.revoke_api_key(key_id, tenant_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="API key not found or already revoked.")
        return {"revoked": True}

    return router
