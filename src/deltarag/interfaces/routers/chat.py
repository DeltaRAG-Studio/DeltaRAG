from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from deltarag.engine.chat_engine import (
    list_all_chat_skills,
    list_all_chat_tools,
    suggested_models_for_config,
)
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    CreateConversationRequest,
    UpdateConversationRequest,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/chat/meta")
    async def chat_meta() -> dict[str, Any]:
        all_skills = await list_all_chat_skills(svc)
        all_tools, _ = await list_all_chat_tools(svc)
        ws_cfg = svc.cfg.models.web_search
        llm_cfg = svc.cfg.models.llm
        pooled_chat = svc.cfg.models.profiles_for("llm")
        llm_configured = (
            llm_cfg.provider != "none"
            and (llm_cfg.provider in {"vllm", "ollama"} or bool(llm_cfg.resolved_api_key()))
        ) or bool(pooled_chat)
        default_model = (
            llm_cfg.model
            if llm_cfg.provider != "none"
            else (pooled_chat[0].model if pooled_chat else llm_cfg.model)
        )
        return {
            "default_model": default_model,
            "default_utility_model": llm_cfg.resolved_default_model() or default_model,
            "llm_configured": llm_configured,
            "web_search_configured": ws_cfg.configured(),
            "web_search_provider": ws_cfg.provider,
            "models": suggested_models_for_config(svc),
            "skills": [
                {
                    "id": s["id"],
                    "name_zh": s["name_zh"],
                    "name_en": s["name_en"],
                    "desc_zh": s["desc_zh"],
                    "desc_en": s["desc_en"],
                    "builtin": bool(s.get("builtin", True)),
                }
                for s in all_skills
            ],
            "tools": all_tools,
        }

    @router.get("/api/v1/chat/conversations")
    async def list_chat_conversations(request: Request) -> list[dict[str, Any]]:
        rbac_active, active_tid, _, user = await access.resolve_tenant_context(
            request, required_permission="chat:use"
        )
        if not rbac_active:
            return await svc.storage.list_conversations(limit=200)
        is_admin = bool(user and (user.get("effective_role") or user["role"]) == "admin")
        uid = user["user_id"] if user else ""
        return await svc.storage.list_conversations(
            limit=200,
            tenant_id=active_tid,
            owner_user_id=None if is_admin else uid,
        )

    @router.post("/api/v1/chat/conversations")
    async def create_chat_conversation(
        req: CreateConversationRequest, request: Request
    ) -> dict[str, Any]:
        rbac_active, active_tid, active_tenant, user = await access.resolve_tenant_context(
            request, required_permission="chat:use"
        )
        col_name = req.collection_name
        if rbac_active:
            owner = await access.get_collection_owner_tid(col_name)
            if owner != active_tid:
                starter = await access.ensure_tenant_starter_collection(
                    active_tenant or {"tenant_id": active_tid, "slug": active_tid}
                )
                col_name = starter.name
        uid = user["user_id"] if user else ""
        conv = await svc.storage.create_conversation(
            conversation_id=str(uuid.uuid4()),
            collection_name=col_name,
            title=req.title or "New Chat",
            model=req.model or svc.cfg.models.llm.model,
            tenant_id=active_tid,
            owner_user_id=uid,
        )
        await svc.rbac.assign_conversation(
            conv["conversation_id"],
            active_tid,
            user_id=uid or None,
        )
        return conv

    @router.patch("/api/v1/chat/conversations/{conversation_id}")
    async def update_chat_conversation(
        conversation_id: str, req: UpdateConversationRequest, request: Request
    ) -> dict[str, Any]:
        active_tid = await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        if req.collection_name is not None:
            col = await svc.get_collection(req.collection_name)
            if not col:
                raise HTTPException(
                    status_code=404,
                    detail=f"Collection '{req.collection_name}' not found.",
                )
            rbac_status = await svc.rbac.get_status(access.extract_session_token(request))
            if rbac_status["initialized"] and col.tenant_id != active_tid:
                raise HTTPException(
                    status_code=403,
                    detail=f"Collection '{req.collection_name}' does not belong to the active workspace.",
                )
        updated = await svc.storage.update_conversation(
            conversation_id,
            title=req.title,
            model=req.model,
            collection_name=req.collection_name,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return updated

    @router.delete("/api/v1/chat/conversations/{conversation_id}")
    async def delete_chat_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        ok = await svc.storage.delete_conversation(conversation_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        await svc.storage.delete_blob_acls_for_resource("chat_attachment", conversation_id)
        await svc.rbac.unassign_conversation(conversation_id)
        return {"deleted": conversation_id}

    @router.get("/api/v1/chat/conversations/{conversation_id}/messages")
    async def list_chat_messages(conversation_id: str, request: Request) -> list[dict[str, Any]]:
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        return await svc.storage.list_chat_messages(conversation_id)

    @router.delete("/api/v1/chat/conversations/{conversation_id}/messages/{message_id}")
    async def delete_chat_message(
        conversation_id: str, message_id: str, request: Request
    ) -> dict[str, Any]:
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        ok = await svc.storage.delete_chat_message(conversation_id, message_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Message not found.")
        return {"deleted": message_id}

    return router
