"""Recheck collection write, connector scope, and workspace closure."""

from __future__ import annotations

from typing import Any

from deltarag.access_moderation import access_state, workspace_state
from deltarag.connectors.access import admit_import, shared_collection
from deltarag.connectors.importing.catalog import ImportableConnector
from deltarag.connectors.importing.configured import resolve_connector
from deltarag.storage.tenant_context import tenant_scope


def account_blocked(user: dict[str, Any] | None) -> bool:
    return user is None or access_state(user) != "active"


def tenant_blocked(tenant: dict[str, Any] | None) -> bool:
    return tenant is None or workspace_state(tenant) != "active"


def same_workspace(user: dict[str, Any], tenant_id: str) -> bool:
    if user.get("role") == "admin":
        return True
    return tenant_id in set(user.get("tenant_ids") or [user.get("tenant_id")])


def session_can_read(user: dict[str, Any], connector: ImportableConnector) -> bool:
    if not same_workspace(user, connector.tenant_id):
        return False
    if connector.scope_type == "platform":
        return user.get("role") == "admin"
    if connector.scope_type == "workspace":
        return True
    return (
        connector.scope_type == "personal" and not user.get("sso_workspace_id")
        and user.get("user_id") == connector.owner_user_id
    )


def can_manage_watch(user: dict[str, Any] | None, watch: dict[str, Any], connector: ImportableConnector | None) -> bool:
    if user is None or account_blocked(user) or not same_workspace(user, str(watch["tenant_id"])):
        return False
    if user.get("sso_workspace_id") and watch.get("scope_type") == "personal":
        return False
    if user.get("role") == "admin" or user.get("user_id") == watch.get("initiator_user_id"):
        return True
    return bool(
        connector and connector.tenant_id == watch["tenant_id"] and user.get("user_id") == connector.owner_user_id
    )


async def background_gate(svc: Any, record: dict[str, Any]) -> str:
    """Return an empty string when the initiator may still import."""
    state = await svc.rbac._load()
    tenant_id = str(record["tenant_id"])
    tenant = next((item for item in state.get("tenants") or [] if item.get("tenant_id") == tenant_id), None)
    if tenant_blocked(tenant):
        return "workspace_closed"
    user = next((item for item in state.get("users") or [] if item.get("user_id") == record.get("initiator_user_id")), None)
    if account_blocked(user):
        return "account_inactive"
    assert user is not None
    if record.get("api_key_id"):
        return "connector_denied"
    connector = await resolve_connector(
        svc, user, tenant_id, str(record["resource_id"]), str(record.get("scope_type") or ""),
    )
    if connector is None or not session_can_read(user, connector):
        return "connector_denied"
    with tenant_scope(tenant_id):
        collection = await svc.storage.get_collection_by_id(str(record["collection_id"]))
    if collection is None or collection.tenant_id != tenant_id:
        return "collection_denied"
    level = svc.rbac.access_level(
        state, user, name=collection.name, tenant_id=collection.tenant_id, created_by=collection.created_by,
    )
    if level != "write":
        return "collection_denied"
    if connector.scope_type == "personal":
        with tenant_scope(tenant_id):
            shared = await shared_collection(svc, collection, user["user_id"])
        try:
            admit_import(scope_type="personal", shared_collection=shared, admin_ack=(
                svc.rbac._effective_role(user, tenant_id) == "admin"
            ))
        except PermissionError:
            return "connector_denied"
    return ""


async def resolve_job_connector(svc: Any, job: dict[str, Any]) -> ImportableConnector | None:
    state = await svc.rbac._load()
    initiator = next(
        (row for row in state["users"] if row["user_id"] == job["initiator_user_id"]), None,
    )
    if not initiator:
        return None
    return await resolve_connector(
        svc, initiator, job["tenant_id"], job["resource_id"], job.get("scope_type", ""),
    )
