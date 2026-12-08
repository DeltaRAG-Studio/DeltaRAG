"""Read-only GitHub documentation trees pinned to a commit."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import bearer, send_json
from deltarag.connectors.identity import downloaded, listed_item
from deltarag.connectors.paths import safe_docs_path

HOST = "api.github.com"
PAGE_SIZE = 100
_DOCS = {".md", ".mdx", ".markdown", ".rst", ".txt", ".adoc", ".asciidoc"}


def _path(config: dict[str, Any], raw: str) -> str:
    try:
        path = safe_docs_path(raw)
    except ValueError:
        raise ProviderFailure("validation") from None
    root = str(config.get("docs_path") or "")
    if root and path != root and not path.startswith(root + "/"):
        raise ProviderFailure("validation")
    if not root and not config.get("allow_repo_root"):
        raise ProviderFailure("validation")
    return path


def _headers(secrets: dict[str, str]) -> dict[str, str]:
    headers = {"User-Agent": "DeltaRAG", "X-GitHub-Api-Version": "2022-11-28"}
    token = secrets.get("token") or ""
    if token:
        headers.update(bearer(token))
    headers["Accept"] = "application/vnd.github+json"
    return headers


def _native(config: dict[str, Any], path: str) -> str:
    return f"{config['owner']}/{config['repo']}@{config['ref']}:{path}"


async def browse(
    record: dict[str, Any],
    secrets: dict[str, str],
    cursor: str,
    client: httpx.AsyncClient,
    *, parent_id: str | None = None,
) -> dict[str, Any]:
    if cursor and not cursor.isdigit():
        raise ProviderFailure("validation")
    config = record["config"]
    path = _path(config, parent_id if parent_id is not None else str(config.get("docs_path") or ""))
    url = f"https://{HOST}/repos/{config['owner']}/{config['repo']}/contents"
    if path:
        url += "/" + quote(path, safe="/")
    payload = await send_json(
        client,
        "GET",
        url,
        headers=_headers(secrets),
        hosts={HOST},
        params={"ref": config["ref"]},
    )
    rows = payload if isinstance(payload, list) else [payload]
    items = []
    for row in rows:
        if not isinstance(row, dict) or row.get("type") in {"symlink", "submodule"}:
            continue
        item_path = str(row.get("path") or "")
        try:
            item_path = _path(config, item_path)
        except ProviderFailure:
            continue
        kind = "folder" if row.get("type") == "dir" else "file"
        if kind == "file" and Path(item_path).suffix.lower() not in _DOCS:
            continue
        items.append(
            listed_item(
                item_id=item_path,
                name=str(row.get("name") or item_path),
                kind=kind,
                mime_type="text/markdown" if kind == "file" else "inode/directory",
                provider="github",
                native=_native(config, item_path),
                revision=str(row.get("sha") or ""),
                downloadable=kind == "file",
            )
        )
    start = int(cursor or "0")
    window = items[start : start + PAGE_SIZE]
    nxt = str(start + PAGE_SIZE) if start + PAGE_SIZE < len(items) else None
    return {"items": window, "next_cursor": nxt}


async def download(
    record: dict[str, Any],
    secrets: dict[str, str],
    item_id: str,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    config = record["config"]
    path = _path(config, item_id)
    if Path(path).suffix.lower() not in _DOCS:
        raise ProviderFailure("validation")
    url = (
        f"https://{HOST}/repos/{config['owner']}/{config['repo']}/contents/{quote(path, safe='/')}"
    )
    payload = await send_json(
        client,
        "GET",
        url,
        headers=_headers(secrets),
        hosts={HOST},
        params={"ref": config["ref"]},
    )
    if not isinstance(payload, dict) or payload.get("type") != "file":
        raise ProviderFailure("validation")
    encoded = "".join(str(payload.get("content") or "").split())
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        raise ProviderFailure("provider") from None
    if len(data) > 1_000_000:
        raise ProviderFailure("validation")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ProviderFailure("provider") from None
    return downloaded(
        item_id=path,
        filename=str(payload.get("name") or path),
        media_type="text/markdown",
        data=data,
        text=text,
        provider="github",
        native=_native(config, path),
        revision=str(payload.get("sha") or ""),
    )
