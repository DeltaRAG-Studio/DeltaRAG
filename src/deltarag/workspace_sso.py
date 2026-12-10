"""Optional enterprise SSO state, kept in the existing transactional RBAC store.

The tenant, invitation, link and session are checked/updated in one mutation on
both storage backends. None of the state in these maps is part of the public
tenant or user views.
"""

from __future__ import annotations

import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from deltarag.access_moderation import access_state, workspace_state
from deltarag.auth import _token_digest
from deltarag.home_workspace import provision_home_workspace
from deltarag.oauth_terms import required_terms
from deltarag.workspace_oidc import OIDCError

if TYPE_CHECKING:
    from deltarag.auth import RBACManager
    from deltarag.security import SecretBox

Purpose = Literal["test", "bind", "login"]
FLOW_TTL = timedelta(minutes=10)
MAX_PENDING_WORKSPACE = 128


class SSOConflict(OIDCError):
    """An operation's workspace configuration was replaced meanwhile."""


def _enterprise(state: dict, tenant_id: str) -> dict:
    tenant = next((item for item in state["tenants"] if item["tenant_id"] == tenant_id), None)
    if not tenant or tenant.get("plan") != "enterprise" or workspace_state(tenant) != "active":
        raise KeyError("Enterprise SSO is not available for this workspace.")
    return tenant


def _member(user: dict | None, tenant_id: str) -> bool:
    return bool(
        user and access_state(user) == "active" and user.get("role") != "pending"
        and tenant_id in (user.get("tenant_ids") or [user.get("tenant_id")])
    )


def _manage(user: dict, tenant_id: str) -> bool:
    return user.get("role") == "admin" or (user.get("tenant_roles") or {}).get(tenant_id) == "admin"


def _actor(
    rbac: RBACManager, state: dict, tenant_id: str, session: str, *,
    manage: bool = False, fresh: bool = False, allow_scoped: bool = False,
) -> dict:
    user = rbac._session_user(state, session, allow_workspace_sso=allow_scoped)
    record = state["sessions"][_token_digest(session)]
    if (scope := record.get("sso_workspace_id")) and scope != tenant_id:
        raise PermissionError("This enterprise sign-in is limited to its own workspace.")
    if not _member(user, tenant_id) or record.get("is_demo") or required_terms(user):
        raise PermissionError("An active member of this workspace must be signed in.")
    if manage and not _manage(user, tenant_id):
        raise PermissionError("Only a workspace administrator can manage its SSO.")
    if fresh:
        earliest = (datetime.now(UTC) - FLOW_TTL).isoformat()
        if str(record.get("created_at") or "") < earliest:
            raise PermissionError("Sign out and sign in again before linking your enterprise account.")
    return rbac._public_sso_user(user, scope) if scope else user


def _config(state: dict, tenant_id: str) -> dict:
    return (state.get("workspace_sso_configs") or {}).get(tenant_id) or {}


def _changed(config: dict, revision: str) -> None:
    if config.get("revision", "") != revision:
        raise SSOConflict("The SSO configuration changed. Reload and try again.")


def _link_key(tenant_id: str, issuer: str, subject: str) -> str:
    return _token_digest(json.dumps([tenant_id, issuer, subject], separators=(",", ":")))


def _view(state: dict, tenant_id: str, user: dict) -> dict:
    config = _config(state, tenant_id)
    enabled = bool(config.get("enabled"))
    manage = _manage(user, tenant_id)
    linked = any(
        item["tenant_id"] == tenant_id and item["issuer"] == config.get("issuer")
        and item["user_id"] == user["user_id"]
        for item in (state.get("workspace_sso_links") or {}).values()
    )
    return {
        "enabled": enabled,
        "linked": linked,
        "can_manage": manage,
        "issuer": config.get("issuer", "") if manage else "",
        "client_id": config.get("client_id", "") if manage else "",
        "has_secret": bool(config.get("secret")) and manage,
        "revision": config.get("revision", "") if manage else "",
        "tested_at": config.get("tested_at") if manage else None,
    }


def _invite(state: dict, tenant_id: str, digest: str) -> dict:
    now = datetime.now(UTC).isoformat()
    for row in state.get("invitations") or []:
        if (
            row.get("tenant_id") == tenant_id and row.get("token_hash") == digest
            and not row.get("accepted_at") and not row.get("declined_at")
            and str(row.get("expires_at") or "") > now
        ):
            return row
    raise PermissionError("The workspace invitation is unavailable or has expired.")


