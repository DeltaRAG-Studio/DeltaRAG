from __future__ import annotations

import secrets
from typing import Any

from fastapi import HTTPException, Request

from deltarag.auth import SESSION_COOKIE_NAME, has_permission
from deltarag.engine.service import DeltaRAGService
from deltarag.models import (
    CollectionInfo,
)


class RequestAccess:
    def __init__(self, service: DeltaRAGService) -> None:
        self.service = service

    async def require_settings_access(self, request: Request) -> None:
        admin_token = self.service.cfg.server.resolved_admin_token()
        supplied = request.headers.get("X-DeltaRAG-Admin-Token", "").strip()
        auth_header = request.headers.get("Authorization", "")
        bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        if admin_token and (supplied or bearer) and secrets.compare_digest(supplied or bearer, admin_token):
            return

        status = await self.service.rbac.get_status(self.extract_session_token(request))
        if status["initialized"] and (user := status.get("current_user")):
            if not has_permission(user["role"], "settings:write"):
                raise HTTPException(status_code=403, detail="Platform admin role required.")
            return

        # A forwarded client address does not establish administrative trust.
        if status["initialized"] or admin_token:
            raise HTTPException(status_code=401, detail="Platform admin authentication or a valid admin token required.")
        if not self.service.cfg.server.is_loopback_bound():
            raise HTTPException(status_code=403, detail="Register the first platform administrator or configure DELTARAG_ADMIN_TOKEN.")

    def extract_session_token(self, request: Request) -> str | None:
        auth_h = request.headers.get("Authorization", "")
        if auth_h.lower().startswith("bearer "):
            return auth_h[7:].strip()
        cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if cookie:
            return cookie.strip()
        return None

    async def require_admin_user(self, request: Request) -> dict[str, Any] | None:
        status = await self.service.rbac.get_status(self.extract_session_token(request))
        if not status["initialized"]:
            # Tenant and user administration must not be reachable anonymously. On a
            # loopback-only deployment this keeps the zero-config experience, but an
            # instance bound to a network interface must not be administered before the
            # first account exists.
            if not self.service.cfg.server.is_loopback_bound():
                raise HTTPException(
                    status_code=401,
                    detail=(
                        "Authentication required. Register the first administrator account "
                        "before using administration endpoints."
                    ),
                )
            return None
        user = status["current_user"]
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if not has_permission(user["role"], "users:manage"):
            raise HTTPException(status_code=403, detail="Admin role required.")
        return user

    async def resolve_tenant_context(
        self, request: Request, *, required_permission: str | None = None
    ) -> tuple[bool, str, dict[str, Any] | None, dict[str, Any] | None]:
        """Resolve (rbac_enabled, active_tenant_id, active_tenant, user) & enforce per-workspace role."""
        status = await self.service.rbac.get_status(self.extract_session_token(request))
        if not status["initialized"]:
            # Before the first account exists there is no RBAC state to enforce. Loopback-only
            # deployments keep the zero-config single-user experience intact. When the server is
            # bound to a network interface, writes are refused until an administrator registers,
            # so a reachable-but-uninitialized instance cannot be written to anonymously.
            if (
                required_permission
                and not required_permission.endswith(":read")
                and not self.service.cfg.server.is_loopback_bound()
            ):
                raise HTTPException(
                    status_code=401,
                    detail=(
                        "Authentication required. Register the first administrator account "
                        "before performing write operations."
                    ),
                )
            return False, "default", status.get("active_tenant"), None
        user = status.get("current_user")
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        eff_role = user.get("effective_role") or user["role"]
        if eff_role == "pending":
            raise HTTPException(
                status_code=403,
                detail="Account is pending administrator approval.",
            )
        if required_permission and not has_permission(eff_role, required_permission):
            raise HTTPException(
                status_code=403,
                detail=f"Insufficient permissions: requires '{required_permission}'.",
            )
        active_tenant = status.get("active_tenant") or {"tenant_id": "default", "slug": "default"}
        return True, str(active_tenant["tenant_id"]), active_tenant, user

    async def ensure_tenant_starter_collection(self, tenant: dict[str, Any]) -> CollectionInfo:
        tid = str(tenant["tenant_id"])
        if tid == "default":
            col = await self.service.ensure_collection(
                "default", description="Default knowledge base", tenant_id="default"
            )
            await self.service.rbac.assign_collection(col.name, "default")
            return col
        slug = str(tenant.get("slug") or tid).strip("-") or "workspace"
        base_name = f"{slug}-kb"
        existing_col = await self.service.get_collection(base_name)
        candidate = base_name
        if existing_col and existing_col.tenant_id != tid:
            candidate = f"{slug}-{tid[-4:]}-kb"
        col = await self.service.ensure_collection(
            candidate,
            description=f"Default knowledge base for {tenant.get('name', slug)}",
            tenant_id=tid,
        )
        await self.service.rbac.assign_collection(col.name, tid)
        return col

    async def get_collection_owner_tid(self, collection_name: str) -> str:
        col = await self.service.get_collection(collection_name)
        if col is not None:
            return col.tenant_id
        return await self.service.rbac.get_collection_owner(collection_name)

    async def assert_collection_access(
        self, request: Request, collection_name: str, *, required_permission: str = "docs:read"
    ) -> str:
        # A per-knowledge-base write grant can let a workspace viewer change files
        # in that library. Renaming or deleting the library still needs the
        # workspace collections:write permission. Before any account exists, keep
        # the original write gate so a network-bound server stays closed.
        status = await self.service.rbac.get_status(self.extract_session_token(request))
        role_permission = required_permission
        if status["initialized"] and required_permission == "docs:write":
            role_permission = "docs:read"
        rbac_active, active_tid, _, user = await self.resolve_tenant_context(
            request, required_permission=role_permission
        )
        if rbac_active:
            owner = await self.get_collection_owner_tid(collection_name)
            if owner != active_tid:
                raise HTTPException(
                    status_code=403,
                    detail=f"Collection '{collection_name}' does not belong to the active workspace.",
                )
            collection = await self.service.get_collection(collection_name)
            if collection is not None and user is not None:
                level = await self.service.rbac.collection_access_level(
                    user,
                    name=collection.name,
                    tenant_id=collection.tenant_id,
                    created_by=collection.created_by,
                )
                needs_write = required_permission.endswith(":write")
                if level is None or (needs_write and level != "write"):
                    raise HTTPException(
                        status_code=403,
                        detail="You do not have permission to use this knowledge base.",
                    )
        return active_tid

    async def assert_conversation_access(
        self, request: Request, conversation_id: str, *, required_permission: str = "chat:use"
    ) -> str:
        rbac_active, active_tid, _, user = await self.resolve_tenant_context(
            request, required_permission=required_permission
        )
        if rbac_active:
            conv = await self.service.storage.get_conversation(conversation_id)
            owner_tid = (
                conv.get("tenant_id", "default")
                if conv is not None
                else await self.service.rbac.get_conversation_owner(conversation_id)
            )
            if owner_tid != active_tid:
                raise HTTPException(
                    status_code=403,
                    detail="Conversation does not belong to the active workspace.",
                )
            if user and (user.get("effective_role") or user["role"]) != "admin":
                creator_uid = (
                    (conv.get("owner_user_id") or "")
                    if conv is not None
                    else (await self.service.rbac.get_conversation_creator_map()).get(
                        conversation_id, ""
                    )
                )
                if creator_uid and creator_uid != user["user_id"]:
                    raise HTTPException(
                        status_code=403,
                        detail="You do not have access to another member's private conversation.",
                    )
        return active_tid
