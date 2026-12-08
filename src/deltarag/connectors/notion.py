"""Notion page subtree listing and markdown retrieval."""

from __future__ import annotations

from typing import Any

import httpx

from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import as_dict, bearer, send_json
from deltarag.connectors.identity import downloaded, listed_item
from deltarag.connectors.paths import clean_cursor, require_notion_id

HOST = "api.notion.com"


def _headers(secrets: dict[str, str]) -> dict[str, str]:
    headers = bearer(secrets.get("token") or "")
    headers["Notion-Version"] = "2025-09-03"
    return headers


async def browse(
    record: dict[str, Any],
    secrets: dict[str, str],
    cursor: str,
    client: httpx.AsyncClient,
    *, parent_id: str | None = None,
) -> dict[str, Any]:
    page_id = require_notion_id(parent_id or str(record["config"]["root_page_id"]))
    params = {"page_size": "100"}
    if cursor:
        params["start_cursor"] = cursor
    payload = as_dict(
        await send_json(
            client,
            "GET",
            f"https://{HOST}/v1/blocks/{page_id}/children",
            headers=_headers(secrets),
            hosts={HOST},
            params=params,
        )
    )
    rows = payload.get("results") if isinstance(payload.get("results"), list) else []
    items = []
    for row in rows:
        if not isinstance(row, dict) or row.get("type") != "child_page":
            continue
        child = str(row.get("id") or "")
        title = str((row.get("child_page") or {}).get("title") or child)
        items.append(
            listed_item(
                item_id=child,
                name=title,
                kind="page",
                mime_type="text/markdown",
                provider="notion",
                native=child,
                revision=str(row.get("last_edited_time") or ""),
                downloadable=True,
            )
        )
    nxt = payload.get("next_cursor") if payload.get("has_more") else None
    return {"items": items, "next_cursor": clean_cursor(nxt) if isinstance(nxt, str) else None}


async def download(
    record: dict[str, Any],
    secrets: dict[str, str],
    item_id: str,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    del record
    page_id = require_notion_id(item_id)
    payload = as_dict(
        await send_json(
            client,
            "GET",
            f"https://{HOST}/v1/pages/{page_id}/markdown",
            headers=_headers(secrets),
            hosts={HOST},
        )
    )
    text = payload.get("markdown")
    if not isinstance(text, str):
        text = payload.get("text")
    if not isinstance(text, str):
        raise ProviderFailure("provider")
    data = text.encode()
    return downloaded(
        item_id=page_id,
        filename=f"{page_id}.md",
        media_type="text/markdown",
        data=data,
        text=text,
        provider="notion",
        native=page_id,
        revision=page_id,
        truncated=bool(payload.get("truncated")),
    )
