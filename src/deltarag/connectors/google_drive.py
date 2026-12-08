"""Read-only Google Drive folder listing, binary download, and Workspace export."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import httpx

from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import as_dict, bearer, send_bytes, send_json
from deltarag.connectors.identity import downloaded, listed_item
from deltarag.connectors.paths import clean_cursor, google_download_host

_FILE = re.compile(r"[A-Za-z0-9_-]{10,200}")

API = "https://www.googleapis.com"
HOSTS = {"www.googleapis.com", "oauth2.googleapis.com"}
_FOLDER = "application/vnd.google-apps.folder"
_EXPORT = {
    "application/vnd.google-apps.document": ("text/plain", ".txt"),
    "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
    "application/vnd.google-apps.presentation": ("text/plain", ".txt"),
}


async def _token(secrets: dict[str, str], client: httpx.AsyncClient) -> str:
    if secrets.get("token"):
        return secrets["token"]
    refresh, client_id, client_secret = (
        secrets.get("refresh_token") or "",
        secrets.get("client_id") or "",
        secrets.get("client_secret") or "",
    )
    if not refresh or not client_id or not client_secret:
        raise ProviderFailure("auth")
    payload = await send_json(
        client,
        "POST",
        "https://oauth2.googleapis.com/token",
        hosts={"oauth2.googleapis.com"},
        form={
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": client_id,
            "client_secret": client_secret,
        },
    )
    access = as_dict(payload).get("access_token")
    if not isinstance(access, str) or not access:
        raise ProviderFailure("auth")
    return access


def _entry(row: dict[str, Any]) -> dict[str, object] | None:
    if row.get("shortcutDetails"):
        return None
    mime = str(row.get("mimeType") or "")
    file_id = str(row.get("id") or "")
    if not _FILE.fullmatch(file_id):
        return None
    folder = mime == _FOLDER
    downloadable = folder is False and (
        mime in _EXPORT or not mime.startswith("application/vnd.google-apps.")
    )
    revision = str(row.get("md5Checksum") or row.get("modifiedTime") or "")
    return listed_item(
        item_id=file_id,
        name=str(row.get("name") or file_id),
        kind="folder" if folder else "file",
        mime_type=mime or "application/octet-stream",
        provider="google_drive",
        native=file_id,
        revision=revision,
        downloadable=downloadable,
    )


async def browse(
    record: dict[str, Any],
    secrets: dict[str, str],
    cursor: str,
    client: httpx.AsyncClient,
    *, parent_id: str | None = None,
) -> dict[str, Any]:
    folder = parent_id or record["config"]["folder_id"]
    if not _FILE.fullmatch(folder):
        raise ProviderFailure("validation")
    token = await _token(secrets, client)
    params = {
        "q": f"'{folder}' in parents and trashed = false",
        "pageSize": "100",
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
        "fields": "nextPageToken,files(id,name,mimeType,md5Checksum,modifiedTime,size,shortcutDetails)",
    }
    if cursor:
        params["pageToken"] = cursor
    payload = as_dict(
        await send_json(
            client,
            "GET",
            f"{API}/drive/v3/files",
            headers=bearer(token),
            hosts={"www.googleapis.com"},
            params=params,
        )
    )
    files = payload.get("files") if isinstance(payload.get("files"), list) else []
    items = [item for row in files if isinstance(row, dict) and (item := _entry(row))]
    nxt = payload.get("nextPageToken")
    return {
        "items": items,
        "next_cursor": clean_cursor(nxt) if isinstance(nxt, str) and nxt else None,
    }


async def download(
    record: dict[str, Any],
    secrets: dict[str, str],
    item_id: str,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    del record
    if not _FILE.fullmatch(item_id):
        raise ProviderFailure("validation")
    token = await _token(secrets, client)
    headers = bearer(token)
    meta = as_dict(
        await send_json(
            client,
            "GET",
            f"{API}/drive/v3/files/{item_id}",
            headers=headers,
            hosts={"www.googleapis.com"},
            params={
                "fields": "id,name,mimeType,md5Checksum,modifiedTime,shortcutDetails",
                "supportsAllDrives": "true",
            },
        )
    )
    if meta.get("shortcutDetails"):
        raise ProviderFailure("validation")
    mime = str(meta.get("mimeType") or "")
    revision = str(meta.get("md5Checksum") or meta.get("modifiedTime") or "")
    name = str(meta.get("name") or item_id)
    if mime in _EXPORT:
        export_type, suffix = _EXPORT[mime]
        exported = quote(export_type, safe="")
        data, _media = await send_bytes(
            client,
            f"{API}/drive/v3/files/{item_id}/export?mimeType={exported}&supportsAllDrives=true",
            headers=headers,
            hosts={"www.googleapis.com"},
            redirect_ok=google_download_host,
        )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ProviderFailure("provider") from None
        return downloaded(
            item_id=item_id,
            filename=name if name.endswith(suffix) else name + suffix,
            media_type=export_type,
            data=text.encode(),
            text=text,
            provider="google_drive",
            native=item_id,
            revision=revision,
        )
    if mime.startswith("application/vnd.google-apps."):
        raise ProviderFailure("validation")
    data, media = await send_bytes(
        client,
        f"{API}/drive/v3/files/{item_id}?alt=media&supportsAllDrives=true",
        headers=headers,
        hosts={"www.googleapis.com"},
        redirect_ok=google_download_host,
    )
    try:
        text = data.decode("utf-8") if media.startswith("text/") else None
    except UnicodeDecodeError:
        raise ProviderFailure("provider") from None
    return downloaded(
        item_id=item_id,
        filename=name,
        media_type=media,
        data=data,
        text=text,
        provider="google_drive",
        native=item_id,
        revision=revision,
    )
