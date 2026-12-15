from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from deltarag.engine.chat_engine import (
    list_all_chat_skills,
    list_all_chat_tools,
    suggested_models_for_config,
)
from deltarag.engine.chat_purposes import generate_chat_purposes
from deltarag.engine.demo_mode import (
    DEMO_MAX_VISITOR_CONVERSATIONS,
    DEMO_SHOWCASE_CONV_ID,
    enforce_demo_rate_limit,
    reject_in_demo_mode,
)
from deltarag.engine.resource_scopes import load_effective_settings
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.chat_attachments import delete_chat_with_previews
from deltarag.interfaces.deps import RequestAccess, personal_skill_owner
from deltarag.interfaces.requests import (
    CreateConversationRequest,
    UpdateConversationRequest,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/chat/meta")
    async def chat_meta(request: Request) -> dict[str, Any]:
        _, tenant_id, _, user = await access.resolve_tenant_context(request, required_permission="chat:use")
        owner = personal_skill_owner(user, demo=svc.cfg.demo.enabled)
        runtime = await load_effective_settings(svc, tenant_id, owner)
        all_skills = await list_all_chat_skills(svc, tenant_id, owner, runtime)
        all_tools, dispatch = await list_all_chat_tools(svc, runtime)
        scoped_models = [
            {"id": item["id"], "label": item["name"], "provider": item["provider"], "scope_type": item["scope_type"]}
            for item in runtime.models if item["enabled"] and runtime.allowed("models", item["id"], item["scope_type"])
        ]
        models = scoped_models + [
            item for item in suggested_models_for_config(svc) if runtime.allowed("models", item["id"])
        ]
        ws_cfg = svc.cfg.models.web_search
        llm_cfg = svc.cfg.models.llm
        pooled_chat = svc.cfg.models.profiles_for("llm")
        llm_configured = (
            llm_cfg.provider != "none"
            and (llm_cfg.provider in {"vllm", "ollama"} or bool(llm_cfg.resolved_api_key()) or any(svc.provider_keys.managed(llm_cfg, name) for name in [llm_cfg.model, *llm_cfg.extra_models]))
        ) or bool(pooled_chat)
        default_model = (
            llm_cfg.model
            if llm_cfg.provider != "none"
            else (pooled_chat[0].model if pooled_chat else llm_cfg.model)
        )
        model_ids = {item["id"] for item in models}
        default_model = next((config.chat for config in runtime.defaults if config.chat in model_ids), default_model)
        if default_model not in model_ids and models:
            default_model = models[0]["id"]
        mcp_defaults = runtime.default_ids("mcp", {item["id"] for item in runtime.mcp if runtime.mcp_allowed(item)})
        return {
            "default_model": default_model,
            "default_skills": runtime.default_ids("skills", {item["id"] for item in all_skills}),
            "default_mcp_tools": [name for name, item in dispatch.items() if item["server"]["id"] in mcp_defaults] if mcp_defaults else None,
            "default_utility_model": llm_cfg.resolved_default_model() or default_model,
            "llm_configured": bool(models) and (llm_configured or bool(scoped_models)),
            "model_purposes": {name: runtime.model("", name) is not None for name in ("title", "follow_ups", "writing")},
            "web_search_configured": ws_cfg.configured(),
            "web_search_provider": ws_cfg.provider,
            "models": models,
            "skills": [
                {
                    "id": s["id"],
                    "name_zh": s["name_zh"],
                    "name_en": s["name_en"],
                    "desc_zh": s["desc_zh"],
                    "desc_en": s["desc_en"],
                    "builtin": s["builtin"],
                    "scope_type": s["scope_type"],
                    **({"source_filename": s["source_filename"]} if s.get("source_filename") else {}),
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
        enforce_demo_rate_limit(svc, request, bucket="chat_create", limit=20, window_seconds=60)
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
        if svc.cfg.demo.enabled:
            existing_convs = await svc.storage.list_conversations(
                limit=100, tenant_id=active_tid, owner_user_id=uid
            )
            visitor_convs = [
                c for c in existing_convs if c.get("conversation_id") != DEMO_SHOWCASE_CONV_ID
            ]
            for stale in visitor_convs[DEMO_MAX_VISITOR_CONVERSATIONS - 1 :]:
                stale_id = stale.get("conversation_id")
                if stale_id:
                    await delete_chat_with_previews(svc, stale_id)
                    await svc.rbac.unassign_conversation(stale_id)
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

    @router.post("/api/v1/chat/conversations/{conversation_id}/regenerate-title")
    async def regenerate_title(conversation_id: str, request: Request) -> dict[str, Any]:
        if svc.cfg.demo.enabled and conversation_id == DEMO_SHOWCASE_CONV_ID:
            reject_in_demo_mode(svc, "Editing the pinned demo showcase conversation")
        tenant_id = await access.assert_conversation_access(request, conversation_id, required_permission="chat:use")
        _, _, _, user = await access.resolve_tenant_context(request, required_permission="chat:use")
        runtime = await load_effective_settings(svc, tenant_id, personal_skill_owner(user, demo=svc.cfg.demo.enabled))
        if runtime.model("", "title") is None:
            raise HTTPException(status_code=409, detail="Title generation is disabled or the model is unavailable.")
        messages = await svc.storage.list_chat_messages(conversation_id)
        first = next((item["content"] for item in messages if item["role"] == "user" and item["content"].strip()), "")
        last = next((item["content"] for item in reversed(messages) if item["role"] == "assistant"), "")
        if not first:
            raise HTTPException(status_code=409, detail="Send a message before generating a title.")
        result = await generate_chat_purposes(
            svc, ("title",), tenant_id=tenant_id, user_id=(user or {}).get("user_id", ""),
            conversation_id=conversation_id, user_text=first, assistant_text=last, runtime=runtime,
        )
        title = result.get("title")
        if not isinstance(title, str):
            raise HTTPException(status_code=502, detail="The title model returned no usable title.")
        updated = await svc.storage.update_conversation(conversation_id, title=title)
        if not updated:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return updated

    @router.patch("/api/v1/chat/conversations/{conversation_id}")
    async def update_chat_conversation(
        conversation_id: str, req: UpdateConversationRequest, request: Request
    ) -> dict[str, Any]:
        if svc.cfg.demo.enabled and conversation_id == DEMO_SHOWCASE_CONV_ID:
            reject_in_demo_mode(svc, "Editing the pinned demo showcase conversation")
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
        if svc.cfg.demo.enabled and conversation_id == DEMO_SHOWCASE_CONV_ID:
            reject_in_demo_mode(svc, "Deleting the pinned demo showcase conversation")
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        ok = await delete_chat_with_previews(svc, conversation_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        await svc.rbac.unassign_conversation(conversation_id)
        return {"deleted": conversation_id}

    @router.get("/api/v1/chat/conversations/{conversation_id}/messages")
    async def list_chat_messages(conversation_id: str, request: Request) -> list[dict[str, Any]]:
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        if await svc.storage.get_conversation(conversation_id) is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return await svc.storage.list_chat_messages(conversation_id)

    @router.delete("/api/v1/chat/conversations/{conversation_id}/messages/{message_id}")
    async def delete_chat_message(
        conversation_id: str, message_id: str, request: Request
    ) -> dict[str, Any]:
        if svc.cfg.demo.enabled and conversation_id == DEMO_SHOWCASE_CONV_ID:
            reject_in_demo_mode(svc, "Deleting messages from the pinned demo showcase conversation")
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        ok = await svc.storage.delete_chat_message(conversation_id, message_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Message not found.")
        return {"deleted": message_id}

    return router
