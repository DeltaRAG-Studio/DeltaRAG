"""Dispatch browse and download, and iterate pages for a later import worker."""

from __future__ import annotations

from collections import deque
from collections.abc import AsyncIterator
from typing import Any

import httpx

from deltarag.connectors import confluence, feishu, github, google_drive, graph, notion
from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.identity import external_id
from deltarag.connectors.paths import clean_cursor
from deltarag.connectors.store import resolve_secrets
from deltarag.engine.service import DeltaRAGService

ADAPTERS = {
    "github": github,
    "google_drive": google_drive,
    "microsoft_graph": graph,
    "notion": notion,
    "feishu": feishu,
    "confluence": confluence,
}


def _adapter(record: dict[str, Any]) -> Any:
    adapter = ADAPTERS.get(str(record.get("provider") or ""))
    if adapter is None or not record.get("enabled", True):
        raise ProviderFailure("validation")
    return adapter


async def browse_item(
    service: DeltaRAGService,
    record: dict[str, Any],
    cursor: str | None,
    client: httpx.AsyncClient,
    *, parent_id: str | None = None,
) -> dict[str, Any]:
    if parent_id:
        parent = await find_item(service, record, parent_id, client)
        if parent is None or parent["kind"] not in {"folder", "page"}:
            raise ProviderFailure("validation")
    return await _browse(service, record, cursor, client, parent_id=parent_id)


async def _browse(
    service: DeltaRAGService, record: dict[str, Any], cursor: str | None,
    client: httpx.AsyncClient, *, parent_id: str | None,
) -> dict[str, Any]:
    page = await _adapter(record).browse(
        record, resolve_secrets(service, record), clean_cursor(cursor), client, parent_id=parent_id,
    )
    items = page.get("items") if isinstance(page, dict) else None
    if not isinstance(items, list):
        raise ProviderFailure("provider")
    nxt = page.get("next_cursor")
    cleaned = clean_cursor(str(nxt)) if isinstance(nxt, str) and nxt else None
    return {"items": items, "next_cursor": cleaned}


async def find_item(
    service: DeltaRAGService, record: dict[str, Any], item_id: str, client: httpx.AsyncClient,
) -> dict[str, Any] | None:
    """Prove membership by walking only children returned below the configured root."""
    if not item_id or len(item_id) > 500 or "://" in item_id or any(ord(ch) < 32 for ch in item_id):
        raise ProviderFailure("validation")
    pending: deque[tuple[str | None, str | None, int]] = deque([(None, None, 0)])
    visited: set[tuple[str | None, str | None]] = set()
    while pending and len(visited) < 128:
        parent, cursor, depth = pending.popleft()
        if (parent, cursor) in visited:
            continue
        visited.add((parent, cursor))
        page = await _browse(service, record, cursor, client, parent_id=parent)
        for row in page["items"]:
            if row["item_id"] == item_id:
                return row
            if depth < 6 and row["kind"] in {"folder", "page"}:
                pending.append((row["item_id"], None, depth + 1))
        if page["next_cursor"]:
            pending.appendleft((parent, page["next_cursor"], depth))
    return None


async def download_item(
    service: DeltaRAGService,
    record: dict[str, Any],
    item_id: str,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    listed = await find_item(service, record, item_id, client)
    if not listed or not listed["downloadable"]:
        raise ProviderFailure("missing")
    payload = await _adapter(record).download(
        record, resolve_secrets(service, record), item_id, client
    )
    if not isinstance(payload, dict) or "source_identity" not in payload:
        raise ProviderFailure("provider")
    payload["filename"] = payload["filename"] if payload["filename"] != item_id else listed["name"]
    payload["upstream_revision"] = payload.get("upstream_revision") or listed.get("upstream_revision") or ""
    payload["external_id"] = external_id(
        str(record.get("scope_type") or ""),
        str(record.get("scope_id") or ""),
        str(record.get("id") or ""),
        str(payload["source_identity"]),
    )
    return payload


async def fetch_items(
    service: DeltaRAGService,
    record: dict[str, Any],
    *,
    client: httpx.AsyncClient,
    max_pages: int = 20,
) -> AsyncIterator[dict[str, Any]]:
    """Yield listed items, following provider cursors, for DeltaRAGService.enqueue_file_ingest."""
    if not 1 <= max_pages <= 20:
        max_pages = 20
    cursor = ""
    seen: set[str] = set()
    for _ in range(max_pages):
        if cursor in seen:
            break
        seen.add(cursor)
        page = await browse_item(service, record, cursor or None, client)
        for item in page["items"]:
            if isinstance(item, dict):
                yield item
        nxt = page.get("next_cursor") or ""
        if not nxt:
            break
        cursor = str(nxt)
