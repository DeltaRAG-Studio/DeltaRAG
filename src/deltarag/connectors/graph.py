"""Read-only Microsoft Graph drive children and guarded content downloads."""

from __future__ import annotations

import re
from typing import Any

import httpx

from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import as_dict, bearer, send_bytes, send_json
from deltarag.connectors.identity import downloaded, listed_item
from deltarag.connectors.paths import clean_cursor, sharepoint_download_hosts

GRAPH = "https://graph.microsoft.com"
_ID = re.compile(r"[A-Za-z0-9!._-]{1,200}")


def _id(value: str) -> str:
    if not _ID.fullmatch(value):
        raise ProviderFailure("validation")
    return value


async def _token(config: dict[str, Any], secrets: dict[str, str], client: httpx.AsyncClient) -> str:
    if secrets.get("token"):
        return secrets["token"]
    directory = str(config.get("directory_id") or "")
    client_id, client_secret = secrets.get("client_id") or "", secrets.get("client_secret") or ""
    if not directory or not client_id or not client_secret:
        raise ProviderFailure("auth")
    form = {
        "client_id": client_id,
        "client_secret": client_secret,
        "scope": "https://graph.microsoft.com/.default",
    }
    if secrets.get("refresh_token"):
        form["grant_type"] = "refresh_token"
        form["refresh_token"] = secrets["refresh_token"]
    else:
        form["grant_type"] = "client_credentials"
    payload = await send_json(
        client,
        "POST",
        f"https://login.microsoftonline.com/{directory}/oauth2/v2.0/token",
        hosts={"login.microsoftonline.com"},
        form=form,
    )
    access = as_dict(payload).get("access_token")
    if not isinstance(access, str) or not access:
        raise ProviderFailure("auth")
    return access


def _next(link: object, drive_id: str, item_id: str) -> str | None:
    if not isinstance(link, str) or not link:
        return None
    parsed = httpx.URL(link)
    expected = f"/v1.0/drives/{drive_id}/items/{item_id}/children"
    host = (parsed.host or "").rstrip(".").lower()
    if parsed.scheme != "https" or host != "graph.microsoft.com" or parsed.path != expected:
        raise ProviderFailure("validation")
    return clean_cursor(parsed.params.get("$skiptoken") or "") or None


def _entry(drive_id: str, row: dict[str, Any]) -> dict[str, object] | None:
    item_id = str(row.get("id") or "")
    if not item_id or "remoteItem" in row:
        return None
    folder = isinstance(row.get("folder"), dict)
    kind = "folder" if folder else "file"
    mime = (
        "inode/directory"
        if folder
        else str((row.get("file") or {}).get("mimeType") or "application/octet-stream")
    )
    return listed_item(
        item_id=item_id,
        name=str(row.get("name") or item_id),
        kind=kind,
        mime_type=mime,
        provider="microsoft_graph",
        native=f"{drive_id}/{item_id}",
        revision=str(row.get("eTag") or row.get("cTag") or ""),
        downloadable=not folder,
    )


async def browse(
    record: dict[str, Any],
    secrets: dict[str, str],
    cursor: str,
    client: httpx.AsyncClient,
    *, parent_id: str | None = None,
) -> dict[str, Any]:
    config = record["config"]
    drive_id, item_id = _id(config["drive_id"]), _id(parent_id or config.get("folder_id") or "root")
    params = {"$top": "50", "$select": "id,name,folder,file,eTag,cTag,size,remoteItem"}
    if cursor:
        params["$skiptoken"] = cursor
    payload = as_dict(
        await send_json(
            client,
            "GET",
            f"{GRAPH}/v1.0/drives/{drive_id}/items/{item_id}/children",
            headers=bearer(await _token(config, secrets, client)),
            hosts={"graph.microsoft.com"},
            params=params,
        )
    )
    rows = payload.get("value") if isinstance(payload.get("value"), list) else []
    items = [item for row in rows if isinstance(row, dict) and (item := _entry(drive_id, row))]
    return {"items": items, "next_cursor": _next(payload.get("@odata.nextLink"), drive_id, item_id)}


async def download(
    record: dict[str, Any],
    secrets: dict[str, str],
    item_id: str,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    config = record["config"]
    drive_id, target = _id(config["drive_id"]), _id(item_id)
    allowed = sharepoint_download_hosts(config["account_host"])
    data, media = await send_bytes(
        client,
        f"{GRAPH}/v1.0/drives/{drive_id}/items/{target}/content",
        headers=bearer(await _token(config, secrets, client)),
        hosts={"graph.microsoft.com"},
        redirect_ok=lambda host: host in allowed or (
            config["account_host"] == "api.onedrive.com" and host.endswith(".files.1drv.com")
        ),
    )
    try:
        text = data.decode("utf-8") if media.startswith("text/") else None
    except UnicodeDecodeError:
        raise ProviderFailure("provider") from None
    return downloaded(
        item_id=target,
        filename=target,
        media_type=media,
        data=data,
        text=text,
        provider="microsoft_graph",
        native=f"{drive_id}/{target}",
        revision="",
    )
