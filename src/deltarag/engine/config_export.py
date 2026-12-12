"""Portable, secret-free snapshot of platform configuration."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

from deltarag import __version__
from deltarag.connectors.models import CONFIGS
from deltarag.connectors.store import ConnectorStore
from deltarag.engine.resource_scopes import (
    ResourceStore,
    ScopeDefaults,
    ScopePolicy,
    read_scope_value,
)
from deltarag.engine.scoped_skills import PLATFORM_SKILLS
from deltarag.identity import load_identity, public_identity
from deltarag.providers.key_pool import SETTING as PROVIDER_KEY_POOL_SETTING

if TYPE_CHECKING:
    from deltarag.config import DemoConfig
    from deltarag.engine.service import DeltaRAGService

_POLICY_FIELDS = (
    "allow_open_signup", "default_signup_role", "min_password_length", "session_ttl_hours",
    "allowed_email_domains", "allow_workspace_creation", "platform_contact_email",
)
_RESOURCE_FIELDS = ("id", "name", "enabled", "version")
_STORAGE_URLS = {"postgres_dsn", "redis_url", "s3_endpoint_url", "qdrant_url"}
_SCHEMES = {"http", "https", "redis", "rediss", "postgres", "postgresql"}


def _endpoint(value: str, *, origin_only: bool = False) -> str:
    """Drop URL credentials, query parameters, and fragments. Omit opaque DSNs."""
    try:
        parts = urlsplit(value)
        if parts.scheme not in _SCHEMES or not parts.hostname:
            return ""
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        authority = f"{host}:{parts.port}" if parts.port is not None else host
        return urlunsplit((parts.scheme, authority, "" if origin_only else parts.path, "", ""))
    except ValueError:
        return ""


def _fields(row: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    return {name: row[name] for name in names if name in row}


async def platform_config_snapshot(
    svc: DeltaRAGService, status: dict[str, Any], *, demo: DemoConfig | None = None,
) -> dict[str, Any]:
    cfg = svc.cfg
    storage = cfg.storage.model_dump(
        mode="json", exclude={"s3_access_key", "s3_secret_key", "qdrant_api_key"},
    )
    for field in _STORAGE_URLS:
        storage[field] = _endpoint(storage[field])

    models = {
        role: getattr(cfg.models, role).model_dump(mode="json", exclude={"api_key"})
        for role in ("embedding", "reranker", "llm", "web_search", "web_fetch")
    }
    profiles = [
        profile.model_dump(mode="json", exclude={"api_key"}) for profile in cfg.models.profiles
    ]
    for model in (*models.values(), *profiles):
        if "base_url" in model:
            model["base_url"] = _endpoint(model["base_url"])

    identity, defaults, policy, scoped_models, mcp, connectors, skills, key_pool = await asyncio.gather(
        load_identity(svc.storage),
        read_scope_value(svc, PLATFORM_SKILLS, "defaults"),
        read_scope_value(svc, PLATFORM_SKILLS, "policy"),
        ResourceStore(svc, PLATFORM_SKILLS, "models").list(),
        ResourceStore(svc, PLATFORM_SKILLS, "mcp").list(),
        ConnectorStore(svc, PLATFORM_SKILLS).list(),
        svc.skills.list(PLATFORM_SKILLS),
        svc.storage.get_setting(PROVIDER_KEY_POOL_SETTING),
    )
    identity_view = public_identity(identity, base_url=_endpoint(identity["public_base_url"]))
    identity_view.pop("resolved_base_url")
    identity_view["public_base_url"] = _endpoint(identity["public_base_url"])
    for row in (*identity_view["oauth"]["custom"], identity_view["oauth"]["github"], identity_view["oauth"]["google"]):
        row.pop("configuration_error", None)
        for key in ("callback_url", "authorize_url", "token_url", "userinfo_url", "issuer", "jwks_url", "icon_url"):
            if key in row:
                row[key] = _endpoint(row[key])

    connector_views = []
    for item in connectors:
        view = _fields(item, (*_RESOURCE_FIELDS, "provider"))
        if (schema := CONFIGS.get(item.get("provider"))) and isinstance(item.get("config"), dict):
            fields = tuple(name for name in schema.model_fields if name not in {"email", "folder_token"})
            view["config"] = _fields(item["config"], fields)
        view["has_credentials"] = bool(item.get("secret") or item.get("credential_env"))
        connector_views.append(view)

    server = cfg.server.model_dump(mode="json")
    server["cors_origins"] = [url if url == "*" else _endpoint(url) for url in server["cors_origins"]]
    return {
        "format": "deltarag-platform-config",
        "schema_version": 1,
        "deltarag_version": __version__,
        "exported_at": datetime.now(UTC).isoformat(),
        "settings": {
            "server": server,
            "storage": storage,
            "auth": cfg.auth.model_dump(mode="json") | _fields(status, _POLICY_FIELDS),
            "models": models | {"profiles": profiles},
            "parser": cfg.parser.model_dump(mode="json"),
            "engine": cfg.engine.model_dump(mode="json"),
            "lab": cfg.lab.model_dump(mode="json"),
            "demo": (demo if demo is not None else cfg.demo).model_dump(mode="json"),
            "identity": identity_view,
        },
        "platform_resources": {
            "defaults": ScopeDefaults.model_validate(defaults).model_dump(mode="json"),
            "policy": ScopePolicy.model_validate(policy).model_dump(mode="json"),
            "models": [
                _fields(item, (*_RESOURCE_FIELDS, "provider", "model"))
                | {"url": _endpoint(item.get("url") or ""), "has_secret": bool(item.get("secret"))}
                for item in scoped_models
            ],
            "mcp": [
                _fields(item, (*_RESOURCE_FIELDS, "transport"))
                | {"endpoint_origin": _endpoint(item.get("url") or "", origin_only=True)}
                for item in mcp
            ],
            "connectors": connector_views,
            "provider_key_pool": [
                _fields(item, ("id", "label", "provider", "models", "enabled"))
                | {"base_url": _endpoint(item.get("base_url") or "")}
                for item in (key_pool[0].get("items", []) if key_pool else [])
            ],
            "skills": [
                skill.model_dump(
                    mode="json", include={"id", "name", "enabled", "version", "builtin"},
                ) for skill in skills
            ],
        },
    }
