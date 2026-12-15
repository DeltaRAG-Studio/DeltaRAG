"""Manage model, MCP and workspace policy records by explicit scope."""

from __future__ import annotations

from typing import Any, Literal

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from deltarag.engine.chat_engine import _build_chat_endpoint_url, suggested_models_for_config
from deltarag.engine.demo_mode import enforce_demo_rate_limit, reject_in_demo_mode
from deltarag.engine.extensions import probe_external_mcp_server
from deltarag.engine.mcp_discovery import DISCOVERY_REVISION
from deltarag.engine.public_transport import public_http_options
from deltarag.engine.resource_scopes import (
    MODEL_HOSTS,
    ResourceStore,
    ScopeConflict,
    ScopeDefaults,
    ScopePolicy,
    VersionMismatch,
    load_effective_settings,
    public_resource,
    read_scope_value,
    scope_key,
    scoped_https,
)
from deltarag.engine.scoped_skills import PLATFORM_SKILLS, ScopeType, SkillScope
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess, personal_skill_owner
from deltarag.interfaces.routers.skills import parse_skill_version
from deltarag.providers.local_net import runtime_model_http_options
from deltarag.providers.ollama import ollama_base_url
from deltarag.security import validate_provider_base_url

Kind = Literal["models", "mcp"]


def _demo_personal_chat(service: DeltaRAGService, scope_type: str, kind: str) -> bool:
    """Demo visitors may save a personal chat model. The sandbox reset clears it."""
    return bool(service.cfg.demo.enabled and scope_type == "personal" and kind in {"models", "defaults"})


def _limit_demo_model_write(service: DeltaRAGService, request: Request, *, test: bool) -> None:
    enforce_demo_rate_limit(
        service, request,
        bucket="demo_model_test" if test else "demo_model_write",
        limit=6 if test else 30,
        window_seconds=60 if test else 3600,
    )


