"""Resolve imports from persisted connectors under the initiator's current permissions."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any

import httpx

from deltarag.connectors.capabilities import provider_label
from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import open_client
from deltarag.connectors.identity import clean_name
from deltarag.connectors.importing.catalog import (
    ConnectorDenied,
    ConnectorFile,
    ConnectorInvalid,
    ConnectorItemMissing,
    ConnectorNode,
    ConnectorPage,
    ConnectorReadError,
    ConnectorTooLarge,
    ImportableConnector,
)
from deltarag.connectors.registry import browse_item, download_item, find_item
from deltarag.connectors.store import ConnectorStore
from deltarag.engine.resource_scopes import load_effective_settings
from deltarag.engine.scoped_skills import PLATFORM_SKILLS, SkillScope
from deltarag.storage.tenant_context import tenant_scope

if TYPE_CHECKING:
    from deltarag.engine.service import DeltaRAGService


def _node(row: dict[str, Any], *, directory: bool = False) -> ConnectorNode:
    return ConnectorNode(
        remote_id=row["item_id"],
        name=row["name"],
        kind="folder" if directory else "file",
        revision=row.get("upstream_revision") or "",
        size_bytes=int(row.get("size") or 0),
        import_self=directory and row["downloadable"],
    )


def _error(exc: Exception) -> ConnectorReadError:
    if isinstance(exc, ProviderFailure):
        if exc.kind in {"auth", "redirect"}:
            return ConnectorDenied()
        if exc.kind == "validation":
            return ConnectorInvalid()
        if exc.kind == "missing":
            return ConnectorItemMissing()
        if exc.kind == "too_large":
            return ConnectorTooLarge()
    return ConnectorReadError()


class ConfiguredReader:
    def __init__(self, service: DeltaRAGService, record: dict[str, Any]) -> None:
        self.service = service
        self.record = record
        self.provider_id = record["provider"]
        self.issuer_label = provider_label(record)

    async def list_children(self, folder_id: str, cursor: str | None, *, limit: int) -> ConnectorPage:
        try:
            async with open_client() as client:
                page = await browse_item(self.service, self.record, cursor, client, parent_id=folder_id)
        except (ProviderFailure, httpx.HTTPError) as exc:
            raise _error(exc) from None
        items = []
        for row in page["items"]:
            if row["kind"] in {"folder", "page"}:
                items.append(_node(row, directory=True))
            if row["downloadable"] and row["kind"] != "page":
                items.append(_node(row))
        return ConnectorPage(items=items, next_cursor=page["next_cursor"])

    async def stat(self, remote_id: str) -> ConnectorNode | None:
        try:
            async with open_client() as client:
                row = await find_item(self.service, self.record, remote_id, client)
        except (ProviderFailure, httpx.HTTPError) as exc:
            raise _error(exc) from None
        return _node(row) if row and row["downloadable"] else None

    async def read_file(self, remote_id: str, *, max_bytes: int) -> ConnectorFile:
        try:
            async with open_client() as client:
                result = await download_item(self.service, self.record, remote_id, client)
        except (ProviderFailure, httpx.HTTPError) as exc:
            raise _error(exc) from None
        if result.get("truncated"):
            raise ConnectorTooLarge()
        text = result.get("text")
        try:
            content = text.encode("utf-8") if isinstance(text, str) else base64.b64decode(
                result.get("content_base64") or "", validate=True,
            )
        except ValueError:
            raise ConnectorInvalid() from None
        if len(content) > max_bytes:
            raise ConnectorTooLarge()
        suffix = ".md" if result["media_type"] == "text/markdown" else ".txt"
        filename = clean_name(result["filename"])
        if isinstance(text, str) and not filename.lower().endswith((".md", ".markdown", ".txt")):
            filename += suffix
        return ConnectorFile(filename, content, result.get("upstream_revision") or "")


async def resolve_connector(
    service: DeltaRAGService, user: dict[str, Any], tenant_id: str, resource_id: str,
    scope_type: str = "",
) -> ImportableConnector | None:
    user_id = user["user_id"]
    scopes = [SkillScope("workspace", tenant_id)]
    if user["role"] == "admin":
        scopes.append(PLATFORM_SKILLS)
    with tenant_scope(tenant_id):
        if not user.get("sso_workspace_id") and scope_type in {"", "personal"}:
            settings = await load_effective_settings(service, tenant_id, user_id)
            if settings.personal_allowed:
                scopes.append(SkillScope("personal", user_id))
        for scope in scopes:
            if scope_type and scope.type != scope_type:
                continue
            rows = await ConnectorStore(service, scope).list()
            record = next((row for row in rows if row["id"] == resource_id and row["enabled"]), None)
            if record:
                reader = ConfiguredReader(service, record)
                return ImportableConnector(
                    resource_id, reader.provider_id, reader.issuer_label, tenant_id,
                    user_id if scope.type == "personal" else "", reader, scope.type,
                )
    return None
