"""Resolve the current tenant and collection access before answering inbound IM."""

from typing import Any

from fastapi import HTTPException

from deltarag.auth import has_permission
from deltarag.engine.service import DeltaRAGService
from deltarag.im_channels import answer_with_collection, workspace_binding_issue
from deltarag.storage.tenant_context import tenant_scope


async def scoped_answer(svc: DeltaRAGService, channel: dict[str, Any], text: str) -> str:
    tenant_id = str(channel.get("tenant_id") or "")
    await authorize_channel_read(svc, channel)
    with tenant_scope(tenant_id):
        return await answer_with_collection(svc, channel, text)


async def authorize_channel_read(svc: DeltaRAGService, channel: dict[str, Any]) -> None:
    issue = workspace_binding_issue(channel)
    if issue:
        raise HTTPException(status_code=409, detail=issue)
    tenant_id = str(channel.get("tenant_id") or "")
    actor = await svc.rbac.workspace_actor(channel["owner_user_id"], tenant_id)
    if actor is None or not has_permission(actor["effective_role"], "docs:read"):
        raise HTTPException(status_code=403, detail="Channel owner cannot access this workspace.")
    with tenant_scope(tenant_id):
        name = channel.get("collection_name")
        if name:
            collection = await svc.storage.get_collection(name)
            if collection is None or collection.tenant_id != tenant_id or not await svc.rbac.collection_access_level(
                actor, name=collection.name, tenant_id=tenant_id, created_by=collection.created_by,
            ):
                raise HTTPException(status_code=403, detail="Channel knowledge base is unavailable.")
