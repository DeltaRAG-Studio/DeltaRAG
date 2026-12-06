from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.resource_scopes import ScopeConflict, VersionMismatch
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    ToggleEnabledRequest,
)
from deltarag.models import (
    ExternalMcpServerCreateRequest,
    ExternalMcpServerView,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/mcp/external",
        response_model=list[ExternalMcpServerView],
        dependencies=[Depends(access.require_settings_access)],
    )
    async def list_external_mcp() -> list[ExternalMcpServerView]:
        return await svc.list_external_mcp_servers()

    @router.post(
        "/api/v1/mcp/external",
        response_model=ExternalMcpServerView,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def create_external_mcp(
        req: ExternalMcpServerCreateRequest,
    ) -> ExternalMcpServerView:
        reject_in_demo_mode(svc, "External MCP server configuration")
        try:
            return await svc.create_external_mcp_server(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.patch(
        "/api/v1/mcp/external/{server_id}",
        response_model=ExternalMcpServerView,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def toggle_external_mcp(
        server_id: str, req: ToggleEnabledRequest
    ) -> ExternalMcpServerView:
        reject_in_demo_mode(svc, "External MCP server configuration")
        try:
            return await svc.toggle_external_mcp_server(server_id, req.enabled)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete(
        "/api/v1/mcp/external/{server_id}",
        dependencies=[Depends(access.require_settings_access)],
    )
    async def delete_external_mcp(server_id: str) -> dict[str, Any]:
        reject_in_demo_mode(svc, "External MCP server configuration")
        deleted = await svc.delete_external_mcp_server(server_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="External MCP server not found.")
        return {"deleted": server_id}

    @router.post(
        "/api/v1/mcp/external/{server_id}/test",
        response_model=ExternalMcpServerView,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def test_external_mcp(server_id: str) -> ExternalMcpServerView:
        reject_in_demo_mode(svc, "External MCP server testing")
        try:
            return await svc.test_external_mcp_server(server_id)
        except (ScopeConflict, VersionMismatch) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
