"""Client for a remote MinerU service.

The default address is the official cloud API (https://mineru.net/api/v4).
That API asks for an upload URL, accepts the file with PUT, then returns a
zip that contains full.md. A different base URL is treated as a MinerU API
container and uses POST /file_parse. The cloud token comes from Studio or
MINERU_API_TOKEN and is never written to logs. A container does not need one.
"""

from __future__ import annotations

import io
import os
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from deltarag.config import MINERU_CLOUD_BASE_URL, normalize_mineru_base_url

_OFFICIAL_HOSTS = ("mineru.net", "aliyuncs.com", "openxlab.org.cn")
_POLL_SECONDS = 180.0
_POLL_INTERVAL = 2.0


class MinerURemoteError(RuntimeError):
    """The remote MinerU service did not return Markdown."""


def mineru_api_token() -> str:
    return os.getenv("MINERU_API_TOKEN", "").strip() or os.getenv("DELTARAG_MINERU_API_TOKEN", "").strip()


def uses_cloud_api(base_url: str) -> bool:
    parsed = urlsplit(base_url)
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/")
    return host == "mineru.net" or host.endswith(".mineru.net") or path.endswith("/api/v4")


def parse_remote_markdown(
    file_path: Path,
    base_url: str,
    *,
    token: str = "",
    client: httpx.Client | None = None,
    timeout_seconds: float = _POLL_SECONDS,
) -> str:
    base = normalize_mineru_base_url(base_url or MINERU_CLOUD_BASE_URL)
    owns_client = client is None
    if client is None:
        client = httpx.Client(timeout=60.0, follow_redirects=False, trust_env=False)
    try:
        if uses_cloud_api(base):
            if not token:
                raise MinerURemoteError("MinerU cloud requires an API key.")
            return _parse_cloud(client, file_path, base, token, timeout_seconds)
        return _parse_container(client, file_path, base, token)
    finally:
        if owns_client:
            client.close()


def _host_allowed(url: str, base: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if not host or urlsplit(url).scheme not in {"http", "https"}:
        return False
    if uses_cloud_api(base):
        return any(host == suffix or host.endswith("." + suffix) for suffix in _OFFICIAL_HOSTS)
    return host == (urlsplit(base).hostname or "").lower()


def _cloud_json(response: httpx.Response) -> dict:
    if response.status_code >= 400:
        raise MinerURemoteError(f"MinerU returned HTTP {response.status_code}.")
    try:
        payload = response.json()
    except ValueError as exc:
        raise MinerURemoteError("MinerU returned a non-JSON response.") from exc
    if not isinstance(payload, dict) or payload.get("code") != 0:
        message = str(payload.get("msg") or "") if isinstance(payload, dict) else ""
        raise MinerURemoteError(f"MinerU rejected the request. {message}".strip())
    return payload


def _parse_cloud(
    client: httpx.Client, file_path: Path, base: str, token: str, timeout_seconds: float
) -> str:
    name = file_path.name or "document.pdf"
    response = client.post(
        f"{base}/file-urls/batch",
        json={"files": [{"name": name, "data_id": uuid4().hex}], "model_version": "vlm"},
        headers={"Authorization": f"Bearer {token}"},
    )
    data = _cloud_json(response).get("data")
    if not isinstance(data, dict):
        raise MinerURemoteError("MinerU did not return an upload URL.")
    urls = data.get("file_urls") or []
    batch_id = str(data.get("batch_id") or "")
    upload = str(urls[0]) if urls else ""
    if not batch_id or not _host_allowed(upload, base):
        raise MinerURemoteError("MinerU did not return an upload URL on its own service.")
    uploaded = client.put(upload, content=file_path.read_bytes())
    if uploaded.status_code not in {200, 201}:
        raise MinerURemoteError(f"MinerU upload failed with HTTP {uploaded.status_code}.")
    deadline = time.monotonic() + timeout_seconds
    while True:
        polled = client.get(
            f"{base}/extract-results/batch/{batch_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        row = _first_result(_cloud_json(polled))
        state = str(row.get("state") or "")
        if state == "done":
            archive = str(row.get("full_zip_url") or "")
            if not _host_allowed(archive, base):
                raise MinerURemoteError("MinerU result URL is outside the service.")
            downloaded = client.get(archive)
            if downloaded.status_code >= 400:
                raise MinerURemoteError(
                    f"MinerU result download failed with HTTP {downloaded.status_code}."
                )
            return markdown_from_zip(downloaded.content)
        if state == "failed":
            raise MinerURemoteError(str(row.get("err_msg") or "MinerU parse failed."))
        if time.monotonic() >= deadline:
            raise MinerURemoteError("MinerU parse timed out.")
        time.sleep(_POLL_INTERVAL)


def _first_result(payload: dict) -> dict:
    data = payload.get("data")
    rows = data.get("extract_result") if isinstance(data, dict) else None
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    if isinstance(rows, dict):
        return rows
    return {}


def markdown_from_zip(payload: bytes) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except zipfile.BadZipFile as exc:
        raise MinerURemoteError("MinerU result was not a zip archive.") from exc
    with archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
        chosen = next((name for name in names if name.endswith("full.md")), "")
        if not chosen:
            chosen = next((name for name in names if name.endswith(".md")), "")
        if not chosen:
            raise MinerURemoteError("MinerU result archive has no Markdown.")
        return archive.read(chosen).decode("utf-8")


def _parse_container(client: httpx.Client, file_path: Path, base: str, token: str) -> str:
    url = base if base.endswith("/file_parse") else f"{base}/file_parse"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    filename = file_path.name or "document.pdf"
    response = client.post(
        url,
        files={"files": (filename, file_path.read_bytes(), "application/octet-stream")},
        data={"return_md": "true", "formula_enable": "true", "table_enable": "true"},
        headers=headers,
    )
    if response.status_code >= 400:
        raise MinerURemoteError(f"MinerU container returned HTTP {response.status_code}.")
    try:
        payload = response.json()
    except ValueError as exc:
        raise MinerURemoteError("MinerU container returned a non-JSON response.") from exc
    markdown = _container_markdown(payload)
    if not markdown.strip():
        raise MinerURemoteError("MinerU container returned no Markdown.")
    return markdown


def _container_markdown(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    if isinstance(payload.get("md_content"), str):
        return payload["md_content"]
    results = payload.get("results")
    if not isinstance(results, dict):
        return ""
    for item in results.values():
        if isinstance(item, dict) and isinstance(item.get("md_content"), str):
            return item["md_content"]
    return ""
