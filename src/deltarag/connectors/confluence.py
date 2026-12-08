"""Confluence Cloud page subtrees and safe text from the v2 view format."""

from __future__ import annotations

import base64
import re
from typing import Any

import httpx

from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import as_dict, send_json
from deltarag.connectors.identity import downloaded, listed_item
from deltarag.connectors.paths import clean_cursor
from deltarag.connectors.textutil import html_to_markdown

_PAGE = re.compile(r"[0-9]{1,18}")


def _page(value: str) -> str:
    if not _PAGE.fullmatch(value):
        raise ProviderFailure("validation")
    return value


def _headers(config: dict[str, Any], secrets: dict[str, str]) -> tuple[str, dict[str, str]]:
    token = secrets.get("api_token") or ""
    email = str(config.get("email") or "")
    if not token or ":" in email:
        raise ProviderFailure("auth")
    raw = base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
    host = f"{config['site']}.atlassian.net"
    return host, {"Authorization": f"Basic {raw}", "Accept": "application/json"}


def _next(link: object, host: str, page_id: str) -> str | None:
    if not isinstance(link, str) or not link:
        return None
    target = httpx.URL(f"https://{host}{link}" if link.startswith("/") else link)
    expected = f"/wiki/api/v2/pages/{page_id}/direct-children"
    actual = (target.host or "").rstrip(".").lower()
    if target.scheme != "https" or actual != host or target.path != expected:
        raise ProviderFailure("validation")
    token = target.params.get("cursor") or ""
    return clean_cursor(token) if token else None


async def browse(
    record: dict[str, Any],
    secrets: dict[str, str],
    cursor: str,
    client: httpx.AsyncClient,
    *, parent_id: str | None = None,
) -> dict[str, Any]:
    config = record["config"]
    page_id = _page(parent_id or str(config["root_page_id"]))
    host, headers = _headers(config, secrets)
    params = {"limit": "50"}
    if cursor:
        params["cursor"] = cursor
    payload = as_dict(
        await send_json(
            client,
            "GET",
            f"https://{host}/wiki/api/v2/pages/{page_id}/direct-children",
            headers=headers,
            hosts={host},
            params=params,
        )
    )
    rows = payload.get("results") if isinstance(payload.get("results"), list) else []
    items = []
    for row in rows:
        if not isinstance(row, dict) or row.get("type", "page") != "page":
            continue
        child = str(row.get("id") or "")
        if not _PAGE.fullmatch(child):
            continue
        version = row.get("version") if isinstance(row.get("version"), dict) else {}
        items.append(
            listed_item(
                item_id=child,
                name=str(row.get("title") or child),
                kind="page",
                mime_type="text/markdown",
                provider="confluence",
                native=f"{config['site']}:{child}",
                revision=str(version.get("number") or ""),
                downloadable=True,
            )
        )
    link = (
        (payload.get("_links") or {}).get("next")
        if isinstance(payload.get("_links"), dict)
        else None
    )
    return {"items": items, "next_cursor": _next(link, host, page_id)}


async def download(
    record: dict[str, Any],
    secrets: dict[str, str],
    item_id: str,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    config = record["config"]
    page_id = _page(item_id)
    host, headers = _headers(config, secrets)
    payload = as_dict(
        await send_json(
            client,
            "GET",
            f"https://{host}/wiki/api/v2/pages/{page_id}",
            headers=headers,
            hosts={host},
            params={"body-format": "view"},
        )
    )
    body = payload.get("body") if isinstance(payload.get("body"), dict) else {}
    view = body.get("view") if isinstance(body.get("view"), dict) else {}
    html = view.get("value")
    if not isinstance(html, str):
        raise ProviderFailure("provider")
    try:
        text = html_to_markdown(html)
    except ValueError:
        raise ProviderFailure("provider") from None
    version = payload.get("version") if isinstance(payload.get("version"), dict) else {}
    data = text.encode()
    return downloaded(
        item_id=page_id,
        filename=f"{payload.get('title') or page_id}.md",
        media_type="text/markdown",
        data=data,
        text=text,
        provider="confluence",
        native=f"{config['site']}:{page_id}",
        revision=str(version.get("number") or ""),
    )
