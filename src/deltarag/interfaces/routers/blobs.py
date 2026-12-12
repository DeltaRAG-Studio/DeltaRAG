from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from deltarag.auth import has_permission
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.storage.tenant_context import system_rls_bypass


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/blobs/{blob_path:path}")
    async def get_blob(blob_path: str, request: Request) -> Response:
        blob_uri = f"blobs/{blob_path.lstrip('/')}"
        status = await svc.rbac.get_status(access.extract_session_token(request))
        if not status["initialized"] and not svc.cfg.server.is_loopback_bound():
            raise HTTPException(status_code=401, detail="Authentication required.")
        if status["initialized"]:
            user = status.get("current_user")
            if not user:
                raise HTTPException(status_code=401, detail="Authentication required.")
            if status.get("access_block"):
                raise HTTPException(status_code=403, detail=status["access_block"])
            eff_role = user.get("effective_role") or user["role"]
            if eff_role == "pending":
                raise HTTPException(status_code=403, detail="Account pending approval.")
            active_tenant = status.get("active_tenant") or {"tenant_id": "default"}
            active_tid = str(active_tenant["tenant_id"])
            uid = user["user_id"]
            is_platform_admin = user["role"] == "admin"

            # Avatar owners and platform admins may read across workspace boundaries.
            # The ACL checks below still gate every blob read.
            with system_rls_bypass("Authenticated blob ACL lookup"):
                acls = await svc.storage.list_blob_acls(blob_uri)
            authorized = False
            for acl in acls:
                kind = acl["resource_kind"]
                if kind == "avatar" and (
                    is_platform_admin
                    or acl["owner_user_id"] == uid
                    or acl["tenant_id"] == active_tid
                ):
                    authorized = True
                    break
                if kind == "editor_image" and acl["owner_user_id"] != uid:
                    continue
                if kind in {"doc_chunk", "editor_image"} and acl["tenant_id"] == active_tid:
                    collection_id = acl["resource_id"].split(":", 1)[0]
                    with system_rls_bypass("Check collection for blob ACL"):
                        col = await svc.storage.get_collection_by_id(collection_id)
                    if col and col.tenant_id == active_tid and await svc.rbac.collection_access_level(
                        user, name=col.name, tenant_id=col.tenant_id, created_by=col.created_by
                    ) is not None:
                        authorized = True
                        break
                if (
                    kind == "chat_attachment"
                    and acl["tenant_id"] == active_tid
                    and has_permission(eff_role, "chat:use")
                    and (
                        eff_role == "admin"
                        or not acl["owner_user_id"]
                        or acl["owner_user_id"] == uid
                    )
                ):
                    authorized = True
                    break
            if not authorized:
                # Return 404 for unauthorized or nonexistent blobs to prevent existence oracle
                raise HTTPException(status_code=404, detail="Blob not found")

        try:
            data = await asyncio.to_thread(svc.cas.read_bytes, blob_uri)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if data is None:
            raise HTTPException(status_code=404, detail="Blob not found")
        ext = Path(blob_path).suffix.lower()
        media_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".svg": "image/svg+xml",
        }
        headers = (
            {"Content-Security-Policy": "default-src 'none'; sandbox", "X-Content-Type-Options": "nosniff"}
            if ext == ".svg" else None
        )
        return Response(content=data, media_type=media_map.get(ext, "application/octet-stream"), headers=headers)

    return router
