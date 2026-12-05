from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import (
    AdminCreateUserRequest,
    AdminPolicyUpdateRequest,
    AdminUpdateUserRequest,
    CreateTenantRequest,
    UpdateTenantRequest,
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/tenants")
    async def list_tenants(request: Request) -> list[dict[str, Any]]:
        status = await svc.rbac.get_status(access.extract_session_token(request))
        return list(status["tenants"])

    @router.post("/api/v1/tenants")
    async def create_tenant(req: CreateTenantRequest, request: Request) -> dict[str, Any]:
        user = await access.require_admin_user(request)
        try:
            tenant = await svc.rbac.create_tenant(
                name=req.name,
                plan=req.plan,
                owner_user_id=user["user_id"] if user else None,
            )
            await access.ensure_tenant_starter_collection(tenant)
            return tenant
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.patch("/api/v1/tenants/{tenant_id}")
    async def update_tenant(
        tenant_id: str, req: UpdateTenantRequest, request: Request
    ) -> dict[str, Any]:
        await access.require_admin_user(request)
        try:
            return await svc.rbac.update_tenant(
                tenant_id,
                name=req.name,
                plan=req.plan,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/v1/tenants/{tenant_id}")
    async def delete_tenant(tenant_id: str, request: Request) -> dict[str, Any]:
        await access.require_admin_user(request)
        log = logging.getLogger(__name__)
        all_cols = await svc.list_collections()
        tenant_cols = [c for c in all_cols if c.tenant_id == tenant_id and c.name != "default"]
        tenant_convs = await svc.storage.list_conversations(limit=1000, tenant_id=tenant_id)
        try:
            res = await svc.rbac.delete_tenant(tenant_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        col_names = set(res.get("removed_collections") or []) | {c.name for c in tenant_cols}
        for col_name in col_names:
            if col_name != "default":
                try:
                    target_c = next((c for c in tenant_cols if c.name == col_name), None)
                    await svc.delete_collection(col_name)
                    if target_c is not None:
                        await svc.storage.delete_blob_acls_for_resource(
                            "doc_chunk", target_c.collection_id
                        )
                except Exception as exc:
                    log.warning(
                        "Failed deleting collection %s for tenant %s: %s", col_name, tenant_id, exc
                    )
        conv_ids = set(res.get("removed_conversations") or []) | {
            c["conversation_id"] for c in tenant_convs
        }
        for conv_id in conv_ids:
            try:
                await svc.storage.delete_conversation(conv_id)
                await svc.storage.delete_blob_acls_for_resource("chat_attachment", conv_id)
            except Exception as exc:
                log.warning(
                    "Failed deleting conversation %s for tenant %s: %s", conv_id, tenant_id, exc
                )
        return {"deleted": res["deleted"], "name": res["name"]}

    @router.get("/api/v1/admin/users")
    async def admin_list_users(request: Request) -> list[dict[str, Any]]:
        await access.require_admin_user(request)
        return await svc.rbac.list_users()

    @router.post("/api/v1/admin/users")
    async def admin_create_user(req: AdminCreateUserRequest, request: Request) -> dict[str, Any]:
        await access.require_admin_user(request)
        try:
            return await svc.rbac.create_user_admin(
                email=req.email,
                username=req.username,
                password=req.password,
                role=req.role,
                tenant_ids=req.tenant_ids,
                tenant_roles=req.tenant_roles,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.patch("/api/v1/admin/users/{user_id}")
    async def admin_update_user(
        user_id: str, req: AdminUpdateUserRequest, request: Request
    ) -> dict[str, Any]:
        await access.require_admin_user(request)
        try:
            return await svc.rbac.update_user(
                user_id,
                role=req.role,
                is_active=req.is_active,
                tenant_id=req.tenant_id,
                tenant_ids=req.tenant_ids,
                tenant_roles=req.tenant_roles,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/v1/admin/users/{user_id}")
    async def admin_delete_user(user_id: str, request: Request) -> dict[str, Any]:
        actor = await access.require_admin_user(request)
        try:
            return await svc.rbac.delete_user(
                user_id, actor_user_id=actor["user_id"] if actor else None
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.patch("/api/v1/admin/policy")
    async def admin_update_policy(
        req: AdminPolicyUpdateRequest, request: Request
    ) -> dict[str, Any]:
        await access.require_admin_user(request)
        return await svc.rbac.update_policy(
            allow_open_signup=req.allow_open_signup,
            default_signup_role=req.default_signup_role,
            min_password_length=req.min_password_length,
            session_ttl_hours=req.session_ttl_hours,
            allowed_email_domains=req.allowed_email_domains,
            allow_workspace_creation=req.allow_workspace_creation,
        )

    return router
