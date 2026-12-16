from __future__ import annotations

import ipaddress
import logging
import os
import secrets
from hashlib import sha256
from typing import Any, ClassVar

from fastapi import HTTPException, Request

from deltarag.access_moderation import blocked_http
from deltarag.auth import SESSION_COOKIE_NAME, has_permission
from deltarag.engine.api_keys import SCOPE_PERMISSIONS, account_allows_scope, looks_like_api_key
from deltarag.engine.benchmark import BENCHMARK_TENANT
from deltarag.engine.resource_scopes import tool_scope_denied
from deltarag.engine.service import DeltaRAGService
from deltarag.engine.usage import bind_usage_actor
from deltarag.interfaces.request_tenant import bind_request_tenant
from deltarag.models import (
    CollectionInfo,
)
from deltarag.storage.tenant_context import system_rls_bypass, tenant_scope

logger = logging.getLogger(__name__)


def loopback_owner_enabled(service: DeltaRAGService) -> bool:
    """True only for a loopback `deltarag serve` that opted into the local owner."""
    return os.getenv("DELTARAG_LOOPBACK_OWNER") == "1" and service.cfg.server.is_loopback_bound()


def client_is_loopback(request: Request) -> bool:
    """Use the connection peer. Forwarded headers do not make a remote client local."""
    client = request.client
    if client is None:
        return False
    host = client.host.removeprefix("::ffff:")
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def loopback_owner_request(service: DeltaRAGService, request: Request) -> bool:
    return loopback_owner_enabled(service) and client_is_loopback(request)


def personal_skill_owner(user: dict[str, Any] | None, *, demo: bool = False) -> str:
    if not user or user.get("sso_workspace_id"):
        return ""
    role = user.get("effective_role") or user.get("role")
    # Members already have skills:use. Demo visitors are viewers, so chat still
    # needs their user id to load the personal model they saved in the sandbox.
    if has_permission(role, "skills:use") or (demo and has_permission(role, "chat:use")):
        return user["user_id"]
    return ""


