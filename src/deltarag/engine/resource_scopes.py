"""Resolve resource ownership, policy and defaults for a work request."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import httpx
from pydantic import BaseModel, Field

from deltarag.config import LLMModelConfig
from deltarag.dashscope_endpoints import DASHSCOPE_HOSTS, compatible_model_base
from deltarag.engine.scoped_skills import PLATFORM_SKILLS, SkillScope
from deltarag.engine.web_fetch import public_url

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService

ResourceKind = Literal["models", "mcp", "skills"]
MODEL_HOSTS = DASHSCOPE_HOSTS | {"api.openai.com", "api.deepseek.com", "api.jina.ai", "openrouter.ai"}


class ScopePolicy(BaseModel):
    blocked_ids: list[str] = Field(default_factory=list, max_length=500)
    disabled_resources: list[ResourceKind] = Field(default_factory=list, max_length=3)
    allow_personal: bool = True
    mcp_hosts: list[str] = Field(default_factory=list, max_length=100)
    denied_tool_scopes: list[str] = Field(default_factory=list, max_length=30)


class ScopeDefaults(BaseModel):
    chat: str = ""
    title: str = ""
    follow_ups: str = ""
    writing: str = ""
    mcp: list[str] = Field(default_factory=list, max_length=100)
    skills: list[str] = Field(default_factory=list, max_length=100)


def scope_key(scope: SkillScope, suffix: str) -> str:
    if scope.type == "platform" and suffix == "mcp":
        return "external_mcp_servers"
    return f"settings:v1:{scope.type}:{scope.id}:{suffix}"


def scoped_https(value: str, hosts: set[str] | frozenset[str]) -> str:
    try:
        url = public_url(value)
    except (ValueError, httpx.InvalidURL) as exc:
        raise ValueError("Use a public HTTPS endpoint with an approved host.") from exc
    if url.scheme != "https" or url.host.rstrip(".").lower() not in hosts:
        raise ValueError("This HTTPS host is not approved for this resource.")
    return str(url)


async def read_scope_value(service: DeltaRAGService, scope: SkillScope, suffix: str) -> dict[str, Any]:
    row = await service.storage.get_setting(scope_key(scope, suffix))
    return row[0] if row and isinstance(row[0], dict) else {}


class ScopeConflict(ValueError):
    pass


class VersionMismatch(ValueError):
    pass


class ResourceStore:
    def __init__(self, service: DeltaRAGService, scope: SkillScope, kind: ResourceKind):
        self.service = service
        self.scope = scope
        self.key = scope_key(scope, kind)
        self.prefix = "scm_" if kind == "models" else "mcp_"

    def unpack(self, value: Any) -> list[dict[str, Any]]:
        items = value.get("items", []) if isinstance(value, dict) else value
        return [self.annotate(item) for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def annotate(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "enabled": True, "version": 1, **item,
            "scope_type": self.scope.type, "scope_id": self.scope.id,
        }

    async def list(self) -> list[dict[str, Any]]:
        row = await self.service.storage.get_setting(self.key)
        return self.unpack(row[0]) if row else []

    async def write(
        self, fields: dict[str, Any] | None, *, resource_id: str = "", version: int | None = None,
    ) -> dict[str, Any]:
        new_id = self.prefix + uuid.uuid4().hex[:16]
        for _ in range(8):
            row = await self.service.storage.get_setting(self.key)
            items = self.unpack(row[0]) if row else []
            if resource_id:
                index = next((i for i, item in enumerate(items) if item["id"] == resource_id), None)
                if index is None:
                    raise KeyError(resource_id)
                current = items[index]
                if version is not None and current["version"] != version:
                    raise VersionMismatch("This resource changed. Reload and retry.")
                if fields is None:
                    item = items.pop(index)
                else:
                    item = {**current, **fields, "version": current["version"] + 1}
                    items[index] = item
            else:
                item = self.annotate({**(fields or {}), "id": new_id})
                items.append(item)
            if await self.service.storage.compare_and_put_setting(self.key, {"items": items}, row[1] if row else None):
                return item
        raise ScopeConflict("Settings changed repeatedly. Reload and retry.")


@dataclass
class EffectiveSettings:
    service: DeltaRAGService
    workspace: str
    user: str
    policies: tuple[ScopePolicy, ...]
    defaults: tuple[ScopeDefaults, ...]
    models: list[dict[str, Any]]
    mcp: list[dict[str, Any]]

    @property
    def personal_allowed(self) -> bool:
        return all(policy.allow_personal for policy in self.policies)

    def allowed(self, kind: ResourceKind, resource_id: str, scope_type: str = "platform") -> bool:
        return (scope_type != "personal" or self.personal_allowed) and all(
            kind not in policy.disabled_resources and resource_id not in policy.blocked_ids
            for policy in self.policies
        )

    def tool_allowed(self, scope: str) -> bool:
        return all(scope not in policy.denied_tool_scopes for policy in self.policies)

    def model(self, selected: str, purpose: Literal["chat", "title", "follow_ups", "writing"] = "chat") -> LLMModelConfig | None:
        choice = self.service.cfg.models.llm.purposes.get(purpose) if purpose != "chat" else None
        if choice is not None and not choice.enabled:
            return None
        refs = [selected] if selected else [getattr(default, purpose) for default in self.defaults]
        if not selected and choice and choice.model.strip().startswith("scm_"):
            refs.append(choice.model.strip())
        legacy = self.service.cfg.models.llm
        legacy_ids = {legacy.model, legacy.default_model, *legacy.extra_models}
        legacy_ids.update(profile.model for profile in self.service.cfg.models.profiles_for("llm"))
        for ref in filter(None, refs):
            match = next((record for record in self.models if record["id"] == ref), None)
            if match and match["enabled"] and self.allowed("models", ref, match["scope_type"]):
                return LLMModelConfig(
                    provider=match["provider"], model=match["model"], base_url=compatible_model_base(match["url"]),
                    api_key=self.service.secret_box.decrypt(match.get("secret")) or None, api_key_env="", inherit_env=False,
                    public_endpoint_only=match["scope_type"] != "platform",
                )
            if not match and ref in legacy_ids and not ref.startswith("scm_") and self.allowed("models", ref):
                return self.service.resolve_chat_llm_config(ref).model_copy(update={"model": ref})
            if selected:
                return None
        cfg = self.service.resolve_purpose_model(purpose) if purpose != "chat" else self.service.resolve_chat_llm_config("")
        if cfg and purpose != "chat" and cfg.provider not in {"ollama", "vllm"} and not (cfg.resolved_api_key() or self.service.provider_keys.managed(cfg)):
            return None
        return cfg if cfg and not cfg.model.startswith("scm_") and self.allowed("models", cfg.model) else None

    def default_ids(self, kind: Literal["mcp", "skills"], allowed: set[str]) -> list[str] | None:
        for default in self.defaults:
            selected = [ref for ref in getattr(default, kind) if ref in allowed]
            if selected:
                return selected
        return None

    def mcp_allowed(self, item: dict[str, Any]) -> bool:
        if not item["enabled"] or not self.allowed("mcp", item["id"], item["scope_type"]):
            return False
        if item["scope_type"] != "platform":
            try:
                scoped_https(item.get("url", ""), set(self.policies[0].mcp_hosts))
            except ValueError:
                return False
        return True


async def load_effective_settings(service: DeltaRAGService, workspace: str = "", user: str = "") -> EffectiveSettings:
    scopes = [PLATFORM_SKILLS]
    if workspace:
        scopes.append(SkillScope("workspace", workspace))
    policies = tuple([
        ScopePolicy.model_validate(await read_scope_value(service, scope, "policy")) for scope in scopes
    ])
    if user and all(rule.allow_personal for rule in policies):
        scopes.append(SkillScope("personal", user))
    default_scopes = [
        SkillScope("personal", f"{scope.id}:{workspace}") if scope.type == "personal" else scope
        for scope in reversed(scopes)
    ]
    defaults = tuple([
        ScopeDefaults.model_validate(await read_scope_value(service, scope, "defaults")) for scope in default_scopes
    ])
    models = [item for scope in scopes for item in await ResourceStore(service, scope, "models").list()]
    mcp = [item for scope in scopes for item in await ResourceStore(service, scope, "mcp").list()]
    return EffectiveSettings(service, workspace, user, policies, defaults, models, mcp)


async def tool_scope_denied(service: DeltaRAGService, workspace: str, scope: str) -> bool:
    for owner in (PLATFORM_SKILLS, SkillScope("workspace", workspace)):
        policy = ScopePolicy.model_validate(await read_scope_value(service, owner, "policy"))
        if scope in policy.denied_tool_scopes:
            return True
    return False


def public_resource(item: dict[str, Any]) -> dict[str, Any]:
    hidden = {"secret", "auth_token_enc", "api_key"}
    return {**{key: value for key, value in item.items() if key not in hidden},
            "has_secret": bool(item.get("secret") or item.get("auth_token_enc"))}
