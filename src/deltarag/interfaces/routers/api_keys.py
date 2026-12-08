"""Workspace API keys for calling DeltaRAG tools over HTTP."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from deltarag.engine.api_keys import (
    API_SCOPES,
    LEGACY_WILDCARD_SCOPES,
    WILDCARD_SCOPE,
    account_allows_scope,
)
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.resource_scopes import tool_scope_denied
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess


class CreateApiKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = Field(min_length=1, max_length=16)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    async def workspace_user(request: Request, workspace_id: str | None) -> tuple[str, dict[str, Any]]:
        return await access.require_workspace_permission(request, workspace_id, "docs:read")

    async def visible_keys(tenant_id: str, user: dict[str, Any]) -> list[dict[str, Any]]:
        keys = await svc.list_api_keys(tenant_id)
        if user["effective_role"] == "admin":
            return keys
        return [key for key in keys if key["created_by"] == user["user_id"]]

    @router.get("/api/v1/api-keys/scopes")
    @router.get("/api/v1/workspaces/{workspace_id}/api-keys/scopes")
    async def list_scopes(request: Request, workspace_id: str | None = None) -> list[dict[str, Any]]:
        tenant_id, user = await workspace_user(request, workspace_id)
        return [
            {"scope": scope, "description": description}
            for scope, description in API_SCOPES.items()
            if account_allows_scope(user, scope) and not await tool_scope_denied(svc, tenant_id, scope)
        ]

    @router.get("/api/v1/api-keys")
    @router.get("/api/v1/workspaces/{workspace_id}/api-keys")
    async def list_keys(request: Request, workspace_id: str | None = None) -> list[dict[str, Any]]:
        tenant_id, user = await workspace_user(request, workspace_id)
        return await visible_keys(tenant_id, user)

    @router.post("/api/v1/api-keys")
    @router.post("/api/v1/workspaces/{workspace_id}/api-keys")
    async def create_key(body: CreateApiKeyRequest, request: Request, workspace_id: str | None = None) -> dict[str, Any]:
        reject_in_demo_mode(svc, "API key creation")
        tenant_id, user = await workspace_user(request, workspace_id)
        scopes = {scope.strip() for scope in body.scopes if scope.strip()}
        if WILDCARD_SCOPE in scopes and (workspace_id is not None or user["role"] != "admin"):
            raise HTTPException(status_code=400, detail="Select explicit scopes for a workspace API key.")
        if scopes - API_SCOPES.keys() - {WILDCARD_SCOPE}:
            raise HTTPException(status_code=400, detail="Unknown API key scope.")
        granted = LEGACY_WILDCARD_SCOPES if WILDCARD_SCOPE in scopes else scopes
        for scope in granted:
            if not account_allows_scope(user, scope):
                raise HTTPException(status_code=403, detail="This scope exceeds your account or workspace permissions.")
            if await tool_scope_denied(svc, tenant_id, scope):
                raise HTTPException(status_code=403, detail="This scope is disabled by workspace policy.")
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
    @router.delete("/api/v1/workspaces/{workspace_id}/api-keys/{key_id}")
    async def revoke_key(key_id: str, request: Request, workspace_id: str | None = None) -> dict[str, Any]:
        reject_in_demo_mode(svc, "API key revocation")
        tenant_id, user = await workspace_user(request, workspace_id)
        if user["effective_role"] != "admin" and not any(
            key["key_id"] == key_id for key in await visible_keys(tenant_id, user)
        ):
            raise HTTPException(status_code=404, detail="API key not found or already revoked.")
        revoked = await svc.revoke_api_key(key_id, tenant_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="API key not found or already revoked.")
        return {"revoked": True}

    return router
