from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    CreateCollectionRequest,
    UpdateCollectionRequest,
)
from deltarag.models import (
    CollectionInfo,
    DiffReceipt,
)


async def _with_creators(
    svc: DeltaRAGService, collections: list[CollectionInfo]
) -> list[CollectionInfo]:
    cards = await svc.rbac.list_user_cards()
    by_id = {card["user_id"]: card for card in cards}
    members_by_tenant: dict[str, list[dict[str, Any]]] = {}
    for card in cards:
        tenant_ids = set(card["tenant_ids"])
        if card["role"] == "admin":
            tenant_ids.add("*")
        for tenant_id in tenant_ids:
            members_by_tenant.setdefault(tenant_id, []).append(card)

    def fallback(tenant_id: str) -> dict[str, Any] | None:
        pool = members_by_tenant.get(tenant_id) or members_by_tenant.get("*") or []
        if not pool:
            return None
        return min(pool, key=lambda card: card["created_at"])

    decorated: list[CollectionInfo] = []
    for collection in collections:
        card = by_id.get(collection.created_by) or fallback(collection.tenant_id)
        decorated.append(
            collection.model_copy(
                update={
                    "creator_username": card["username"] if card else "",
                    "creator_avatar_url": card["avatar_url"] if card else "",
                    "creator_avatar_color": card["avatar_color"] if card else "",
                }
            )
        )
    return decorated


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/collections", response_model=list[CollectionInfo])
    async def list_collections(request: Request) -> list[CollectionInfo]:
        rbac_active, active_tid, active_tenant, _ = await access.resolve_tenant_context(
            request, required_permission="docs:read"
        )
        all_cols = await svc.list_collections()
        if not rbac_active:
            return await _with_creators(svc, all_cols)
        scoped = [c for c in all_cols if c.tenant_id == active_tid]
        if not scoped:
            starter = await access.ensure_tenant_starter_collection(
                active_tenant or {"tenant_id": active_tid, "slug": active_tid}
            )
            scoped = [starter]
        return await _with_creators(svc, scoped)

    @router.post("/api/v1/collections", response_model=CollectionInfo)
    async def create_collection(req: CreateCollectionRequest, request: Request) -> CollectionInfo:
        rbac_active, active_tid, _, user = await access.resolve_tenant_context(
            request, required_permission="collections:write"
        )
        existing_col = await svc.get_collection(req.name)
        if existing_col and rbac_active and existing_col.tenant_id != active_tid:
            raise HTTPException(
                status_code=409,
                detail=f"Collection name '{req.name}' is already in use by another workspace.",
            )
        col = await svc.ensure_collection(
            req.name,
            description=req.description,
            tenant_id=active_tid,
            created_by=(user or {}).get("user_id", ""),
        )
        if rbac_active and col.tenant_id != active_tid:
            raise HTTPException(
                status_code=409,
                detail=f"Collection name '{req.name}' is already in use by another workspace.",
            )
        await svc.rbac.assign_collection(col.name, active_tid)
        return (await _with_creators(svc, [col]))[0]

    @router.patch("/api/v1/collections/{name}", response_model=CollectionInfo)
    async def update_collection(
        name: str, req: UpdateCollectionRequest, request: Request
    ) -> CollectionInfo:
        await access.assert_collection_access(
            request, name, required_permission="collections:write"
        )
        if req.name is None and req.description is None:
            raise HTTPException(status_code=400, detail="Nothing to update.")
        if name == "default" and req.name is not None and req.name != name:
            raise HTTPException(status_code=400, detail="Cannot rename the default collection.")
        if req.name is not None and req.name != name:
            clash = await svc.get_collection(req.name)
            if clash is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"Collection name '{req.name}' is already in use.",
                )
        try:
            updated = await svc.update_collection(
                name, new_name=req.name, description=req.description
            )
            return (await _with_creators(svc, [updated]))[0]
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Collection '{name}' not found.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.delete("/api/v1/collections/{name}")
    async def delete_collection(name: str, request: Request) -> dict[str, Any]:
        active_tid = await access.assert_collection_access(
            request, name, required_permission="collections:write"
        )
        if name == "default":
            raise HTTPException(status_code=400, detail="Cannot delete the default collection.")
        all_cols = await svc.list_collections()
        tenant_cols = [c for c in all_cols if c.tenant_id == active_tid]
        if len(tenant_cols) <= 1 and any(c.name == name for c in tenant_cols):
            raise HTTPException(
                status_code=400,
                detail="Cannot delete the last remaining knowledge base in this workspace.",
            )
        target_col = next((c for c in tenant_cols if c.name == name), None)
        purged = await svc.delete_collection(name)
        if target_col is not None:
            await svc.storage.delete_blob_acls_for_resource("doc_chunk", target_col.collection_id)
        await svc.rbac.unassign_collection(name)
        return {"deleted": name, "blobs_purged": purged}

    @router.post("/api/v1/collections/{name}/clear")
    async def clear_collection(name: str, request: Request) -> dict[str, Any]:
        await access.require_admin_user(request)
        active_tid = await access.assert_collection_access(
            request, name, required_permission="collections:write"
        )
        collection = await svc.get_collection(name)
        if collection is None or collection.tenant_id != active_tid:
            raise HTTPException(status_code=404, detail="Knowledge base not found.")
        purged = await svc.clear_collection(collection.collection_id)
        return {"cleared": name, "blobs_purged": purged}

    @router.post("/api/v1/collections/{name}/seed-demo", response_model=list[DiffReceipt])
    async def seed_demo(
        name: str,
        request: Request,
        dataset: str = Query(default="saas_sla"),
    ) -> list[DiffReceipt]:
        await access.assert_collection_access(request, name, required_permission="docs:write")
        try:
            return await svc.seed_demo(name, dataset=dataset)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/collections/{name}/compact")
    async def compact_collection(name: str, request: Request) -> dict[str, Any]:
        await access.assert_collection_access(
            request, name, required_permission="collections:write"
        )
        try:
            return await svc.compact_collection(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/v1/collections/{name}/commits")
    async def recent_commits(
        name: str, request: Request, limit: int = Query(default=20, ge=1, le=100)
    ) -> list[dict[str, Any]]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        return await svc.get_recent_commits(name, limit=limit)

    return router
