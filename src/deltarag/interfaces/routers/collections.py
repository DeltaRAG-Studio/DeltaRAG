from __future__ import annotations

from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED, OperationalError
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    CollectionAccessRequest,
    CreateCollectionRequest,
    UpdateCollectionRequest,
)
from deltarag.models import (
    CollectionContributor,
    CollectionInfo,
    DiffReceipt,
)
from deltarag.storage.sqlite import SqliteStorage
from deltarag.storage.visualization import CollectionVisualization


async def _with_creators(
    svc: DeltaRAGService,
    collections: list[CollectionInfo],
    user: dict[str, Any] | None,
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

    notes = await svc.rbac.annotate_collections(
        [
            {
                "name": collection.name,
                "tenant_id": collection.tenant_id,
                "created_by": collection.created_by,
            }
            for collection in collections
        ],
        user,
    )
    decorated: list[CollectionInfo] = []
    for collection, note in zip(collections, notes, strict=True):
        card = by_id.get(collection.created_by) or note.get("creator") or fallback(collection.tenant_id)
        decorated.append(
            collection.model_copy(
                update={
                    "creator_username": card["username"] if card else "",
                    "creator_avatar_url": card["avatar_url"] if card else "",
                    "creator_avatar_color": card["avatar_color"] if card else "",
                    "contributors": [CollectionContributor(**item) for item in note["contributors"]],
                    "my_access": note["my_access"] or "write",
                    "access_mode": note["access_mode"],
                    "can_manage_access": bool(note["can_manage_access"]),
                }
            )
        )
    return decorated


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/collections", response_model=list[CollectionInfo])
    async def list_collections(request: Request) -> list[CollectionInfo]:
        rbac_active, active_tid, active_tenant, user = await access.resolve_tenant_context(
            request, required_permission="docs:read"
        )
        all_cols = await svc.list_collections()
        if not rbac_active:
            return await _with_creators(svc, all_cols, None)
        scoped = [c for c in all_cols if c.tenant_id == active_tid]
        if not scoped:
            starter = await access.ensure_tenant_starter_collection(
                active_tenant or {"tenant_id": active_tid, "slug": active_tid}
            )
            scoped = [starter]
        decorated = await _with_creators(svc, scoped, user)
        if user is None or user.get("role") == "admin":
            return decorated
        return [col for col in decorated if col.my_access in {"read", "write"}]

    @router.get("/api/v1/collections/model-options")
    async def collection_model_options(
        request: Request,
    ) -> list[dict[str, Any]]:
        """Available embedding/rerank profiles for knowledge-base binding."""
        await access.resolve_tenant_context(request, required_permission="docs:read")
        return [profile.model_dump(mode="json") for profile in svc.model_binding_options()]

    @router.get("/api/v1/collections/{name}/visualize")
    async def visualize_collection(
        name: str,
        request: Request,
        max_chunks: int = Query(default=400, ge=50, le=1200),
    ) -> CollectionVisualization:
        tenant_id = await access.assert_collection_access(request, name, required_permission="docs:read")
        result = await svc.storage.visualize_collection(name, tenant_id, max_chunks)
        if result is None:
            raise HTTPException(status_code=404, detail="Knowledge base not found.")
        return result

    @router.post("/api/v1/collections", response_model=CollectionInfo)
    async def create_collection(req: CreateCollectionRequest, request: Request) -> CollectionInfo:
        rbac_active, active_tid, _, user = await access.resolve_tenant_context(
            request, required_permission="collections:write"
        )
        target = await access.collection_key(req.name, active_tid, user)
        owner = await access.lookup_collection_owner(target)
        if owner is not None and owner != active_tid:
            raise HTTPException(
                status_code=409,
                detail="This knowledge base name is already in use.",
            )
        try:
            col = await svc.ensure_collection(
                target,
                description=req.description,
                tenant_id=active_tid,
                created_by=(user or {}).get("user_id", ""),
                embedding_profile_id=(req.embedding_profile_id or "").strip(),
                rerank_profile_id=(req.rerank_profile_id or "").strip(),
                embedding_dim=req.embedding_dim,
                requires_vision=req.requires_vision,
                formal_only=req.formal_only,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if rbac_active and col.tenant_id != active_tid:
            raise HTTPException(
                status_code=409,
                detail="This knowledge base name is already in use.",
            )
        if rbac_active and not await svc.rbac.collection_access_level(
            user, name=col.name, tenant_id=col.tenant_id, created_by=col.created_by,
        ):
            raise HTTPException(status_code=403, detail="Knowledge base access denied.")
        await svc.rbac.assign_collection(col.name, active_tid)
        return (await _with_creators(svc, [col], user))[0]

    @router.patch("/api/v1/collections/{name}", response_model=CollectionInfo)
    async def update_collection(
        name: str, req: UpdateCollectionRequest, request: Request
    ) -> CollectionInfo:
        active_tid = await access.assert_collection_access(
            request, name, required_permission="collections:write"
        )
        if (
            req.name is None
            and req.description is None
            and req.embedding_profile_id is None
            and req.rerank_profile_id is None
            and req.embedding_dim is None
            and req.requires_vision is None
        ):
            raise HTTPException(status_code=400, detail="Nothing to update.")
        if name == "default" and req.name is not None and req.name != name:
            raise HTTPException(status_code=400, detail="Cannot rename the default collection.")
        status = await svc.rbac.get_status(access.extract_session_token(request))
        target = req.name
        if target is not None and target != name:
            target = await access.collection_key(target, active_tid, status.get("current_user"))
            if target != name and await access.lookup_collection_owner(target) is not None:
                raise HTTPException(
                    status_code=409,
                    detail="This knowledge base name is already in use.",
                )
        try:
            updated = await svc.update_collection(
                name,
                new_name=target,
                description=req.description,
                embedding_profile_id=req.embedding_profile_id,
                rerank_profile_id=req.rerank_profile_id,
                embedding_dim=req.embedding_dim,
                requires_vision=req.requires_vision,
            )
            return (await _with_creators(svc, [updated], status.get("current_user")))[0]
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
        purged = await svc.delete_collection(name)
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
        reject_in_demo_mode(svc, "Demo dataset ingestion")
        await access.assert_collection_access(request, name, required_permission="docs:write")
        try:
            return await svc.seed_demo(name, dataset=dataset)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/v1/system/index-maintenance")
    async def maintenance_status(request: Request):
        await access.require_platform_admin(request)
        return await svc.index_maintenance()

    @router.post("/api/v1/collections/{name}/compact")
    async def compact_collection(
        name: str, request: Request, reclaim_space: bool = False
    ) -> dict[str, Any]:
        await access.assert_collection_access(
            request, name, required_permission="collections:write"
        )
        if svc.cfg.storage.backend == "postgres":
            await access.require_platform_admin(request)
        if reclaim_space:
            await access.require_platform_admin(request)
            if not isinstance(svc.storage, SqliteStorage):
                raise HTTPException(status_code=400, detail="This option applies to SQLite deployments.")
        try:
            result = await svc.compact_collection(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if reclaim_space and isinstance(svc.storage, SqliteStorage):
            try:
                await svc.storage.reclaim_disk_space()
            except OperationalError as exc:
                if getattr(exc, "sqlite_errorcode", 0) & 255 not in {SQLITE_BUSY, SQLITE_LOCKED}:
                    raise
                raise HTTPException(status_code=409, detail="SQLite is busy. Retry compaction shortly.") from exc
            result["action"] += " + database VACUUM"
        return result

    @router.get("/api/v1/collections/{name}/access")
    async def get_collection_access(name: str, request: Request) -> dict[str, Any]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        collection = await svc.get_collection(name)
        if collection is None:
            raise HTTPException(status_code=404, detail="Knowledge base not found.")
        status = await svc.rbac.get_status(access.extract_session_token(request))
        user = status.get("current_user") or {}
        if not (
            user.get("role") == "admin"
            or (user.get("tenant_roles") or {}).get(collection.tenant_id) == "admin"
            or user.get("user_id") == collection.created_by
        ):
            raise HTTPException(status_code=403, detail="You cannot manage access for this knowledge base.")
        return await svc.rbac.collection_access_detail(
            name=collection.name,
            tenant_id=collection.tenant_id,
            created_by=collection.created_by,
        )

    @router.put("/api/v1/collections/{name}/access")
    async def set_collection_access(
        name: str, req: CollectionAccessRequest, request: Request
    ) -> dict[str, Any]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        collection = await svc.get_collection(name)
        if collection is None:
            raise HTTPException(status_code=404, detail="Knowledge base not found.")
        status = await svc.rbac.get_status(access.extract_session_token(request))
        user = status.get("current_user") or {}
        if not (
            user.get("role") == "admin"
            or (user.get("tenant_roles") or {}).get(collection.tenant_id) == "admin"
            or user.get("user_id") == collection.created_by
        ):
            raise HTTPException(status_code=403, detail="You cannot manage access for this knowledge base.")
        try:
            saved = await svc.rbac.set_collection_access(
                name=collection.name,
                tenant_id=collection.tenant_id,
                mode=req.mode,
                grants=req.grants,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return saved

    @router.get("/api/v1/collections/{name}/commits")
    async def recent_commits(
        name: str, request: Request, limit: int = Query(default=20, ge=1, le=100)
    ) -> list[dict[str, Any]]:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        return await svc.get_recent_commits(name, limit=limit)

    return router