class WorkspaceSSO:
    def __init__(self, rbac: RBACManager, box: SecretBox) -> None:
        self.rbac = rbac
        self.box = box

    async def view(self, tenant_id: str, session: str) -> dict:
        state = await self.rbac._load()
        _enterprise(state, tenant_id)
        return _view(state, tenant_id, _actor(self.rbac, state, tenant_id, session, allow_scoped=True))

    async def save(
        self, tenant_id: str, session: str, *, revision: str, issuer: str, client_id: str, secret: str,
    ) -> dict:
        # Wrap in JSON so a literal 'enc:v1:' in a customer's value is still encrypted.
        next_revision = secrets.token_urlsafe(18)

        def update(state, commit):
            _enterprise(state, tenant_id)
            user = _actor(self.rbac, state, tenant_id, session, manage=True)
            current = _config(state, tenant_id)
            _changed(current, revision)
            encrypted = self.box.encrypt(json.dumps(secret)) if secret else ""
            if not encrypted and (issuer != current.get("issuer") or client_id != current.get("client_id")):
                raise OIDCError("Enter the client secret for this Issuer URL and Client ID.")
            stored = encrypted or current.get("secret")
            if not stored:
                raise OIDCError("A client secret is required.")
            state.setdefault("workspace_sso_configs", {})[tenant_id] = {
                "revision": next_revision, "issuer": issuer, "client_id": client_id,
                "secret": stored, "enabled": False, "tested_at": None,
            }
            commit()
            return _view(state, tenant_id, user)

        return await self.rbac._mutate(update)

    async def set_enabled(self, tenant_id: str, session: str, *, revision: str, enabled: bool) -> dict:
        next_revision = secrets.token_urlsafe(18)

        def update(state, commit):
            _enterprise(state, tenant_id)
            user = _actor(self.rbac, state, tenant_id, session, manage=True)
            config = _config(state, tenant_id)
            _changed(config, revision)
            if not config or enabled and not config.get("tested_at"):
                raise OIDCError("Complete a successful SSO test before enabling sign-in.")
            if config.get("enabled") != enabled:
                config.update(enabled=enabled, revision=next_revision)
                commit()
            return _view(state, tenant_id, user)

        return await self.rbac._mutate(update)

    async def tenant_for_invite(self, invite_token: str) -> str | None:
        state = await self.rbac._load()
        digest = _token_digest(invite_token)
        invite = next((row for row in state.get("invitations") or [] if row.get("token_hash") == digest), None)
        if not invite:
            return None
        tenant_id = invite["tenant_id"]
        try:
            _enterprise(state, tenant_id)
            _invite(state, tenant_id, digest)
        except (KeyError, PermissionError):
            return None
        return tenant_id if _config(state, tenant_id).get("enabled") else None

    def _flow_config(self, state: dict, flow: dict, session: str) -> dict:
        tenant_id = flow["tenant_id"]
        _enterprise(state, tenant_id)
        config = _config(state, tenant_id)
        if not config:
            raise KeyError("This workspace has no SSO provider.")
        _changed(config, flow["revision"])
        if flow["purpose"] in {"test", "bind"}:
            if not secrets.compare_digest(_token_digest(session), flow["session_digest"]):
                raise PermissionError("The SSO attempt belongs to a different local session.")
            _actor(
                self.rbac, state, tenant_id, session, manage=flow["purpose"] == "test",
                fresh=flow["purpose"] == "bind",
            )
        if flow["purpose"] != "test" and not config.get("enabled"):
            raise PermissionError("Optional SSO sign-in is not enabled for this workspace.")
        if flow["invite_digest"]:
            _invite(state, tenant_id, flow["invite_digest"])
        return config

    async def begin(
        self, tenant_id: str, session: str, *, purpose: Purpose, redirect_uri: str, invite: str = "",
    ) -> tuple[dict, dict, str, str]:
        flow_state = secrets.token_urlsafe(32)
        browser = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        nonce = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        data: dict[str, Any] = {
            "tenant_id": tenant_id, "purpose": purpose, "redirect_uri": redirect_uri,
            "session_digest": _token_digest(session) if purpose != "login" else "",
            "browser_digest": _token_digest(browser),
            "invite_digest": _token_digest(invite) if invite else "",
            "verifier": self.box.encrypt(verifier), "nonce": nonce,
            "expires": (now + FLOW_TTL).isoformat(),
        }

        def update(state, commit):
            flow = {**data, "revision": _config(state, tenant_id).get("revision", "")}
            config = self._flow_config(state, flow, session)
            pending = {
                key: value for key, value in (state.get("workspace_sso_flows") or {}).items()
                if value["expires"] > now.isoformat()
            }
            if sum(value["tenant_id"] == tenant_id for value in pending.values()) >= MAX_PENDING_WORKSPACE:
                raise OIDCError("Too many pending SSO attempts. Try again in a few minutes.")
            pending[_token_digest(flow_state)] = flow
            state["workspace_sso_flows"] = pending
            commit()
            return {**flow, "verifier": verifier}, config

        flow, config = await self.rbac._mutate(update)
        return flow, config, flow_state, browser

    async def take(
        self, state_token: str, browser: str, session: str, redirect_uri: str,
    ) -> tuple[dict, dict]:
        def update(state, commit):
            pending = state.get("workspace_sso_flows") or {}
            digest = _token_digest(state_token)
            flow = pending.get(digest)
            if (
                not flow or not browser or flow["expires"] <= datetime.now(UTC).isoformat()
                or flow["redirect_uri"] != redirect_uri
                or not secrets.compare_digest(_token_digest(browser), flow["browser_digest"])
            ):
                raise PermissionError("This SSO attempt expired or does not belong to this browser.")
            config = self._flow_config(state, flow, session)
            del pending[digest]
            commit()
            return flow, config

        flow, config = await self.rbac._mutate(update)
        return {**flow, "verifier": self.box.decrypt(flow["verifier"])}, config

    async def finish(self, flow: dict, session: str, claims: dict) -> str:
        tenant_id, purpose = flow["tenant_id"], flow["purpose"]
        subject = claims["sub"]
        now = datetime.now(UTC).isoformat()
        invite_digest = flow["invite_digest"]

        def update(state, commit):
            if flow["expires"] <= now:
                raise PermissionError("This SSO attempt expired.")
            config = self._flow_config(state, flow, session)
            if purpose == "test":
                config["tested_at"] = now
                commit()
                return ""
            issuer = config["issuer"]
            link_key = _link_key(tenant_id, issuer, subject)
            links = state.setdefault("workspace_sso_links", {})
            link = links.get(link_key)
            if purpose == "bind":
                user = self.rbac._session_user(state, session)
                if link and link["user_id"] != user["user_id"]:
                    raise PermissionError("That enterprise identity is already linked.")
                if not link and any(
                    record["tenant_id"] == tenant_id and record["issuer"] == issuer
                    and record["user_id"] == user["user_id"] for record in links.values()
                ):
                    raise PermissionError("This account already has a different identity for this issuer.")
                if not link:
                    links[link_key] = {"tenant_id": tenant_id, "issuer": issuer, "user_id": user["user_id"]}
                    commit()
                return ""
            if link:
                if invite_digest:
                    raise PermissionError("This identity is already linked. Use the workspace sign-in link.")
                user = next((item for item in state["users"] if item["user_id"] == link["user_id"]), None)
                if not _member(user, tenant_id):
                    raise PermissionError("This enterprise identity is no longer an active workspace member.")
            else:
                if not invite_digest:
                    raise PermissionError("Use a workspace invitation, or sign in locally and explicitly link your account.")
                invitation = _invite(state, tenant_id, invite_digest)
                raw_email = claims.get("email")
                email = raw_email.strip().lower() if isinstance(raw_email, str) else ""
                if claims.get("email_verified") is not True or not email or email != invitation["email"]:
                    raise PermissionError("The identity provider must verify the email on this invitation.")
                if any(str(item.get("email") or "").lower() == email for item in state["users"]):
                    raise PermissionError("An existing account must accept the invitation and explicitly link its identity.")
                role = "viewer" if invitation.get("role") == "viewer" else "member"
                user = {
                    "user_id": "usr_" + uuid.uuid4().hex[:12], "email": email,
                    "username": email.split("@", 1)[0][:48], "password_hash": "",
                    "role": role, "tenant_id": tenant_id, "tenant_ids": [tenant_id],
                    "tenant_roles": {tenant_id: role}, "avatar_color": "#18181b",
                    "is_active": True, "created_at": now, "email_verified": True,
                    "oauth_links": [], "passkeys": [], "profile_visibility": "private",
                    "oauth_terms_pending": True,
                }
                provision_home_workspace(state, user)
                state["users"].append(user)
                invitation["accepted_at"] = now
                links[link_key] = {"tenant_id": tenant_id, "issuer": issuer, "user_id": user["user_id"]}
            token = self.rbac._issue_session(
                state, user, remember_me=False, workspace_sso=(tenant_id, config["revision"]),
            )
            commit()
            return token

        return await self.rbac._mutate(update)
