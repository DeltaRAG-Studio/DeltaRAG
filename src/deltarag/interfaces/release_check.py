"""Cache GitHub release results and fall back to the public latest-release link."""

import asyncio
import re
from time import monotonic
from typing import Any

import httpx

from deltarag import __version__

REPO = "DeltaRAG-Studio/DeltaRAG"
REPO_URL = f"https://github.com/{REPO}"
RELEASES_URL = f"{REPO_URL}/releases"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RAW_CHANGELOG = f"https://raw.githubusercontent.com/{REPO}"
_VERSION = re.compile(r"[vV]?(\d+)\.(\d+)\.(\d+)")


def _result(
    status: str, info: dict[str, Any] | None = None, *, stale: bool = False
) -> dict[str, Any]:
    info = info or {}
    tag = str(info.get("tag_name", ""))
    latest = _VERSION.fullmatch(tag)
    current = _VERSION.match(__version__)
    latest_core = tuple(map(int, latest.groups())) if latest else ()
    current_core = tuple(map(int, current.groups())) if current else ()
    return {
        "status": status,
        "current_version": __version__,
        "latest_version": tag.lstrip("vV") if latest else __version__,
        "has_update": bool(
            latest
            and current
            and (
                latest_core > current_core
                or (latest_core == current_core and current.end() < len(__version__))
            )
        ),
        "repo_url": REPO_URL,
        "release_url": f"{RELEASES_URL}/tag/{tag}" if latest else RELEASES_URL,
        "release_name": str(info.get("name") or tag),
        "release_tag": tag,
        "release_body": str(info.get("body") or "")[:8000],
        "published_at": str(info.get("published_at") or ""),
        "detail": "GitHub releases are temporarily unavailable." if status == "error" else "",
        "stale": stale,
    }


async def _fill_release_notes(client: httpx.AsyncClient, result: dict[str, Any]) -> dict[str, Any]:
    if not result["has_update"] or result["release_body"].strip():
        return result
    tag = result["release_tag"]
    try:
        response = await client.get(f"{RAW_CHANGELOG}/{tag}/CHANGELOG.md")
        response.raise_for_status()
    except httpx.HTTPError:
        return result
    version = re.escape(result["latest_version"])
    heading = re.search(rf"(?m)^##\s+\[?v?{version}(?:\]|(?=\s|$))[^\n]*$", response.text)
    if heading is None:
        return result
    body = re.split(r"(?m)^##\s+", response.text[heading.end():], maxsplit=1)[0]
    return {**result, "release_body": body.strip()[:8000]}


async def _fetch_latest() -> dict[str, Any]:
    async with httpx.AsyncClient(
        timeout=4.0, headers={"User-Agent": f"DeltaRAG/{__version__}"}
    ) as client:
        try:
            response = await client.get(
                LATEST_API, headers={"Accept": "application/vnd.github+json"}
            )
            response.raise_for_status()
            info = response.json()
            if isinstance(info, dict) and _VERSION.fullmatch(str(info.get("tag_name", ""))):
                return await _fill_release_notes(client, _result("ok", info))
        except (httpx.HTTPError, ValueError):
            pass

        response = await client.head(f"{RELEASES_URL}/latest", follow_redirects=False)
        if response.is_redirect:
            url = response.url.join(response.headers.get("location", ""))
            prefix = f"/{REPO}/releases/tag/"
            if url.scheme == "https" and url.host == "github.com" and url.path.startswith(prefix):
                tag = url.path.removeprefix(prefix)
                if _VERSION.fullmatch(tag):
                    return await _fill_release_notes(client, _result("ok", {"tag_name": tag}))
        if response.status_code == 404:
            return _result("no_releases")
        raise ValueError("Latest release link did not return a stable version")


class ReleaseChecker:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._result: dict[str, Any] | None = None
        self._fresh_until = 0.0
        self._last_success: dict[str, Any] | None = None

    async def check(self) -> dict[str, Any]:
        async with self._lock:
            if self._result is not None and monotonic() < self._fresh_until:
                return self._result
            try:
                result = await _fetch_latest()
            except (httpx.HTTPError, ValueError):
                result = (
                    {**self._last_success, "stale": True}
                    if self._last_success is not None
                    else _result("error")
                )
                ttl = 120
            else:
                if (
                    self._last_success
                    and self._last_success["release_tag"] == result["release_tag"]
                    and not result["release_body"]
                ):
                    result = self._last_success
                self._last_success = result
                ttl = 1800
            self._result = result
            self._fresh_until = monotonic() + ttl
            return result
