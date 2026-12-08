"""Scope-owned connector records stored with the existing settings CAS."""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.models import ENV_FIELDS, parse_config, parse_credentials, parse_env
from deltarag.engine.resource_scopes import (
    ScopeConflict,
    VersionMismatch,
    public_resource,
    scope_key,
)
from deltarag.engine.scoped_skills import SkillScope
from deltarag.engine.service import DeltaRAGService

_HIDDEN = {
    "secret",
    "credentials",
    "token",
    "refresh_token",
    "client_secret",
    "app_secret",
    "api_token",
}


class ConnectorStore:
    def __init__(self, service: DeltaRAGService, scope: SkillScope) -> None:
        self.service = service
        self.scope = scope
        self.key = scope_key(scope, "connectors")

    def annotate(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "enabled": True,
            "version": 1,
            "credential_env": {},
            **item,
            "scope_type": self.scope.type,
            "scope_id": self.scope.id,
        }

    def unpack(self, value: Any) -> list[dict[str, Any]]:
        items = value.get("items", []) if isinstance(value, dict) else value
        if not isinstance(items, list):
            return []
        return [self.annotate(item) for item in items if isinstance(item, dict)]

    async def list(self) -> list[dict[str, Any]]:
        row = await self.service.storage.get_setting(self.key)
        return self.unpack(row[0]) if row else []

    async def write(
        self,
        fields: dict[str, Any] | None,
        *,
        resource_id: str = "",
        version: int | None = None,
    ) -> dict[str, Any]:
        new_id = "cn_" + uuid.uuid4().hex[:16]
        for _ in range(8):
            row = await self.service.storage.get_setting(self.key)
            items = self.unpack(row[0]) if row else []
            if resource_id:
                index = next((i for i, item in enumerate(items) if item["id"] == resource_id), None)
                if index is None:
                    raise KeyError(resource_id)
                current = items[index]
                if version is not None and current["version"] != version:
                    raise VersionMismatch("This connector changed. Reload and retry.")
                if fields is None:
                    item = items.pop(index)
                else:
                    item = {**current, **fields, "version": current["version"] + 1}
                    items[index] = item
            else:
                item = self.annotate({**(fields or {}), "id": new_id})
                items.append(item)
            stored = [
                {key: value for key, value in row.items() if key not in {"scope_type", "scope_id"}}
                for row in items
            ]
            if await self.service.storage.compare_and_put_setting(
                self.key,
                {"items": stored},
                row[1] if row else None,
            ):
                return item
        raise ScopeConflict("Connector settings changed. Reload and retry.")


def public_connector(item: dict[str, Any]) -> dict[str, Any]:
    view = public_resource(item)
    for key in list(view):
        if key in _HIDDEN or key.endswith(("_secret", "_token")):
            view.pop(key, None)
    view.pop("has_secret", None)
    view["has_credentials"] = bool(item.get("secret") or item.get("credential_env"))
    personal = item.get("scope_type") == "personal"
    view["shared_publish_allowed"] = not personal
    view["shared_publish_reason"] = "personal_requires_admin_ack" if personal else ""
    return view


def resolve_secrets(service: DeltaRAGService, record: dict[str, Any]) -> dict[str, str]:
    try:
        env = parse_env(record.get("credential_env") or {})
    except ValueError:
        raise ProviderFailure("validation") from None
    resolved: dict[str, str] = {}
    for field, name in (env.items() if record.get("scope_type") == "platform" else ()):
        value = os.environ.get(name, "")
        if value:
            resolved[field] = value
    blob = str(record.get("secret") or "")
    if not blob:
        return resolved
    try:
        raw = service.secret_box.decrypt(blob)
        stored = json.loads(raw) if raw else {}
    except (ValueError, json.JSONDecodeError):
        raise ProviderFailure("auth") from None
    if not isinstance(stored, dict):
        raise ProviderFailure("auth")
    for key, value in stored.items():
        if key in ENV_FIELDS and isinstance(value, str) and value:
            resolved[str(key)] = value
    return resolved


def seal_fields(
    service: DeltaRAGService,
    *,
    name: str,
    provider: str,
    enabled: bool,
    config: Any,
    credentials: Any,
    credential_env: Any,
    clear: bool,
    current: dict[str, Any] | None,
) -> dict[str, Any]:
    cleaned = str(name).strip()
    if not cleaned or len(cleaned) > 160:
        raise ValueError("Connector configuration is invalid.")
    fields: dict[str, Any] = {
        "name": cleaned,
        "provider": provider,
        "enabled": enabled,
        "config": parse_config(provider, config),
        "credential_env": parse_env(credential_env),
    }
    raw = credentials.model_dump() if hasattr(credentials, "model_dump") else credentials
    creds = parse_credentials(raw)
    if clear:
        fields["secret"] = ""
    elif creds:
        fields["secret"] = service.secret_box.encrypt(json.dumps(creds, separators=(",", ":")))
    elif current is None:
        fields["secret"] = ""
    return fields
