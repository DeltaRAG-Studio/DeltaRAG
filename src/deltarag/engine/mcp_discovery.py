"""Refresh empty tool catalogs recorded by older Streamable HTTP clients."""

from __future__ import annotations

import asyncio
from typing import Any

from deltarag.engine.extensions import probe_external_mcp_server
from deltarag.engine.resource_scopes import (
    EffectiveSettings,
    ResourceStore,
    ScopeConflict,
    VersionMismatch,
)
from deltarag.engine.scoped_skills import SkillScope

DISCOVERY_REVISION = 1


async def chat_mcp_servers(runtime: EffectiveSettings) -> list[dict[str, Any]]:
    servers = [item for item in runtime.mcp if runtime.mcp_allowed(item)]
    candidates = [
        item for item in servers
        if item.get("transport", "http") == "http" and item.get("status") == "connected"
        and not item.get("tools") and not item.get("discovery_revision")
    ][:4]

    async def refresh(item: dict[str, Any]) -> dict[str, Any]:
        service = runtime.service
        scope = SkillScope(item["scope_type"], item["scope_id"])
        store = ResourceStore(service, scope, "mcp")
        try:
            async with asyncio.timeout(8):
                ok, tools, detail = await probe_external_mcp_server(
                    transport="http", url=item["url"],
                    auth_token=service.secret_box.decrypt(item.get("auth_token_enc")) or "",
                    allow_local=scope.type == "platform" and service.cfg.server.allow_local_provider_urls,
                    timeout=6,
                )
        except TimeoutError:
            ok, tools, detail = False, [], "MCP tool discovery timed out."
        try:
            return await store.write(
                {
                    "status": "connected" if ok else "error", "tools": tools,
                    "last_error": "" if ok else detail, "discovery_revision": DISCOVERY_REVISION,
                },
                resource_id=item["id"], version=item["version"],
            )
        except (KeyError, ScopeConflict, VersionMismatch):
            # Respect updates or permission changes that took place during the remote read.
            return {}

    if not candidates:
        return servers
    updated = dict(zip(
        ((item["scope_type"], item["scope_id"], item["id"]) for item in candidates),
        await asyncio.gather(*(refresh(item) for item in candidates)),
        strict=True,
    ))
    return [
        effective for item in servers
        if (effective := updated.get((item["scope_type"], item["scope_id"], item["id"]), item))
    ]
