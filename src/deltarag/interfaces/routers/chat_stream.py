from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter, ValidationError

from deltarag.engine.chat_engine import (
    encode_image_data_uri,
)
from deltarag.engine.demo_mode import (
    DEMO_SHOWCASE_CONV_ID,
    enforce_demo_rate_limit,
)
from deltarag.engine.resource_scopes import load_effective_settings
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess, personal_skill_owner

_SKILL_IDS = TypeAdapter(list[str] | None)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/chat/conversations/{conversation_id}/stream")
    async def stream_chat_message(
        conversation_id: str,
        request: Request,
        message: str = Form(...),
        collection_name: str = Form(default="default"),
        model: str = Form(default=""),
        reasoning_effort: Literal["default", "off", "low", "medium", "high"] = Form(default="default"),
        enabled_tools: str = Form(default=""),
        enabled_skills: str = Form(default=""),
        search_collections: str = Form(default=""),
        search_lineage_ids: str = Form(default=""),
        save_attachments_to_kb: bool = Form(default=False),
        files: list[UploadFile] = File(default=[]),
    ) -> StreamingResponse:
        rbac_active, active_tid, active_tenant, user = await access.resolve_tenant_context(
            request, required_permission="chat:use"
        )
        if svc.cfg.demo.enabled:
            enforce_demo_rate_limit(
                svc,
                request,
                bucket="chat_stream",
                limit=min(20, svc.cfg.demo.rate_limit_rpm),
                window_seconds=60,
            )
            if len(message) > svc.cfg.demo.max_chat_message_chars:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Demo messages are limited to {svc.cfg.demo.max_chat_message_chars} characters."
                    ),
                )
            if files:
                raise HTTPException(
                    status_code=400,
                    detail="File uploads in chat are disabled in online demo mode.",
                )
            if conversation_id == DEMO_SHOWCASE_CONV_ID:
                raise HTTPException(
                    status_code=403,
                    detail="Start a new chat to try custom queries — the showcase conversation is read-only.",
                )
            existing_msgs = await svc.storage.list_chat_messages(conversation_id)
            if len(existing_msgs) >= svc.cfg.demo.max_chat_turns_per_session * 2:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Demo conversation turn limit ({svc.cfg.demo.max_chat_turns_per_session} turns) reached. "
                        "Start a new chat to continue."
                    ),
                )
        if save_attachments_to_kb and rbac_active:
            await access.resolve_tenant_context(request, required_permission="docs:write")

        try:
            skills_list = _SKILL_IDS.validate_json(enabled_skills) if enabled_skills.strip() else None
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail="enabled_skills must be a list of skill IDs.") from exc

        conv = await svc.storage.get_conversation(conversation_id)
        if rbac_active:
            owner = (
                conv.get("tenant_id", "default") if conv
                else await access.lookup_conversation_owner(conversation_id)
            )
            if owner is not None and owner != active_tid:
                raise HTTPException(
                    status_code=403,
                    detail="Conversation does not belong to the active workspace.",
                )
            if conv and user and (user.get("effective_role") or user["role"]) != "admin":
                creator_uid = conv.get("owner_user_id") or ""
                if creator_uid and creator_uid != user["user_id"]:
                    raise HTTPException(
                        status_code=403,
                        detail="You do not have access to another member's private conversation.",
                    )

        svc.stream_broker.require_idle(conversation_id)
        skill_owner = personal_skill_owner(user)
        if model and (await load_effective_settings(svc, active_tid, skill_owner)).model(model) is None:
            raise HTTPException(status_code=403, detail="This model is unavailable in the current scope.")

        allowed_cols_for_turn: list[str] | None = None
        if rbac_active:
            all_cols = await svc.list_collections()
            tenant_col_names = [c.name for c in all_cols if c.tenant_id == active_tid]
            if collection_name not in tenant_col_names:
                starter = await access.ensure_tenant_starter_collection(
                    active_tenant or {"tenant_id": active_tid, "slug": active_tid}
                )
                collection_name = starter.name
                if collection_name not in tenant_col_names:
                    tenant_col_names.append(collection_name)
            allowed_cols_for_turn = tenant_col_names

        uid = user["user_id"] if user else ""
        if not conv:
            await svc.storage.create_conversation(
                conversation_id=conversation_id,
                collection_name=collection_name,
                title="New Chat",
                model=model or svc.cfg.models.llm.model,
                tenant_id=active_tid,
                owner_user_id=uid,
            )
            await svc.rbac.assign_conversation(conversation_id, active_tid, user_id=uid or None)

        tools_list = json.loads(enabled_tools) if enabled_tools.strip() else None
        search_cols_list = json.loads(search_collections) if search_collections.strip() else None
        if allowed_cols_for_turn is not None and search_cols_list:
            allowed_set = set(allowed_cols_for_turn)
            search_cols_list = [c for c in search_cols_list if c in allowed_set] or [
                collection_name
            ]
        search_lids_list = json.loads(search_lineage_ids) if search_lineage_ids.strip() else None

        attachments_meta: list[dict[str, Any]] = []
        image_uris: list[str] = []
        first_img_bytes: bytes | None = None
        doc_texts: list[str] = []

        for uf in files:
            raw_bytes = await uf.read()
            if not raw_bytes:
                continue
            fname = uf.filename or "attachment"
            ctype = uf.content_type or "application/octet-stream"
            is_img = ctype.startswith("image/") or Path(fname).suffix.lower() in {
                ".png",
                ".jpg",
                ".jpeg",
                ".webp",
                ".gif",
            }
            if is_img:
                blob_uri, _, _ = await asyncio.to_thread(
                    svc.cas.put_bytes, raw_bytes, ext=Path(fname).suffix or ".png"
                )
                await svc.storage.add_blob_acl(
                    blob_uri=blob_uri,
                    resource_kind="chat_attachment",
                    resource_id=conversation_id,
                    tenant_id=active_tid,
                    owner_user_id=uid,
                )
                image_uris.append(encode_image_data_uri(raw_bytes, ctype))
                if first_img_bytes is None:
                    first_img_bytes = raw_bytes
                attachments_meta.append(
                    {
                        "name": fname,
                        "mime_type": ctype,
                        "kind": "image",
                        "preview_uri": f"/{blob_uri}",
                        "size": len(raw_bytes),
                    }
                )
            else:
                suffix = Path(fname).suffix or ".txt"
                with tempfile.TemporaryDirectory(prefix="deltarag_chat_") as tmpdir:
                    dest = Path(tmpdir) / f"att{suffix}"
                    dest.write_bytes(raw_bytes)
                    extracted = ""
                    if save_attachments_to_kb:
                        await svc.upsert_file(
                            collection_name=collection_name,
                            external_id=f"chat-uploads/{fname}",
                            file_path=dest,
                            title=Path(fname).stem,
                        )
                    try:
                        parsed = await svc.parser.parse_file(dest)
                        extracted = "\n\n".join(
                            u.text_content for u in parsed.units if u.text_content
                        )
                    except Exception:
                        extracted = raw_bytes.decode("utf-8", errors="ignore")
                if extracted:
                    doc_texts.append(f"### File: {fname}\n{extracted[:4000]}")
                attachments_meta.append(
                    {
                        "name": fname,
                        "mime_type": ctype,
                        "kind": "document",
                        "size": len(raw_bytes),
                        "indexed_to_kb": save_attachments_to_kb,
                    }
                )

        stream_id = svc.stream_broker.start_turn(
            svc,
            conversation_id=conversation_id,
            kwargs={
                "collection_name": collection_name,
                "user_content": message,
                "model_override": model or None,
                "reasoning_effort": reasoning_effort,
                "enabled_tools": tools_list,
                "enabled_skills": skills_list,
                "skill_workspace_id": active_tid,
                "skill_user_id": skill_owner,
                "search_collections": search_cols_list,
                "search_lineage_ids": search_lids_list,
                "allowed_collections": allowed_cols_for_turn,
                "attachments": attachments_meta,
                "image_data_uris": image_uris,
                "attached_image_bytes": first_img_bytes,
                "attachment_context_text": "\n\n".join(doc_texts),
            },
        )

        async def _sse_generator():
            yield f"data: {json.dumps({'type': 'stream_started', 'stream_id': stream_id}, ensure_ascii=False)}\n\n"
            async for ev in svc.stream_broker.subscribe(stream_id):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/api/v1/chat/conversations/{conversation_id}/stop")
    async def stop_chat_stream(conversation_id: str, request: Request) -> dict[str, Any]:
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        cancelled = await svc.stream_broker.cancel_conversation(conversation_id)
        return {"conversation_id": conversation_id, "cancelled": cancelled}

    @router.get("/api/v1/chat/conversations/{conversation_id}/active-stream")
    async def get_active_chat_stream(conversation_id: str, request: Request) -> dict[str, Any]:
        await access.assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        snap = await svc.stream_broker.get_active_stream(conversation_id)
        return {"active": bool(snap and snap["active"]), "snapshot": snap}

    return router
