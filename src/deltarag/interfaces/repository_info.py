"""Cached statistics for the repository bound to this distribution."""

import asyncio
import re
from time import monotonic

import httpx

from deltarag.interfaces.release_check import REPO, REPO_URL

_STAR_COUNT = re.compile(r'"stargazerCount"\s*:\s*(\d+)')


async def fetch_stars() -> int | None:
    async with httpx.AsyncClient(timeout=4.0, headers={"User-Agent": "DeltaRAG"}) as client:
        try:
            response = await client.get(f"https://api.github.com/repos/{REPO}")
            response.raise_for_status()
            count = response.json().get("stargazers_count")
            if type(count) is int and count >= 0:
                return count
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
        try:
            response = await client.get(REPO_URL)
            response.raise_for_status()
            match = _STAR_COUNT.search(response.text)
            return int(match[1]) if match else None
        except httpx.HTTPError:
            return None


class RepositoryInfo:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._stars: int | None = None
        self._fresh_until = 0.0

    async def get(self) -> dict[str, str | int | None]:
        async with self._lock:
            if monotonic() >= self._fresh_until:
                stars = await fetch_stars()
                if stars is not None:
                    self._stars = stars
                self._fresh_until = monotonic() + (900 if stars is not None else 60)
            return {"repo_url": REPO_URL, "stars": self._stars}
