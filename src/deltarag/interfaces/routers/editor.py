from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.editor_assets import EDITOR_IMAGE, MAX_IMAGE_BYTES, normalize_editor_image
from deltarag.engine.editor_assist import EditorAssistError, assist_text
from deltarag.engine.resource_scopes import load_effective_settings
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess, personal_skill_owner
from deltarag.interfaces.requests import EditorAssistRequest


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/editor/{collection}/images")
    async def upload_editor_image(
        collection: str, request: Request, file: UploadFile = File(...),
    ) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Document editing")
        await access.assert_collection_access(request, collection, required_permission="docs:write")
        _, _, _, user = await access.resolve_tenant_context(request)
        col = await svc.get_collection(collection)
        if col is None:
            raise HTTPException(status_code=404, detail="Knowledge base not found.")
        raw = await file.read(MAX_IMAGE_BYTES + 1)
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=400, detail="Upload a nonempty image up to 10 MB.")
        try:
            image = await asyncio.to_thread(normalize_editor_image, raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        uri, _, _ = await asyncio.to_thread(svc.cas.put_bytes, image, "png")
        actor = (user or {}).get("user_id", "")
        await svc.storage.add_blob_acl(
            blob_uri=uri, resource_kind=EDITOR_IMAGE, resource_id=f"{col.collection_id}:{actor}",
            tenant_id=col.tenant_id, owner_user_id=actor,
        )
        return {"url": f"/{uri}", "visual_index": svc.embedder_for_collection(col).supports_vision}

    @router.post("/api/v1/editor/assist")
    async def editor_assist(req: EditorAssistRequest, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "AI writing assist")
        _, tenant_id, _, user = await access.resolve_tenant_context(
            request, required_permission="chat:use"
        )
        try:
            text = await assist_text(
                svc,
                action=req.action,
                tenant_id=tenant_id,
                runtime=await load_effective_settings(svc, tenant_id, personal_skill_owner(user, demo=svc.cfg.demo.enabled)),
                text=req.text,
                instruction=req.instruction,
                locale=req.locale,
            )
        except EditorAssistError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"text": text}

    return router