class RequestAccess:
    def __init__(self, service: DeltaRAGService) -> None:
        self.service = service

    async def require_workspace_permission(
        self, request: Request, workspace_id: str | None, permission: str
    ) -> tuple[str, dict[str, Any]]:
        status = await self.service.rbac.get_status(self.extract_session_token(request))
        user = status.get("current_user")
        if user is None:
            raise HTTPException(status_code=401, detail="A signed-in user session is required.")
        self._raise_user_block(status)
        tenant_id = workspace_id or (status.get("active_tenant") or {}).get("tenant_id")
        if not tenant_id or not any(item["tenant_id"] == tenant_id for item in status["tenants"]):
            raise HTTPException(status_code=403, detail="Workspace access denied.")
        role = user["role"]
        if role not in {"admin", "pending"}:
            role = user["tenant_roles"].get(tenant_id, role)
        if not has_permission(role, permission):
            raise HTTPException(status_code=403, detail=f"Insufficient permissions: requires '{permission}'.")
        await self._raise_workspace_block(
            tenant_id, implicit_appeal=not bool(status.get("session_is_demo"))
        )
        if user["role"] == "admin" and tenant_id not in user["tenant_ids"]:
            logger.info("Platform admin %s accessed workspace %s with %s", user["user_id"], tenant_id, permission)
        bind_request_tenant(tenant_id)
        return tenant_id, {**user, "effective_role": role}

    async def require_settings_access(self, request: Request) -> bool:
        """Return whether settings access was granted by platform credentials."""
        return await self._require_platform_access(request, allow_local_setup=True)

    async def require_platform_admin(self, request: Request) -> None:
        await self._require_platform_access(request, allow_local_setup=False)

    async def require_platform_admin_session(self, request: Request) -> dict[str, Any]:
        status = await self.service.rbac.get_status(self.extract_session_token(request))
        if not (user := status.get("current_user")):
            raise HTTPException(status_code=401, detail="A platform administrator session is required.")
        self._raise_user_block(status)
        if user["role"] != "admin" or status.get("session_is_demo"):
            raise HTTPException(status_code=403, detail="Platform admin role required.")
        return status

    def valid_admin_token(self, request: Request) -> bool:
        admin_token = self.service.cfg.server.resolved_admin_token()
        supplied = request.headers.get("X-DeltaRAG-Admin-Token", "").strip()
        auth_header = request.headers.get("Authorization", "")
        bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        candidate = supplied or bearer
        return bool(admin_token and candidate and secrets.compare_digest(candidate.encode(), admin_token.encode()))

    async def _require_platform_access(self, request: Request, *, allow_local_setup: bool) -> bool:
        if self.valid_admin_token(request):
            return True

        status = await self.service.rbac.get_status(self.extract_session_token(request))
        if status["initialized"] and (user := status.get("current_user")):
            self._raise_user_block(status)
            if not has_permission(user["role"], "settings:write"):
                raise HTTPException(status_code=403, detail="Platform admin role required.")
            return True

        # A forwarded client address does not establish administrative trust.
        if status["initialized"] or self.service.cfg.server.resolved_admin_token() or not allow_local_setup:
            raise HTTPException(status_code=401, detail="Platform admin authentication or a valid admin token required.")
        if not self.service.cfg.server.is_loopback_bound():
            raise HTTPException(status_code=403, detail="Register the first platform administrator or configure DELTARAG_ADMIN_TOKEN.")
        return False

    @staticmethod
    def _raise_user_block(status: dict[str, Any]) -> None:
        block = status.get("access_block") or {}
        if block.get("scope") == "user":
            raise blocked_http(block)

    @staticmethod
    def _raise_saved_block(status: dict[str, Any]) -> None:
        block = status.get("access_block")
        if block:
            raise blocked_http(block)

    async def _raise_workspace_block(self, tenant_id: str, *, implicit_appeal: bool) -> None:
        hold = await self.service.rbac.block_for_workspace_id(
            tenant_id, implicit_appeal=implicit_appeal
        )
        if hold:
            raise blocked_http(hold)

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
                        "Authentication required. Register the first platform administrator account "
                        "before using administration endpoints."
                    ),
                )
            return None
        user = status["current_user"]
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        self._raise_user_block(status)
        if not has_permission(user["role"], "users:manage"):
            raise HTTPException(status_code=403, detail="Platform admin role required.")
        return user

    async def authorize_workspace_creation(self, request: Request, plan: str) -> tuple[dict[str, Any] | None, str]:
        """Decide who may create a workspace and which plan is stored.

        Platform administrators can always create one and choose its plan. Any other
        active member can create a team workspace when the platform policy allows it.
        Pending accounts, banned accounts, and demo sessions cannot.
        """
        status = await self.service.rbac.get_status(self.extract_session_token(request))
        if not status["initialized"]:
            if not self.service.cfg.server.is_loopback_bound():
                raise HTTPException(
                    status_code=401,
                    detail=(
                        "Authentication required. Register the first platform administrator account "
                        "before creating a workspace."
                    ),
                )
            return None, plan if plan in {"personal", "team", "enterprise"} else "team"
        user = status.get("current_user")
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        self._raise_user_block(status)
        if status.get("session_is_demo") or user.get("role") == "pending" or user.get("sso_workspace_id"):
            raise HTTPException(status_code=403, detail="This account cannot create a workspace.")
        chosen = plan if plan in {"personal", "team", "enterprise"} else "team"
        if user.get("role") == "admin":
            return user, chosen
        if self.service.cfg.demo.enabled or not status.get("allow_workspace_creation", True):
            raise HTTPException(
                status_code=403,
                detail="Workspace creation is disabled by the platform administrator.",
            )
        return user, "team"

    async def resolve_tenant_context(
        self, request: Request, *, required_permission: str | None = None
    ) -> tuple[bool, str, dict[str, Any] | None, dict[str, Any] | None]:
        """Resolve (rbac_enabled, active_tenant_id, active_tenant, user) & enforce per-workspace role."""
        status = await self.service.rbac.get_status(self.extract_session_token(request))
        if not status["initialized"]:
            # Only a loopback listener supports zero-config workspace access.
            # Existing data can predate the first account, even on read-only routes.
            if not self.service.cfg.server.is_loopback_bound():
                raise HTTPException(
                    status_code=401,
                    detail="Authentication required. Register the first administrator account to access workspace data.",
                )
            bind_request_tenant("default")
            return False, "default", status.get("active_tenant"), None
        user = status.get("current_user")
        if not user and loopback_owner_request(self.service, request):
            bind_request_tenant("default")
            tenant = status.get("active_tenant") or {"tenant_id": "default", "slug": "default"}
            return False, "default", tenant, None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        self._raise_saved_block(status)
        eff_role = user.get("effective_role") or user["role"]
        if eff_role == "pending":
            raise HTTPException(
                status_code=403,
                detail="Account is pending platform administrator approval.",
            )
        if required_permission and not has_permission(eff_role, required_permission):
            raise HTTPException(
                status_code=403,
                detail=f"Insufficient permissions: requires '{required_permission}'.",
            )
        active_tenant = status.get("active_tenant") or {"tenant_id": "default", "slug": "default"}
        bind_request_tenant(str(active_tenant["tenant_id"]))
        bind_usage_actor(str(active_tenant["tenant_id"]), user["user_id"])
        return True, str(active_tenant["tenant_id"]), active_tenant, user

    # Scope -> session permission. A scoped API key needs no mapping: its grant *is* the scope.
    SCOPE_PERMISSIONS: ClassVar[dict[str, str]] = SCOPE_PERMISSIONS

    async def authorize_programmatic(
        self,
        request: Request,
        *,
        scope: str | None,
        collection: str | None = None,
        require_workspace_admin: bool = False,
        allow_new_collection: bool = False,
    ) -> dict[str, Any]:
        """Accept a scoped API key or a signed-in member session for the same tool call.

        API keys are strictly narrower than sessions: the key must carry the scope and
        the requested collection must belong to the key's workspace. Signed-in users go
        through the existing RBAC path, so Studio "try it" and third-party clients share
        one implementation.
        """
        token = self.extract_session_token(request)
        if token and looks_like_api_key(token):
            key = await self.service.authenticate_api_key(token)
            if key is None:
                raise HTTPException(status_code=401, detail="Invalid or revoked API key.")
            hold = await self.service.rbac.block_for_api_key(key)
            if hold:
                raise blocked_http(hold)
            if scope is not None and not self.service.api_key_can(key, scope):
                raise HTTPException(
                    status_code=403,
                    detail=f"This API key lacks the '{scope}' scope.",
                )
            key_actor = None
            if key.get("created_by"):
                key_actor = await self.service.rbac.api_key_actor(key)
                if key_actor is None or (scope and not account_allows_scope(key_actor, scope)):
                    raise HTTPException(status_code=403, detail="The API key owner no longer has the required access.")
            bind_request_tenant(key["tenant_id"])
            if scope and await tool_scope_denied(self.service, key["tenant_id"], scope):
                raise HTTPException(status_code=403, detail="This tool is disabled by workspace policy.")
            if require_workspace_admin:
                raise HTTPException(
                    status_code=403,
                    detail="This operation requires a workspace administrator session, not an API key.",
                )
            if collection is not None:
                owner = await self.lookup_collection_owner(collection)
                if owner is None and not allow_new_collection:
                    raise HTTPException(
                        status_code=404, detail=f"Collection '{collection}' not found."
                    )
                if owner is not None and owner != key["tenant_id"]:
                    raise HTTPException(
                        status_code=403,
                        detail="The API key belongs to a different workspace.",
                    )
                if owner is not None and key_actor is not None:
                    col = await self.service.get_collection(collection)
                    if col is None:
                        raise HTTPException(status_code=404, detail="Knowledge base not found.")
                    level = await self.service.rbac.collection_access_level(
                        key_actor, name=collection, tenant_id=owner, created_by=col.created_by,
                    )
                    writes = SCOPE_PERMISSIONS.get(scope or "") in {"docs:write", "settings:write"}
                    if level is None or (writes and level != "write"):
                        raise HTTPException(status_code=403, detail="The API key owner cannot use this knowledge base.")
            bind_usage_actor(key["tenant_id"], f"api_key:{key['key_id']}")
            return {
                "tenant_id": key["tenant_id"],
                "actor": f"api_key:{key['prefix']}",
                "user": None,
                "key_actor": key_actor,
                "scopes": list(key.get("scopes") or []),
                "api_key_id": key["key_id"],
            }

        permission = self.SCOPE_PERMISSIONS[scope] if scope else "docs:read"
        _, tenant_id, _, user = await self.resolve_tenant_context(
            request, required_permission="docs:read"
        )
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if scope and await tool_scope_denied(self.service, tenant_id, scope):
            raise HTTPException(status_code=403, detail="This tool is disabled by workspace policy.")
        col = await self.service.get_collection(collection) if collection is not None else None
        if collection is not None and col is None and not allow_new_collection:
            raise HTTPException(status_code=404, detail=f"Collection '{collection}' not found.")
        if col is not None:
            collection_tenant = await self.assert_collection_access(
                request, col.name,
                required_permission="docs:write" if scope == "docs:purge" else permission,
            )
            if collection_tenant != tenant_id:
                raise HTTPException(status_code=409, detail="The active workspace changed. Retry the request.")
            if permission == "docs:write":
                permission = "docs:read"  # Collection write grants have already been checked.
        if require_workspace_admin:
            permission = "settings:write"
        if not has_permission(user.get("effective_role") or user["role"], permission):
            raise HTTPException(status_code=403, detail=f"Insufficient permissions: requires '{permission}'.")
        return {
            "tenant_id": tenant_id,
            "actor": f"user:{(user or {}).get('user_id', 'anonymous')}",
            "user": user,
            "key_actor": None,
            "scopes": [],
            "api_key_id": "",
        }

    async def ensure_tenant_starter_collection(self, tenant: dict[str, Any]) -> CollectionInfo:
        with tenant_scope(str(tenant["tenant_id"])):
            return await self._ensure_starter_collection(tenant)

    async def _ensure_starter_collection(self, tenant: dict[str, Any]) -> CollectionInfo:
        tid = str(tenant["tenant_id"])
        if tid == "default":
            col = await self.service.ensure_collection(
                "default", description="Default knowledge base", tenant_id="default"
            )
            await self.service.rbac.assign_collection(col.name, "default")
            return col
        slug = str(tenant.get("slug") or tid).strip("-") or "workspace"
        base_name = f"{slug}-kb"
        owner = await self.lookup_collection_owner(base_name)
        candidate = base_name
        if owner is not None and owner != tid:
            candidate = f"{slug}-{tid[-4:]}-kb"
        col = await self.service.ensure_collection(
            candidate,
            description=f"Default knowledge base for {tenant.get('name', slug)}",
            tenant_id=tid,
        )
        await self.service.rbac.assign_collection(col.name, tid)
        return col

    async def lookup_collection_owner(self, collection_name: str) -> str | None:
        with system_rls_bypass("Collection ownership lookup for RBAC or unique name validation"):
            return await self.service.storage.find_collection_owner(collection_name)

    async def collection_key(
        self, requested: str, tenant_id: str, user: dict[str, Any] | None,
        *, existing_only: bool = False,
    ) -> str:
        """Global storage keys must not expose whether a different workspace chose this label."""
        if not user or user.get("role") == "admin" or (existing_only and len(requested) > 64):
            return requested
        if await self.lookup_collection_owner(requested) == tenant_id:
            # Preserve existing URLs and idempotent requests using a returned canonical name.
            return requested
        # Scope even unused labels: appending a suffix only on collision leaks the same signal.
        # Include the full label in the digest so long names retain their distinguishing tail.
        available = None
        for attempt in range(4):
            digest = sha256(f"{tenant_id}\0{requested}\0{attempt}".encode()).hexdigest()[:16]
            candidate = f"{requested[:46]}--{digest}"
            owner = await self.lookup_collection_owner(candidate)
            if owner == tenant_id:
                return candidate
            if owner is None and available is None:
                available = candidate
        # Earlier collisions may have disappeared since creation. Never resolve a
        # path to an unused slot or allocate a second key for the same label.
        if existing_only:
            return requested
        if available is not None:
            return available
        raise HTTPException(status_code=409, detail="Choose another knowledge base name.")


    async def resolve_collection_path(self, request: Request) -> None:
        """Resolve a member's original label before FastAPI binds the endpoint arguments."""
        name = request.path_params.get("name")
        if not name or not request.scope["route"].path.startswith("/api/v1/collections/"):
            return
        token = self.extract_session_token(request)
        if not token:
            return
        status = await self.service.rbac.get_status(token)
        tenant = status.get("active_tenant")
        if tenant:
            # Keep the endpoint's normal workspace and per-collection checks.
            request.path_params["name"] = await self.collection_key(
                name, str(tenant["tenant_id"]), status.get("current_user"), existing_only=True,
            )

    async def get_collection_owner_tid(self, collection_name: str) -> str:
        return (
            await self.lookup_collection_owner(collection_name)
            or await self.service.rbac.get_collection_owner(collection_name)
        )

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
        owner = await self.get_collection_owner_tid(collection_name)
        if owner == BENCHMARK_TENANT:
            raise HTTPException(status_code=404, detail="Knowledge base not found.")
        if rbac_active:
            if owner != active_tid:
                raise HTTPException(
                    status_code=403,
                    detail=f"Collection '{collection_name}' does not belong to the active workspace.",
                )
            collection = await self.service.get_collection(collection_name)
            if collection is None and required_permission.endswith(":write"):
                await self.resolve_tenant_context(request, required_permission=required_permission)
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

    async def lookup_conversation_owner(self, conversation_id: str) -> str | None:
        with system_rls_bypass("Conversation ownership lookup for RBAC"):
            return await self.service.storage.find_conversation_owner(conversation_id)

    async def assert_conversation_access(
        self, request: Request, conversation_id: str, *, required_permission: str = "chat:use"
    ) -> str:
        rbac_active, active_tid, _, user = await self.resolve_tenant_context(
            request, required_permission=required_permission
        )
        if rbac_active:
            conv = await self.service.storage.get_conversation(conversation_id)
            if conv is None:
                owner = await self.lookup_conversation_owner(conversation_id)
                owner_tid = owner or await self.service.rbac.get_conversation_owner(conversation_id)
            else:
                owner_tid = conv.get("tenant_id", "default")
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
