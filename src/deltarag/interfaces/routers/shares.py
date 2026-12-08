from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import ShareConversationRequest
from deltarag.storage.tenant_context import system_rls_bypass, tenant_scope


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    async def _viewer(request: Request) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        status = await svc.rbac.get_status(access.extract_session_token(request))
        return status.get("current_user"), status

    def _accessible(
        share: dict[str, Any], user: dict[str, Any] | None
    ) -> bool:
        if share["scope"] == "public":
            return True
        if not user or user.get("role") == "pending":
            return False
        memberships = set(user.get("tenant_ids") or [user.get("tenant_id", "default")])
        if share["scope"] == "workspace":
            return share["tenant_id"] in memberships
        allowed = set(share.get("tenant_ids") or []) | {share["tenant_id"]}
        return bool(memberships & allowed)

    def _share_payload(share: dict[str, Any]) -> dict[str, Any]:
        return {
            "token": share["token"],
            "scope": share["scope"],
            "tenant_ids": share["tenant_ids"],
            "allow_clone": share["allow_clone"],
            "created_at": share["created_at"],
            "url_path": f"/share/{share['token']}",
        }

    @router.put("/api/v1/chat/conversations/{conversation_id}/share")
    async def upsert_share(
        conversation_id: str, req: ShareConversationRequest, request: Request
    ) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Public conversation sharing")
        active_tid = await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        conv = await svc.storage.get_conversation(conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        scope = req.scope
        tenant_ids = [tid for tid in req.tenant_ids if tid and tid != active_tid]
        if scope == "tenants" and not tenant_ids:
            raise HTTPException(
                status_code=400,
                detail="Select at least one other workspace to share with.",
            )
        # Public links are always read-only so anonymous visitors can never clone.
        allow_clone = bool(req.allow_clone) and scope != "public"
        status = await svc.rbac.get_status(access.extract_session_token(request))
        user = status.get("current_user") or {}
        share = await svc.storage.upsert_conversation_share(
            conversation_id=conversation_id,
            tenant_id=active_tid,
            scope=scope,
            tenant_ids=tenant_ids,
            allow_clone=allow_clone,
            created_by=user.get("user_id", ""),
        )
        return _share_payload(share)

    @router.get("/api/v1/chat/conversations/{conversation_id}/share")
    async def get_share(conversation_id: str, request: Request) -> dict[str, Any] | None:
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        share = await svc.storage.get_conversation_share(conversation_id)
        return _share_payload(share) if share else None

    @router.delete("/api/v1/chat/conversations/{conversation_id}/share")
    async def revoke_share(conversation_id: str, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Public conversation sharing")
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        removed = await svc.storage.delete_conversation_share(conversation_id)
        return {"revoked": removed}

    @router.get("/api/v1/public/shares/{token}")
    async def read_public_share(token: str, request: Request) -> dict[str, Any]:
        with system_rls_bypass("Resolve a conversation share by its bearer token"):
            share = await svc.storage.get_share_by_token(token)
        if share is None:
            raise HTTPException(status_code=404, detail="This share link no longer exists.")
        hold = await svc.rbac.block_for_workspace_id(str(share["tenant_id"]), implicit_appeal=False)
        if hold:
            raise HTTPException(status_code=403, detail=hold)
        user, viewer_status = await _viewer(request)
        user_block = viewer_status.get("access_block") or {}
        if user_block.get("scope") == "user" and share["scope"] != "public":
            raise HTTPException(status_code=403, detail=user_block)
        if not _accessible(share, user):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Sign in with a member account of the shared workspace to view this conversation."
                    if not user
                    else "This conversation was shared with other workspaces only."
                ),
            )
        with tenant_scope(share["tenant_id"]):
            conv = await svc.storage.get_conversation(share["conversation_id"])
            if conv is None:
                raise HTTPException(status_code=404, detail="The shared conversation was deleted.")
            messages = await svc.storage.list_chat_messages(share["conversation_id"])
        can_clone = bool(user and user.get("effective_role") != "pending") and share["allow_clone"] and share["scope"] != "public"
        return {
            **_share_payload(share),
            "can_clone": can_clone,
            "requires_login": not bool(user),
            "conversation": {
                "title": conv.get("title", ""),
                "model": conv.get("model", ""),
                "collection_name": conv.get("collection_name", ""),
                "created_at": conv.get("created_at", ""),
                "message_count": len(messages),
            },
            "messages": [
                {
                    "message_id": message["message_id"],
                    "role": message["role"],
                    "content": message["content"],
                    "thinking": message.get("thinking", ""),
                    "tool_calls": message.get("tool_calls", []),
                    "model": message.get("model", ""),
                    "reasoning_effort": message.get("reasoning_effort", ""),
                    "created_at": message.get("created_at", ""),
                }
                for message in messages
            ],
        }

    @router.post("/api/v1/public/shares/{token}/clone")
    async def clone_public_share(token: str, request: Request) -> dict[str, Any]:
        _rbac_active, active_tid, active_tenant, user = await access.resolve_tenant_context(
            request, required_permission="chat:use"
        )
        with system_rls_bypass("Resolve a conversation share by its bearer token"):
            share = await svc.storage.get_share_by_token(token)
        if share is None:
            raise HTTPException(status_code=404, detail="This share link no longer exists.")
        hold = await svc.rbac.block_for_workspace_id(str(share["tenant_id"]), implicit_appeal=False)
        if hold:
            raise HTTPException(status_code=403, detail=hold)
        if not _accessible(share, user):
            raise HTTPException(
                status_code=403,
                detail="This conversation was not shared with your workspace.",
            )
        if not share["allow_clone"] or share["scope"] == "public":
            raise HTTPException(
                status_code=403,
                detail="The owner did not allow cloning this conversation.",
            )
        with tenant_scope(share["tenant_id"]):
            source = await svc.storage.get_conversation(share["conversation_id"])
            if source is None:
                raise HTTPException(status_code=404, detail="The shared conversation was deleted.")
            messages = await svc.storage.list_chat_messages(share["conversation_id"])
        starter = await access.ensure_tenant_starter_collection(
            active_tenant or {"tenant_id": active_tid, "slug": active_tid}
        )
        conv = await svc.storage.create_conversation(
            conversation_id=str(uuid.uuid4()),
            collection_name=starter.name,
            title=source.get("title") or "Shared chat",
            model=source.get("model", ""),
            tenant_id=active_tid,
            owner_user_id=user["user_id"] if user else "",
        )
        await svc.rbac.assign_conversation(
            conv["conversation_id"], active_tid, user_id=(user or {}).get("user_id") or None
        )
        cloned = 0
        for message in messages:
            await svc.storage.append_chat_message(
                message_id=str(uuid.uuid4()),
                conversation_id=conv["conversation_id"],
                role=message["role"],
                content=message["content"],
                thinking=message.get("thinking", ""),
                tool_calls=message.get("tool_calls") or [],
                attachments=[],
                model=message.get("model", ""),
                reasoning_effort=message.get("reasoning_effort", "medium"),
            )
            cloned += 1
        return {"conversation": conv, "cloned_messages": cloned}

    return router
