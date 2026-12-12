"""Who may configure a connector, and who may later import from it."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

from deltarag.auth import has_permission
from deltarag.connectors.store import ConnectorStore, public_connector
from deltarag.engine.resource_scopes import load_effective_settings
from deltarag.engine.scoped_skills import PLATFORM_SKILLS, ScopeType, SkillScope
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.request_tenant import bind_request_tenant


def admit_import(*, scope_type: str, shared_collection: bool, admin_ack: bool) -> None:
    """Reject personal content entering a shared collection without an admin ack.

    The acknowledgement is not accepted on connector configuration. A later import
    agent may pass admin_ack only after a separate workspace or platform admin confirms it.
    """
    if scope_type == "personal" and shared_collection and admin_ack is not True:
        raise PermissionError(
            "Personal content needs an administrator publish acknowledgement "
            "before it can enter a shared collection."
        )


async def open_scope(
    service: DeltaRAGService,
    access: RequestAccess,
    request: Request,
    scope_type: ScopeType,
    workspace_id: str | None,
    *,
    write: bool,
    browse: bool = False,
) -> tuple[SkillScope, str, dict[str, Any] | None]:
    if scope_type == "platform":
        user = await access.require_admin_user(request)
        status = await service.rbac.get_status(access.extract_session_token(request))
        if user is None or status.get("session_is_demo"):
            raise HTTPException(status_code=401, detail="A platform administrator session is required.")
        return PLATFORM_SKILLS, "", user
    if scope_type == "workspace":
        permission = "settings:write" if write or not browse else "docs:write"
        tenant, user = await access.require_workspace_permission(request, workspace_id, permission)
        return SkillScope("workspace", tenant), tenant, user
    permission = "models:use" if write else "docs:read"
    tenant, user = await access.require_workspace_permission(request, workspace_id, permission)
    if user.get("sso_workspace_id"):
        raise HTTPException(status_code=403, detail="Personal connectors require a DeltaRAG account sign-in.")
    if write and user.get("effective_role") == "viewer":
        raise HTTPException(status_code=403, detail="Viewers have read-only settings access.")
    runtime = await load_effective_settings(service, tenant, user["user_id"])
    if not runtime.personal_allowed:
        raise HTTPException(status_code=403, detail="This workspace disables personal resources.")
    return SkillScope("personal", user["user_id"]), tenant, user


async def shared_collection(service: DeltaRAGService, collection: Any, user_id: str) -> bool:
    detail = await service.rbac.collection_access_detail(
        name=collection.name,
        tenant_id=collection.tenant_id,
        created_by=collection.created_by or "",
    )
    if detail.get("mode") != "custom":
        return True
    return any(
        member.get("user_id") != user_id and member.get("access") in {"read", "write"}
        for member in detail.get("members") or []
    )


async def guard_import_target(
    service: DeltaRAGService,
    access: RequestAccess,
    scope: SkillScope,
    tenant: str,
    user: dict[str, Any] | None,
    collection: str | None,
) -> None:
    if not collection:
        return
    if user is None:
        raise HTTPException(status_code=401, detail="A signed-in user session is required.")
    collection = await access.collection_key(collection, tenant, user, existing_only=True)
    owner = await access.lookup_collection_owner(collection)
    if owner is None:
        raise HTTPException(status_code=404, detail="Knowledge base not found.")
    if scope.type != "platform" and owner != tenant:
        raise HTTPException(
            status_code=403, detail="The knowledge base belongs to a different workspace."
        )
    bind_request_tenant(owner)
    row = await service.get_collection(collection)
    if row is None or row.tenant_id != owner:
        raise HTTPException(status_code=404, detail="Knowledge base not found.")
    level = await service.rbac.collection_access_level(
        user,
        name=row.name,
        tenant_id=row.tenant_id,
        created_by=row.created_by or "",
    )
    if level != "write":
        raise HTTPException(
            status_code=403, detail="You do not have permission to use this knowledge base."
        )
    hold = await service.rbac.block_for_workspace_id(owner, implicit_appeal=False)
    if hold:
        raise HTTPException(status_code=403, detail=hold)
    if scope.type == "personal":
        try:
            admit_import(
                scope_type="personal",
                shared_collection=await shared_collection(service, row, user["user_id"]),
                admin_ack=user.get("effective_role") == "admin",
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc


async def importable_connectors(
    service: DeltaRAGService,
    access: RequestAccess,
    request: Request,
    workspace_id: str,
) -> list[dict[str, Any]]:
    tenant, user = await access.require_workspace_permission(request, workspace_id, "docs:write")
    rows: list[dict[str, Any]] = []
    workspace = ConnectorStore(service, SkillScope("workspace", tenant))
    rows.extend(
        public_connector(item) for item in await workspace.list() if item.get("enabled", True)
    )
    if not user.get("sso_workspace_id"):
        runtime = await load_effective_settings(service, tenant, user["user_id"])
        if runtime.personal_allowed:
            personal = ConnectorStore(service, SkillScope("personal", user["user_id"]))
            rows.extend(
                public_connector(item) for item in await personal.list() if item.get("enabled", True)
            )
    if user.get("role") == "admin" and has_permission(user["role"], "settings:write"):
        platform = ConnectorStore(service, PLATFORM_SKILLS)
        rows.extend(
            public_connector(item) for item in await platform.list() if item.get("enabled", True)
        )
    return rows
