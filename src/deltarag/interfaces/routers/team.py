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
    InviteRespondRequest,
    JoinLinkCreateRequest,
    JoinLinkRedeemRequest,
    UpdateTenantRequest,
    WorkspaceInviteRequest,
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

    async def _workspace_actor(request: Request, tenant_id: str) -> dict[str, Any]:
        token = access.extract_session_token(request)
        user = await svc.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if user.get("role") != "admin" and (user.get("tenant_roles") or {}).get(tenant_id) != "admin":
            raise HTTPException(status_code=403, detail="Only a workspace administrator can invite members.")
        return user

    async def _with_join_url(request: Request, link: dict[str, Any]) -> dict[str, Any]:
        from deltarag.identity import load_identity

        config = await load_identity(svc.storage)
        origin = (request.headers.get("origin") or "").rstrip("/")
        base = (config.get("public_base_url") or origin or str(request.base_url)).rstrip("/")
        token = str(link.get("token") or "")
        view = dict(link)
        view["url"] = f"{base}/people?join={token}" if token else ""
        return view

    @router.get("/api/v1/tenants/{tenant_id}/invitations")
    async def list_invitations(tenant_id: str, request: Request) -> list[dict[str, Any]]:
        await _workspace_actor(request, tenant_id)
        return await svc.rbac.list_workspace_invites(tenant_id)

    @router.post("/api/v1/tenants/{tenant_id}/invitations")
    async def create_invitation(
        tenant_id: str, req: WorkspaceInviteRequest, request: Request
    ) -> dict[str, Any]:
        actor = await _workspace_actor(request, tenant_id)
        try:
            result = await svc.rbac.create_workspace_invite(
                actor=actor,
                tenant_id=tenant_id,
                email=req.email,
                username=req.username,
                role=req.role,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if result.get("status") == "invited" and result.get("token"):
            from deltarag.interfaces.routers.identity import maybe_send_invite

            status = await svc.rbac.get_status(access.extract_session_token(request))
            workspace = (status.get("active_tenant") or {}).get("name") or tenant_id
            tenants = status.get("tenants") or []
            named = next((t for t in tenants if t.get("tenant_id") == tenant_id), None)
            if named:
                workspace = named.get("name") or workspace
            try:
                result["invite_url"] = await maybe_send_invite(
                    svc,
                    request,
                    email=result["email"],
                    token=result["token"],
                    role=result["role"],
                    workspace=workspace,
                    existing_user=bool(result.get("existing_user")),
                )
            except Exception:
                result["email_sent"] = False
                base = str(request.base_url).rstrip("/")
                path = "/people" if result.get("existing_user") else "/login"
                result["invite_url"] = f"{base}{path}?invite={result['token']}"
            else:
                result["email_sent"] = True
        return result

    @router.delete("/api/v1/tenants/{tenant_id}/invitations/{invite_id}")
    async def revoke_invitation(tenant_id: str, invite_id: str, request: Request) -> dict[str, Any]:
        actor = await _workspace_actor(request, tenant_id)
        try:
            await svc.rbac.revoke_workspace_invite(
                actor=actor, tenant_id=tenant_id, invite_id=invite_id
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"deleted": invite_id}

    @router.get("/api/v1/people/search")
    async def search_people(request: Request, q: str = "") -> list[dict[str, Any]]:
        token = access.extract_session_token(request)
        user = await svc.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            return await svc.rbac.search_public_profiles(actor=user, query=q[:80])
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.get("/api/v1/auth/join-links/preview")
    async def preview_join_link(token: str) -> dict[str, Any]:
        try:
            return await svc.rbac.preview_join_link_token(token)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/people/join-links/redeem")
    async def redeem_join_link(req: JoinLinkRedeemRequest, request: Request) -> dict[str, Any]:
        token = access.extract_session_token(request)
        user = await svc.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            return await svc.rbac.redeem_join_link(actor=user, token=req.token)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/v1/tenants/{tenant_id}/join-links")
    async def list_join_links(tenant_id: str, request: Request) -> list[dict[str, Any]]:
        actor = await _workspace_actor(request, tenant_id)
        try:
            links = await svc.rbac.list_join_links(actor=actor, tenant_id=tenant_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        views = []
        for link in links:
            views.append(await _with_join_url(request, link))
        return views

    @router.post("/api/v1/tenants/{tenant_id}/join-links")
    async def create_join_link(
        tenant_id: str, req: JoinLinkCreateRequest, request: Request
    ) -> dict[str, Any]:
        actor = await _workspace_actor(request, tenant_id)
        try:
            link = await svc.rbac.create_join_link(
                actor=actor,
                tenant_id=tenant_id,
                role=req.role,
                expires_in_days=req.expires_in_days,
                max_uses=req.max_uses,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await _with_join_url(request, link)

    @router.delete("/api/v1/tenants/{tenant_id}/join-links/{link_id}")
    async def delete_join_link(tenant_id: str, link_id: str, request: Request) -> dict[str, str]:
        actor = await _workspace_actor(request, tenant_id)
        try:
            await svc.rbac.delete_join_link(actor=actor, tenant_id=tenant_id, link_id=link_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"deleted": link_id}

    @router.get("/api/v1/people")
    async def people_directory(request: Request) -> dict[str, Any]:
        token = access.extract_session_token(request)
        user = await svc.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        status = await svc.rbac.get_status(token)
        tenant = status.get("active_tenant") or {}
        tenant_id = str(tenant.get("tenant_id") or user.get("tenant_id") or "")
        try:
            return await svc.rbac.workspace_directory(actor=user, tenant_id=tenant_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/people/invitations/{invite_id}/accept")
    async def accept_invitation(invite_id: str, request: Request) -> dict[str, Any]:
        token = access.extract_session_token(request)
        user = await svc.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            return await svc.rbac.respond_invite(actor=user, invite_id=invite_id, accept=True)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/people/invitations/{invite_id}/decline")
    async def decline_invitation(
        invite_id: str, request: Request, req: InviteRespondRequest
    ) -> dict[str, Any]:
        token = access.extract_session_token(request)
        user = await svc.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if req.invite_id != invite_id:
            raise HTTPException(status_code=400, detail="Invitation id does not match.")
        try:
            return await svc.rbac.respond_invite(
                actor=user, invite_id=invite_id, accept=False, reason=req.reason
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/v1/auth/invitations/preview")
    async def preview_invitation(token: str) -> dict[str, Any]:
        try:
            return await svc.rbac.preview_invite(token)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
