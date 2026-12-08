"""Feishu and Lark folder listing, binary files, and docx raw text."""

from __future__ import annotations

import re
from typing import Any

import httpx

from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import as_dict, bearer, send_bytes, send_json
from deltarag.connectors.identity import downloaded, listed_item
from deltarag.connectors.paths import clean_cursor

_HOSTS = {"feishu": "open.feishu.cn", "lark": "open.larksuite.com"}
_TOKEN = re.compile(r"[A-Za-z0-9]{1,200}")


def _host(config: dict[str, Any]) -> str:
    return _HOSTS[str(config.get("region") or "feishu")]


def _check(token: str) -> str:
    if not _TOKEN.fullmatch(token):
        raise ProviderFailure("validation")
    return token


async def _tenant(
    config: dict[str, Any], secrets: dict[str, str], client: httpx.AsyncClient
) -> tuple[str, str]:
    host = _host(config)
    app_id, app_secret = secrets.get("app_id") or "", secrets.get("app_secret") or ""
    if not app_id or not app_secret:
        raise ProviderFailure("auth")
    payload = as_dict(
        await send_json(
            client,
            "POST",
            f"https://{host}/open-apis/auth/v3/tenant_access_token/internal",
            hosts={host},
            json_body={"app_id": app_id, "app_secret": app_secret},
        )
    )
    if payload.get("code") not in (0, None):
        raise ProviderFailure("auth")
    token = payload.get("tenant_access_token")
    if not isinstance(token, str) or not token:
        raise ProviderFailure("auth")
    return host, token


def _entry(row: dict[str, Any]) -> dict[str, object] | None:
    kind = str(row.get("type") or "")
    token = str(row.get("token") or "")
    if kind == "shortcut" or not token:
        return None
    if kind in {"folder", "docx", "file"}:
        downloadable = kind in {"docx", "file"}
        mapped = "folder" if kind == "folder" else "file"
        mime = "text/plain" if kind == "docx" else "application/octet-stream"
        if kind == "folder":
            mime = "inode/directory"
        return listed_item(
            item_id=f"{kind}:{token}",
            name=str(row.get("name") or token),
            kind=mapped,
            mime_type=mime,
            provider="feishu",
            native=f"{kind}:{token}",
            revision=str(row.get("modified_time") or token),
            downloadable=downloadable,
        )
    return None


async def browse(
    record: dict[str, Any],
    secrets: dict[str, str],
    cursor: str,
    client: httpx.AsyncClient,
    *, parent_id: str | None = None,
) -> dict[str, Any]:
    host, token = await _tenant(record["config"], secrets, client)
    token_type, _, folder_token = parent_id.partition(":") if parent_id else ("folder", "", record["config"]["folder_token"])
    if token_type != "folder":
        raise ProviderFailure("validation")
    params = {"folder_token": _check(folder_token), "page_size": "50"}
    if cursor:
        params["page_token"] = cursor
    payload = as_dict(
        await send_json(
            client,
            "GET",
            f"https://{host}/open-apis/drive/v1/files",
            headers=bearer(token),
            hosts={host},
            params=params,
        )
    )
    if payload.get("code") not in (0, None):
        raise ProviderFailure("provider")
    data = as_dict(payload.get("data"))
    rows = data.get("files") if isinstance(data.get("files"), list) else []
    items = [item for row in rows if isinstance(row, dict) and (item := _entry(row))]
    nxt = data.get("next_page_token") if data.get("has_more") else None
    return {"items": items, "next_cursor": clean_cursor(nxt) if isinstance(nxt, str) else None}


async def download(
    record: dict[str, Any],
    secrets: dict[str, str],
    item_id: str,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    kind, _, token = item_id.partition(":")
    token = _check(token)
    if kind not in {"file", "docx"}:
        raise ProviderFailure("validation")
    host, access = await _tenant(record["config"], secrets, client)
    headers = bearer(access)
    if kind == "docx":
        payload = as_dict(
            await send_json(
                client,
                "GET",
                f"https://{host}/open-apis/docx/v1/documents/{token}/raw_content",
                headers=headers,
                hosts={host},
            )
        )
        if payload.get("code") not in (0, None):
            raise ProviderFailure("provider")
        text = as_dict(payload.get("data")).get("content")
        if not isinstance(text, str):
            raise ProviderFailure("provider")
        data = text.encode()
        return downloaded(
            item_id=item_id,
            filename=f"{token}.txt",
            media_type="text/plain",
            data=data,
            text=text,
            provider="feishu",
            native=f"docx:{token}",
            revision=token,
        )
    data, media = await send_bytes(
        client,
        f"https://{host}/open-apis/drive/v1/files/{token}/download",
        headers=headers,
        hosts={host},
        redirect_ok=lambda target: target == host,
    )
    try:
        text = data.decode("utf-8") if media.startswith("text/") else None
    except UnicodeDecodeError:
        raise ProviderFailure("provider") from None
    return downloaded(
        item_id=item_id,
        filename=token,
        media_type=media,
        data=data,
        text=text,
        provider="feishu",
        native=f"file:{token}",
        revision=token,
    )
