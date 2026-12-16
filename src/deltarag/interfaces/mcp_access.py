"""Workspace API key authorization for externally invoked MCP tools."""

from __future__ import annotations

import os
from typing import Any

from fastapi import HTTPException, Request

from deltarag.engine.api_keys import looks_like_api_key
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess, loopback_owner_enabled, loopback_owner_request
from deltarag.interfaces.request_tenant import bind_request_tenant

MCP_TOOL_SCOPES = {
    "web_fetch": ("web:fetch",),
    "upsert_document": ("ingest:write",),
    "delete_document": ("docs:delete", "docs:purge"),
    "search_latest": ("search:read",),
    "routed_search": ("search:read",),
    "time_travel_search": ("time_travel:read",),
    "compare_versions": ("docs:read",),
    "browse_doc_tree": ("tree:read",),
    "list_collections": ("docs:read",),
    "list_files": ("docs:read",),
}


def _local_owner(scope: str) -> dict[str, Any]:
    if scope == "docs:purge" and os.getenv("DELTARAG_ALLOW_PURGE") != "1":
        raise HTTPException(
            status_code=403,
            detail="Permanent deletion requires DELTARAG_ALLOW_PURGE=1.",
        )
    bind_request_tenant("default")
    return {
        "tenant_id": "default", "actor": "local", "user": None,
        "key_actor": None, "scopes": [], "api_key_id": "",
    }


async def authorize_mcp_tool(
    service: DeltaRAGService,
    request: Request | None,
    scope: str,
    collections: list[str] | None = None,
    *,
    host_file: bool = False,
) -> dict[str, Any]:
    """Authorize one MCP tool call and return the resolved workspace scope.

    The returned mapping carries `tenant_id` plus the acting user (or API key owner)
    so callers can scope listing tools that have no collection argument.
    """
    token = ""
    remote = request is not None
    if request is not None:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
        if not token and loopback_owner_request(service, request):
            return _local_owner(scope)
    elif loopback_owner_enabled(service):
        return _local_owner(scope)
    else:
        token = os.getenv("DELTARAG_API_KEY", "").strip()
        if not token and service.cfg.server.is_loopback_bound():
            status = await service.rbac.get_status()
            if not status["initialized"]:
                bind_request_tenant("default")
                return {
                    "tenant_id": "default", "actor": "local", "user": None,
                    "key_actor": None, "scopes": [], "api_key_id": "",
                }

    if not looks_like_api_key(token):
        raise HTTPException(status_code=401, detail="A workspace API key is required for MCP tools.")
    if remote and host_file:
        raise HTTPException(status_code=403, detail="Host file paths are available only to local stdio clients.")
    if collections and any(not name.strip() or name.strip() == "*" for name in collections):
        raise HTTPException(status_code=422, detail="Specify explicit workspace collections.")

    if request is None:
        request = Request({"type": "http", "headers": [(b"authorization", f"Bearer {token}".encode())]})
    access = RequestAccess(service)
    resolved: dict[str, Any] = {}
    for name in dict.fromkeys(collections or [None]):
        resolved = await access.authorize_programmatic(request, scope=scope, collection=name)
    return resolved
