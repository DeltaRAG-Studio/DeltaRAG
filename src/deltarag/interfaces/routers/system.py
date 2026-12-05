from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from deltarag import __version__
from deltarag.engine.service import DeltaRAGService
from deltarag.models import (
    SystemHealth,
)


def create_router(svc: DeltaRAGService) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/system/health", response_model=SystemHealth)
    async def system_health(probe: bool = Query(default=False)) -> SystemHealth:
        return await svc.health(probe_embedder=probe)

    @router.get("/api/v1/system/infrastructure")
    async def system_infrastructure() -> list[dict[str, Any]]:
        return svc.infrastructure_status()

    @router.get("/api/v1/system/check-update")
    async def system_check_update() -> dict[str, Any]:
        import httpx

        repo_slug = "DeltaRAG-Studio/DeltaRAG"
        repo_url = f"https://github.com/{repo_slug}"
        releases_url = f"{repo_url}/releases"
        api_url = f"https://api.github.com/repos/{repo_slug}/releases/latest"

        def _parse_ver(v: str) -> tuple[int, ...]:
            cleaned = v.strip().lstrip("vV").split("-", 1)[0]
            parts: list[int] = []
            for p in cleaned.split("."):
                try:
                    parts.append(int(p))
                except ValueError:
                    parts.append(0)
            return tuple(parts) or (0,)

        try:
            async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
                resp = await client.get(
                    api_url,
                    headers={
                        "Accept": "application/vnd.github+json",
                        "User-Agent": f"DeltaRAG/{__version__}",
                    },
                )
            if resp.status_code == 404:
                return {
                    "status": "no_releases",
                    "current_version": __version__,
                    "latest_version": __version__,
                    "has_update": False,
                    "repo_url": repo_url,
                    "release_url": releases_url,
                    "release_name": "",
                    "release_tag": "",
                    "release_body": "",
                    "published_at": "",
                    "detail": "No GitHub releases published yet.",
                }
            resp.raise_for_status()
            data = resp.json()
            tag = str(data.get("tag_name") or "").strip()
            latest = tag.lstrip("vV") or __version__
            has_update = _parse_ver(latest) > _parse_ver(__version__)
            return {
                "status": "ok",
                "current_version": __version__,
                "latest_version": latest,
                "has_update": has_update,
                "repo_url": repo_url,
                "release_url": str(data.get("html_url") or releases_url),
                "release_name": str(data.get("name") or tag),
                "release_tag": tag,
                # Release notes are shown in the in-app dialog, so keep a bounded slice.
                "release_body": str(data.get("body") or "")[:8000],
                "published_at": str(data.get("published_at") or ""),
                "detail": "",
            }
        except Exception as exc:
            return {
                "status": "error",
                "current_version": __version__,
                "latest_version": __version__,
                "has_update": False,
                "repo_url": repo_url,
                "release_url": releases_url,
                "release_name": "",
                "release_tag": "",
                "release_body": "",
                "published_at": "",
                "detail": str(exc)[:180],
            }

    return router
