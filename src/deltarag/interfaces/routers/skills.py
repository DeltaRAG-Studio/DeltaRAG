from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from deltarag.engine.chat_engine import (
    AVAILABLE_SKILLS,
)
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    ToggleEnabledRequest,
)
from deltarag.models import (
    CustomSkillCreateRequest,
    CustomSkillView,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/skills")
    async def list_skills(request: Request) -> dict[str, Any]:
        await access.resolve_tenant_context(request, required_permission="chat:use")
        custom = await svc.list_custom_skills()
        return {
            "builtin": [
                {
                    "id": s["id"],
                    "name_zh": s["name_zh"],
                    "name_en": s["name_en"],
                    "desc_zh": s["desc_zh"],
                    "desc_en": s["desc_en"],
                    "prompt": s["prompt"],
                    "builtin": True,
                    "enabled": True,
                }
                for s in AVAILABLE_SKILLS
            ],
            "custom": [c.model_dump(mode="json") for c in custom],
        }

    @router.post(
        "/api/v1/skills",
        response_model=CustomSkillView,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def create_skill(req: CustomSkillCreateRequest) -> CustomSkillView:
        return await svc.create_custom_skill(req)

    @router.post(
        "/api/v1/skills/upload",
        response_model=CustomSkillView,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def upload_skill(file: UploadFile = File(...)) -> CustomSkillView:
        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded skill file is empty.")
        if len(raw_bytes) > 256 * 1024:
            raise HTTPException(status_code=400, detail="Skill file exceeds 256 KB limit.")
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        try:
            return await svc.upload_custom_skill(file.filename or "SKILL.md", raw_text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.patch(
        "/api/v1/skills/{skill_id}",
        response_model=CustomSkillView,
        dependencies=[Depends(access.require_settings_access)],
    )
    async def toggle_skill(skill_id: str, req: ToggleEnabledRequest) -> CustomSkillView:
        try:
            return await svc.toggle_custom_skill(skill_id, req.enabled)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete(
        "/api/v1/skills/{skill_id}",
        dependencies=[Depends(access.require_settings_access)],
    )
    async def delete_skill(skill_id: str) -> dict[str, Any]:
        deleted = await svc.delete_custom_skill(skill_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Custom skill not found.")
        return {"deleted": skill_id}

    return router
