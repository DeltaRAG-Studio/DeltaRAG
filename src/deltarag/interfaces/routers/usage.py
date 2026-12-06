"""Token usage for the active workspace, aggregated by source, model, user and day."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/usage/summary")
    async def usage_summary(
        request: Request,
        days: int = Query(default=30, ge=1, le=365),
        scope: str = Query(default="me", pattern="^(workspace|me)$"),
        refresh_pricing: bool = Query(default=False),
    ) -> dict[str, Any]:
        ctx = await access.authorize_programmatic(request, scope="usage:read")
        user = ctx.get("user") or {}
        role = (user.get("effective_role") or user.get("role") or "") if user else ""
        # Only administrators see the whole workspace; everyone else is limited to
        # their own footprint, which is what the page defaults to.
        if role != "admin":
            scope = "me"
        user_id = ""
        if scope == "me":
            user_id = user.get("user_id", "") if user else ""
            if not user_id:
                # A scoped key has no personal footprint; report the workspace instead.
                scope = "workspace"
        summary = await svc.usage_summary(
            ctx["tenant_id"],
            days=days,
            user_id=user_id,
            refresh_pricing=refresh_pricing,
        )
        if summary["by_user"]:
            cards = await svc.rbac.list_user_cards()
            names = {card["user_id"]: card["username"] for card in cards}
            if any(row["user_id"].startswith("api_key:") for row in summary["by_user"]):
                names.update({
                    f"api_key:{key['key_id']}": f"{key['name']} ({key['prefix']}…)"
                    for key in await svc.list_api_keys(ctx["tenant_id"])
                })
            for row in summary["by_user"]:
                row["username"] = names.get(row["user_id"], "")
        summary["scope"] = scope
        summary["actor"] = ctx.get("actor", "")
        return summary

    return router
