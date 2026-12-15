from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, File, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from deltarag.engine.chat_engine import AVAILABLE_SKILLS
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.github_skills import GitHubSkillsImport, fetch_github_skills
from deltarag.engine.resource_scopes import load_effective_settings
from deltarag.engine.scoped_skills import (
    PLATFORM_SKILLS,
    ConcurrentSkillWriteError,
    ScopeType,
    SkillScope,
    StaleSkillError,
)
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess, personal_skill_owner
from deltarag.models import CustomSkillCreateRequest, CustomSkillView


class SkillPatch(BaseModel):
    enabled: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=240)
    prompt: str | None = Field(default=None, min_length=1, max_length=12000)


def list_payload(items: list[CustomSkillView]) -> dict[str, Any]:
    builtin = [{**skill, "builtin": True, "enabled": True} for skill in AVAILABLE_SKILLS]
    return {"builtin": builtin, "custom": items}


def parse_skill_version(value: str | None, *, legacy: bool) -> int | None:
    if value is None and legacy:
        return None
    if value is None:
        raise HTTPException(status_code=428, detail="If-Match is required.")
    if not (value.startswith('"') and value.endswith('"') and value[1:-1].isascii() and value[1:-1].isdigit()):
        raise HTTPException(status_code=400, detail="If-Match must be a quoted resource version.")
    if len(value) > 20:
        raise HTTPException(status_code=400, detail="Invalid resource version.")
    return int(value[1:-1])


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/skills")
    async def list_skills(request: Request) -> dict[str, Any]:
        _, tenant_id, _, user = await access.resolve_tenant_context(request, required_permission="chat:use")
        runtime = await load_effective_settings(svc, tenant_id, personal_skill_owner(user, demo=svc.cfg.demo.enabled))
        items = await svc.skills.effective(tenant_id, runtime.user if runtime.personal_allowed else "")
        return list_payload([item for item in items if runtime.allowed("skills", item.id, item.scope_type)])

    def register(prefix: str, scope_type: ScopeType, *, legacy: bool = False) -> None:
        async def get_scope(request: Request, workspace_id: str | None) -> SkillScope:
            if scope_type == "platform":
                await access.require_settings_access(request)
                return PLATFORM_SKILLS
            if scope_type == "workspace":
                tenant, _ = await access.require_workspace_permission(request, workspace_id, "skills:manage")
                return SkillScope("workspace", tenant)
            tenant, user = await access.require_workspace_permission(request, None, "skills:use")
            if user.get("sso_workspace_id"):
                raise HTTPException(status_code=403, detail="Personal skills require a DeltaRAG account sign-in.")
            runtime = await load_effective_settings(svc, tenant, user["user_id"])
            if not runtime.personal_allowed:
                raise HTTPException(status_code=403, detail="This workspace disables personal resources.")
            return SkillScope("personal", user["user_id"])

        async def get_skills(request: Request, workspace_id: str | None = None) -> dict[str, Any]:
            scope = await get_scope(request, workspace_id)
            return list_payload(await svc.skills.list(scope))

        if not legacy:
            router.add_api_route(prefix, get_skills, methods=["GET"])

        @router.post(prefix, response_model=CustomSkillView)
        async def create_skill(
            req: CustomSkillCreateRequest, request: Request, workspace_id: str | None = None
        ) -> CustomSkillView:
            reject_in_demo_mode(svc, "Custom skill configuration")
            scope = await get_scope(request, workspace_id)
            try:
                return await svc.skills.create(scope, req)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except ConcurrentSkillWriteError as exc:
                raise HTTPException(status_code=409, detail="Skill settings changed. Reload and retry.") from exc

        @router.post(prefix + "/upload", response_model=CustomSkillView)
        async def upload_skill(
            request: Request, file: UploadFile = File(...), workspace_id: str | None = None
        ) -> CustomSkillView:
            reject_in_demo_mode(svc, "Custom skill uploads")
            scope = await get_scope(request, workspace_id)
            limit = 256 * 1024
            raw = await file.read(limit + 1)
            if not raw or len(raw) > limit:
                raise HTTPException(status_code=400, detail="Upload a nonempty Skill file up to 256 KB.")
            try:
                return await svc.skills.upload(scope, file.filename or "SKILL.md", raw.decode("utf-8", errors="replace"))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except ConcurrentSkillWriteError as exc:
                raise HTTPException(status_code=409, detail="Skill settings changed. Reload and retry.") from exc

        @router.post(prefix + "/import-github", response_model=list[CustomSkillView])
        async def import_github(
            spec: GitHubSkillsImport, request: Request, workspace_id: str | None = None,
        ) -> list[CustomSkillView]:
            reject_in_demo_mode(svc, "GitHub skill imports")
            scope = await get_scope(request, workspace_id)
            try:
                return await svc.skills.import_github(scope, await fetch_github_skills(spec))
            except ConcurrentSkillWriteError as exc:
                raise HTTPException(status_code=409, detail="Skill settings changed. Reload and retry.") from exc
            except (httpx.HTTPError, TimeoutError) as exc:
                raise HTTPException(status_code=502, detail="GitHub could not read this public repository or reference.") from exc
            except (ValueError, KeyError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        async def change_skill(
            request: Request, workspace_id: str | None, skill_id: str,
            patch: dict[str, Any] | None, if_match: str | None,
        ) -> CustomSkillView:
            reject_in_demo_mode(svc, "Custom skill changes")
            scope = await get_scope(request, workspace_id)
            version = parse_skill_version(if_match, legacy=legacy)
            try:
                return await svc.skills.change(scope, skill_id, patch, version=version)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail="Skill not found.") from exc
            except StaleSkillError as exc:
                raise HTTPException(status_code=412, detail="The Skill changed. Reload and retry.") from exc
            except ConcurrentSkillWriteError as exc:
                raise HTTPException(status_code=409, detail="Skill settings changed. Reload and retry.") from exc

        @router.patch(prefix + "/{skill_id}", response_model=CustomSkillView)
        async def update_skill(
            skill_id: str, req: SkillPatch, request: Request, workspace_id: str | None = None,
            if_match: str | None = Header(default=None),
        ) -> CustomSkillView:
            patch = req.model_dump(exclude_none=True)
            for field in ("name", "prompt"):
                if field in patch and not patch[field].strip():
                    raise HTTPException(status_code=422, detail=f"{field} cannot be blank.")
            if not patch:
                raise HTTPException(status_code=422, detail="At least one field is required.")
            return await change_skill(request, workspace_id, skill_id, patch, if_match)

        @router.delete(prefix + "/{skill_id}")
        async def delete_skill(
            skill_id: str, request: Request, workspace_id: str | None = None,
            if_match: str | None = Header(default=None),
        ) -> dict[str, str]:
            await change_skill(request, workspace_id, skill_id, None, if_match)
            return {"deleted": skill_id}

    register("/api/v1/skills", "platform", legacy=True)
    register("/api/v1/platform/settings/skills", "platform")
    register("/api/v1/workspaces/{workspace_id}/settings/skills", "workspace")
    register("/api/v1/me/settings/skills", "personal")
    return router
