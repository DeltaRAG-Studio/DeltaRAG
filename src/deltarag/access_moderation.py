"""Platform moderation for accounts and workspaces.

Disabled and banned are reversible holds. They do not delete users, sessions,
workspaces, or knowledge bases. Appeal email is returned only for an explicit
public contact, or for a single verified platform admin after the caller has
already proved they hold the blocked account.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import HTTPException

AccessStatus = Literal["active", "disabled", "banned"]
_STATUSES = {"active", "disabled", "banned"}
_REASON_LIMIT = 280


class AccessBlocked(PermissionError):
    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__(str(payload.get("message") or "Access blocked"))
        self.payload = payload


def access_state(user: dict[str, Any]) -> AccessStatus:
    raw = str(user.get("access_status") or "").strip().lower()
    if raw in _STATUSES:
        return raw  # type: ignore[return-value]
    return "active" if user.get("is_active", True) else "disabled"


def workspace_state(tenant: dict[str, Any]) -> AccessStatus:
    raw = str(tenant.get("access_status") or "active").strip().lower()
    if raw in _STATUSES:
        return raw  # type: ignore[return-value]
    return "active"


def clean_reason(value: str | None) -> str:
    text = " ".join(str(value or "").split())
    return text[:_REASON_LIMIT]


def public_reason(record: dict[str, Any]) -> str:
    return clean_reason(str(record.get("access_reason") or ""))


def is_active_platform_admin(user: dict[str, Any]) -> bool:
    return user.get("role") == "admin" and access_state(user) == "active"


def other_active_admins(state: dict[str, Any], user_id: str) -> bool:
    return any(
        item.get("user_id") != user_id and is_active_platform_admin(item)
        for item in state.get("users") or []
    )


def apply_user_status(user: dict[str, Any], status: AccessStatus, reason: str = "") -> None:
    user["access_status"] = status
    user["is_active"] = status == "active"
    user["access_reason"] = "" if status == "active" else clean_reason(reason)


def apply_workspace_status(tenant: dict[str, Any], status: AccessStatus, reason: str = "") -> None:
    tenant["access_status"] = status
    tenant["access_reason"] = "" if status == "active" else clean_reason(reason)


def _verified_active_admins(state: dict[str, Any]) -> list[dict[str, Any]]:
    admins: list[dict[str, Any]] = []
    for user in state.get("users") or []:
        email = str(user.get("email") or "").strip().lower()
        if (
            is_active_platform_admin(user)
            and user.get("email_verified", True)
            and "@" in email
        ):
            admins.append(user)
    return admins


def appeal_email(state: dict[str, Any], *, implicit: bool) -> str | None:
    """Public responses only receive an explicitly designated admin address.

    A correct credential or an existing session may also receive the address
    when exactly one verified platform admin exists. Several admins and no
    designation yields nothing, so an arbitrary admin mailbox is never chosen.
    """
    admins = _verified_active_admins(state)
    designated = str(state.get("appeal_contact_user_id") or "")
    if designated:
        match = next((user for user in admins if user.get("user_id") == designated), None)
        if match:
            return str(match.get("email") or "").strip().lower()
    if implicit and len(admins) == 1:
        return str(admins[0].get("email") or "").strip().lower()
    return None


def public_contact_email(state: dict[str, Any]) -> str | None:
    return appeal_email(state, implicit=False)


def _message(scope: str, status: AccessStatus) -> str:
    if scope == "user" and status == "disabled":
        return (
            "This account is disabled. Saved sign-in stays in place, and a platform "
            "admin can turn access back on without deleting data."
        )
    if scope == "user" and status == "banned":
        return (
            "This account is banned. Saved sign-in stays in place, and a platform "
            "admin can lift the ban without deleting data."
        )
    if scope == "workspace" and status == "disabled":
        return (
            "This workspace is disabled. Members, knowledge bases, and history are unchanged."
        )
    return "This workspace is banned. Members, knowledge bases, and history are unchanged."


def _payload(
    *,
    scope: str,
    status: AccessStatus,
    reason: str,
    email: str | None,
    recovery: list[str],
    tenant_id: str,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "code": "access_blocked",
        "scope": scope,
        "status": status,
        "reason": reason,
        "message": _message(scope, status),
    }
    if email:
        body["appeal_email"] = email
    if scope == "workspace":
        body["tenant_id"] = tenant_id
        body["recovery_tenant_ids"] = recovery
    return body


def recoverable_tenant_ids(state: dict[str, Any], user: dict[str, Any], except_id: str) -> list[str]:
    tenants = {item["tenant_id"]: item for item in state.get("tenants") or []}
    if user.get("role") == "admin":
        candidate_ids = list(tenants)
    else:
        candidate_ids = [
            tid
            for tid in (user.get("tenant_ids") or [user.get("tenant_id")])
            if tid in tenants
        ]
    return [
        tid
        for tid in candidate_ids
        if tid != except_id and workspace_state(tenants[tid]) == "active"
    ]


def describe_access(
    state: dict[str, Any],
    user: dict[str, Any] | None,
    tenant: dict[str, Any] | None,
    *,
    implicit_appeal: bool,
) -> dict[str, Any] | None:
    if user is None:
        return None
    user_status = access_state(user)
    if user_status != "active":
        return _payload(
            scope="user",
            status=user_status,
            reason=public_reason(user),
            email=appeal_email(state, implicit=implicit_appeal),
            recovery=[],
            tenant_id="",
        )
    if tenant is None or workspace_state(tenant) == "active":
        return None
    return _payload(
        scope="workspace",
        status=workspace_state(tenant),
        reason=public_reason(tenant),
        email=appeal_email(state, implicit=implicit_appeal),
        recovery=recoverable_tenant_ids(state, user, str(tenant.get("tenant_id") or "")),
        tenant_id=str(tenant.get("tenant_id") or ""),
    )


def workspace_hold(
    state: dict[str, Any], tenant: dict[str, Any] | None, *, implicit_appeal: bool
) -> dict[str, Any] | None:
    if tenant is None or workspace_state(tenant) == "active":
        return None
    return _payload(
        scope="workspace",
        status=workspace_state(tenant),
        reason=public_reason(tenant),
        email=appeal_email(state, implicit=implicit_appeal),
        recovery=[],
        tenant_id=str(tenant.get("tenant_id") or ""),
    )


def api_key_hold(state: dict[str, Any], key: dict[str, Any]) -> dict[str, Any] | None:
    creator = next(
        (
            user
            for user in state.get("users") or []
            if user.get("user_id") == key.get("created_by")
        ),
        None,
    )
    tenants = {item["tenant_id"]: item for item in state.get("tenants") or []}
    owner = tenants.get(key.get("tenant_id"))
    # Machine credentials never receive an undesignated admin mailbox.
    if creator is not None and access_state(creator) != "active":
        return describe_access(state, creator, None, implicit_appeal=False)
    return workspace_hold(state, owner, implicit_appeal=False)


def blocked_http(payload: dict[str, Any]) -> HTTPException:
    return HTTPException(status_code=403, detail=payload)
