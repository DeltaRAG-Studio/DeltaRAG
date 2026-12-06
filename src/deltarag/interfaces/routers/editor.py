from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from deltarag.engine.editor_assist import EditorAssistError, assist_text
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import EditorAssistRequest


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/editor/assist")
    async def editor_assist(req: EditorAssistRequest, request: Request) -> dict[str, Any]:
        _, tenant_id, _, _ = await access.resolve_tenant_context(
            request, required_permission="chat:use"
        )
        try:
            text = await assist_text(
                svc,
                action=req.action,
                tenant_id=tenant_id,
                text=req.text,
                instruction=req.instruction,
                locale=req.locale,
            )
        except EditorAssistError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"text": text}

    return router