class ResourceFields(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    provider: Literal["openai_compat", "deepseek", "ollama", "vllm"] | None = None
    model: str | None = Field(default=None, max_length=250)
    url: str | None = Field(default=None, max_length=1000)
    secret: str | None = Field(default=None, max_length=4000)
    clear_secret: bool = False
    enabled: bool | None = None


async def _validated_fields(
    service: DeltaRAGService, scope: SkillScope, kind: Kind,
    inputs: ResourceFields, current: dict[str, Any],
) -> dict[str, Any]:
    fields = inputs.model_dump(exclude={"secret", "clear_secret"}, exclude_none=True)
    if current and fields == {"enabled": False} and not inputs.secret and not inputs.clear_secret:
        return fields
    merged = {**current, **fields}
    if not str(merged.get("name", "")).strip():
        raise ValueError("A resource name is required.")
    if kind == "mcp" and current.get("transport") == "stdio":
        if set(fields) - {"enabled"} or inputs.secret is not None or inputs.clear_secret:
            raise ValueError("Manage stdio connection details in the platform MCP settings.")
        return fields
    raw_url = str(merged.get("url") or "")
    if scope.type == "platform":
        url = validate_provider_base_url(raw_url, allow_local=service.cfg.server.allow_local_provider_urls)
        if httpx.URL(url).userinfo:
            raise ValueError("Put credentials in the secret field.")
    else:
        policy = ScopePolicy.model_validate(await read_scope_value(service, PLATFORM_SKILLS, "policy"))
        url = scoped_https(raw_url, MODEL_HOSTS if kind == "models" else set(policy.mcp_hosts))
    if kind == "models":
        if scope.type != "platform" and merged.get("provider") in {"ollama", "vllm"}:
            raise ValueError("Configure local model providers in platform settings.")
        if not str(merged.get("model", "")).strip() or not merged.get("provider"):
            raise ValueError("A provider and model name are required.")
    else:
        if {"provider", "model"} & fields.keys():
            raise ValueError("Model settings apply only to models.")
        fields["transport"] = "http"
        if current.get("url") != url or inputs.secret or inputs.clear_secret:
            fields.update(status="untested", tools=[], last_error="", discovery_revision=0)
    fields["url"] = url
    if inputs.clear_secret or inputs.secret is not None:
        field = "auth_token_enc" if kind == "mcp" else "secret"
        fields[field] = service.secret_box.encrypt("" if inputs.clear_secret else inputs.secret or "")
    return fields


def create_router(service: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    async def owner(
        request: Request, workspace_id: str | None, scope_type: ScopeType, kind: str, *, write: bool = False,
    ) -> SkillScope:
        if scope_type == "platform":
            if kind == "mcp":
                await access.require_platform_admin(request)
            else:
                await access.require_settings_access(request)
            return PLATFORM_SKILLS
        if scope_type == "workspace":
            permission = "settings:write" if kind in {"policy", "defaults"} else f"{kind}:manage"
            tenant, _ = await access.require_workspace_permission(request, workspace_id, permission)
            return SkillScope("workspace", tenant)
        demo_chat = _demo_personal_chat(service, scope_type, kind)
        permission = "chat:use" if demo_chat else ("models:use" if kind == "defaults" else f"{kind}:use")
        tenant, user = await access.require_workspace_permission(request, workspace_id if kind == "defaults" else None, permission)
        if user.get("sso_workspace_id"):
            raise HTTPException(status_code=403, detail="Personal settings require a DeltaRAG account sign-in.")
        if write and user["role"] == "viewer" and not demo_chat:
            raise HTTPException(status_code=403, detail="Viewers have read-only settings access.")
        runtime = await load_effective_settings(service, tenant, user["user_id"])
        if not runtime.personal_allowed:
            raise HTTPException(status_code=403, detail="This workspace disables personal resources.")
        identity = f"{user['user_id']}:{tenant}" if kind == "defaults" else user["user_id"]
        return SkillScope("personal", identity)

    def register_resources(prefix: str, scope_type: ScopeType, kind: Kind) -> None:
        @router.get(prefix)
        async def list_resources(request: Request, workspace_id: str | None = None) -> list[dict[str, Any]]:
            scope = await owner(request, workspace_id, scope_type, kind)
            return [public_resource(item) for item in await ResourceStore(service, scope, kind).list()]

        @router.post(prefix)
        async def create_resource(inputs: ResourceFields, request: Request, workspace_id: str | None = None) -> dict[str, Any]:
            if _demo_personal_chat(service, scope_type, kind):
                _limit_demo_model_write(service, request, test=False)
            else:
                reject_in_demo_mode(service, "Scoped model and MCP configuration")
            scope = await owner(request, workspace_id, scope_type, kind, write=True)
            try:
                fields = await _validated_fields(service, scope, kind, inputs, {})
                return public_resource(await ResourceStore(service, scope, kind).write(fields))
            except ScopeConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        async def change(
            request: Request, workspace_id: str | None, resource_id: str, if_match: str | None,
            inputs: ResourceFields | None,
        ) -> dict[str, Any]:
            if _demo_personal_chat(service, scope_type, kind):
                _limit_demo_model_write(service, request, test=False)
            else:
                reject_in_demo_mode(service, "Scoped model and MCP configuration")
            scope = await owner(request, workspace_id, scope_type, kind, write=True)
            store = ResourceStore(service, scope, kind)
            version = parse_skill_version(if_match, legacy=False)
            try:
                current = next((item for item in await store.list() if item["id"] == resource_id), None)
                if current is None:
                    raise KeyError(resource_id)
                fields = await _validated_fields(service, scope, kind, inputs, current) if inputs else None
                return public_resource(await store.write(fields, resource_id=resource_id, version=version))
            except KeyError as exc:
                raise HTTPException(status_code=404, detail="Resource not found.") from exc
            except VersionMismatch as exc:
                raise HTTPException(status_code=412, detail=str(exc)) from exc
            except ScopeConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        @router.patch(prefix + "/{resource_id}")
        async def update_resource(
            resource_id: str, inputs: ResourceFields, request: Request, workspace_id: str | None = None,
            if_match: str | None = Header(default=None),
        ) -> dict[str, Any]:
            return await change(request, workspace_id, resource_id, if_match, inputs)

        @router.delete(prefix + "/{resource_id}")
        async def delete_resource(
            resource_id: str, request: Request, workspace_id: str | None = None,
            if_match: str | None = Header(default=None),
        ) -> dict[str, Any]:
            return await change(request, workspace_id, resource_id, if_match, None)

        @router.post(prefix + "/{resource_id}/test")
        async def test_resource(resource_id: str, request: Request, workspace_id: str | None = None) -> dict[str, Any]:
            if _demo_personal_chat(service, scope_type, kind):
                _limit_demo_model_write(service, request, test=True)
            else:
                reject_in_demo_mode(service, "External model and MCP testing")
            scope = await owner(request, workspace_id, scope_type, kind, write=True)
            store = ResourceStore(service, scope, kind)
            item = next((item for item in await store.list() if item["id"] == resource_id), None)
            if item is None:
                raise HTTPException(status_code=404, detail="Resource not found.")
            try:
                if scope.type != "platform":
                    await _validated_fields(service, scope, kind, ResourceFields(), item)
                if kind == "mcp":
                    ok, tools, detail = await probe_external_mcp_server(
                        transport=item.get("transport", "http"), url=item.get("url", ""),
                        command=item.get("command", ""), args=item.get("args", []),
                        auth_token=service.secret_box.decrypt(item.get("auth_token_enc")) or "",
                        allow_local=scope.type == "platform" and service.cfg.server.allow_local_provider_urls,
                    )
                    await store.write(
                        {
                            "status": "connected" if ok else "error", "tools": tools,
                            "last_error": "" if ok else detail, "discovery_revision": DISCOVERY_REVISION,
                        },
                        resource_id=resource_id, version=item["version"],
                    )
                    return {"ok": ok, "detail": detail}
                url = ollama_base_url(item["url"]) if item["provider"] == "ollama" else item["url"]
                secret = service.secret_box.decrypt(item.get("secret"))
                headers = {"Authorization": f"Bearer {secret}"} if secret else {}
                options = (
                    public_http_options(True) if scope.type != "platform"
                    else runtime_model_http_options(url, allow_local=service.cfg.server.allow_local_provider_urls)
                )
                async with httpx.AsyncClient(timeout=15, **options) as client:
                    response = await client.post(_build_chat_endpoint_url(url), headers=headers, json={
                        "model": item["model"], "messages": [{"role": "user", "content": "Reply OK"}],
                    })
                    response.raise_for_status()
                return {"ok": True, "detail": "Model responded."}
            except (VersionMismatch, ScopeConflict) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except KeyError as exc:
                raise HTTPException(status_code=404, detail="Resource not found.") from exc
            except (httpx.HTTPError, ValueError) as exc:
                return {"ok": False, "detail": str(exc)[:240]}

    def register_policy(prefix: str, scope_type: ScopeType) -> None:
        @router.get(prefix + "/policy")
        async def get_policy(request: Request, workspace_id: str | None = None) -> ScopePolicy:
            scope = await owner(request, workspace_id, scope_type, "policy")
            return ScopePolicy.model_validate(await read_scope_value(service, scope, "policy"))

        @router.put(prefix + "/policy")
        async def set_policy(policy: ScopePolicy, request: Request, workspace_id: str | None = None) -> ScopePolicy:
            reject_in_demo_mode(service, "Policy configuration")
            scope = await owner(request, workspace_id, scope_type, "policy")
            if scope_type != "platform":
                policy.mcp_hosts = []
            else:
                policy.mcp_hosts = list(dict.fromkeys(item.strip().lower().rstrip(".") for item in policy.mcp_hosts if item.strip()))
            await service.storage.put_setting(scope_key(scope, "policy"), policy.model_dump())
            return policy

    def register_defaults(prefix: str, scope_type: ScopeType) -> None:
        @router.get(prefix + "/defaults")
        async def get_defaults(request: Request, workspace_id: str | None = None) -> ScopeDefaults:
            scope = await owner(request, workspace_id, scope_type, "defaults")
            return ScopeDefaults.model_validate(await read_scope_value(service, scope, "defaults"))

        @router.put(prefix + "/defaults")
        async def set_defaults(defaults: ScopeDefaults, request: Request, workspace_id: str | None = None) -> ScopeDefaults:
            if _demo_personal_chat(service, scope_type, "defaults"):
                _limit_demo_model_write(service, request, test=False)
            else:
                reject_in_demo_mode(service, "Default resource configuration")
            scope = await owner(request, workspace_id, scope_type, "defaults", write=True)
            tenant = (workspace_id or "") if scope_type != "platform" else ""
            user = scope.id.split(":", 1)[0] if scope_type == "personal" else ""
            runtime = await load_effective_settings(service, tenant, user)
            allowed_models = {row["id"] for row in suggested_models_for_config(service) if runtime.allowed("models", row["id"])}
            allowed_models.update(
                item["id"] for item in runtime.models
                if item["enabled"] and runtime.allowed("models", item["id"], item["scope_type"])
            )
            allowed_skills = {
                item.id for item in await service.skills.effective(tenant, user)
                if item.enabled and runtime.allowed("skills", item.id, item.scope_type)
            }
            allowed_mcp = {item["id"] for item in runtime.mcp if runtime.mcp_allowed(item)}
            groups = [
                ({defaults.chat, defaults.title, defaults.follow_ups, defaults.writing} - {""}, allowed_models),
                (set(defaults.mcp), allowed_mcp), (set(defaults.skills), allowed_skills),
            ]
            if any(not selected <= available for selected, available in groups):
                raise HTTPException(status_code=422, detail="Select only resources available in this scope.")
            await service.storage.put_setting(scope_key(scope, "defaults"), defaults.model_dump())
            return defaults

    for scope_type, path in (
        ("platform", "/api/v1/platform/settings"),
        ("workspace", "/api/v1/workspaces/{workspace_id}/settings"),
        ("personal", "/api/v1/me/settings"),
    ):
        for kind in ("models", "mcp"):
            register_resources(f"{path}/{kind}", scope_type, kind)
        if scope_type != "personal":
            register_policy(path, scope_type)
            register_defaults(path, scope_type)
    register_defaults("/api/v1/me/workspaces/{workspace_id}/settings", "personal")

    @router.get("/api/v1/platform/settings/effective")
    @router.get("/api/v1/workspaces/{workspace_id}/settings/effective")
    async def effective(request: Request, workspace_id: str | None = None) -> dict[str, Any]:
        workspace_id = request.path_params.get("workspace_id")
        if workspace_id is not None:
            tenant, user = await access.require_workspace_permission(request, workspace_id, "chat:use")
            actor = personal_skill_owner(user, demo=service.cfg.demo.enabled)
        else:
            await access.require_settings_access(request)
            tenant, actor = "", ""
        runtime = await load_effective_settings(service, tenant, actor)
        skills = await service.skills.effective(tenant, runtime.user if runtime.personal_allowed else "")
        models = [
            {"id": row["id"], "name": row["label"], "scope_type": "platform", "scope_id": "platform",
             "effective_enabled": runtime.allowed("models", row["id"])}
            for row in suggested_models_for_config(service)
        ]
        models.extend({
            "id": item["id"], "name": item["name"], "scope_type": item["scope_type"], "scope_id": item["scope_id"],
            "effective_enabled": item["enabled"] and runtime.allowed("models", item["id"], item["scope_type"]),
        } for item in runtime.models)
        model_defaults = {}
        for purpose in ("chat", "title", "follow_ups", "writing"):
            for defaults in runtime.defaults:
                ref = getattr(defaults, purpose)
                if any(row["id"] == ref and row["effective_enabled"] for row in models):
                    model_defaults[purpose] = ref
                    break
        mcp = [{
            "id": item["id"], "name": item["name"], "scope_type": item["scope_type"],
            "scope_id": item["scope_id"], "effective_enabled": runtime.mcp_allowed(item),
        } for item in runtime.mcp]
        for row in models:
            row["source"] = row["scope_type"]
            row["default_for"] = [purpose for purpose, ref in model_defaults.items() if row["id"] == ref]
            row["reason_code"] = "" if row["effective_enabled"] else "disabled_or_denied"
        for row in mcp:
            row["source"] = row["scope_type"]
            row["reason_code"] = "" if row["effective_enabled"] else "disabled_or_denied"
        return {
            "models": models, "mcp": mcp,
            "skills": [{
                "id": item.id, "name": item.name, "scope_type": item.scope_type, "scope_id": item.scope_id,
                "source": item.scope_type, "effective_enabled": item.enabled and runtime.allowed("skills", item.id, item.scope_type),
                "reason_code": "" if item.enabled and runtime.allowed("skills", item.id, item.scope_type) else "disabled_or_denied",
            } for item in skills],
            "defaults": {
                **model_defaults,
                "mcp": runtime.default_ids("mcp", {row["id"] for row in mcp if row["effective_enabled"]}) or [],
                "skills": runtime.default_ids("skills", {
                    row.id for row in skills if row.enabled and runtime.allowed("skills", row.id, row.scope_type)
                }) or [],
            },
        }

    return router
