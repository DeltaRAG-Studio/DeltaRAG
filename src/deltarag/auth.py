from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from deltarag.access_moderation import (
    AccessBlocked,
    access_state,
    api_key_hold,
    apply_user_status,
    apply_workspace_status,
    describe_access,
    is_active_platform_admin,
    public_contact_email,
    public_reason,
    workspace_hold,
    workspace_state,
)
from deltarag.access_moderation import other_active_admins as _other_active_admins
from deltarag.home_workspace import provision_home_workspace
from deltarag.oauth_terms import required_terms
from deltarag.storage.rbac_state import RbacStateStore

if TYPE_CHECKING:
    from deltarag.storage.base import StorageBackend

T = TypeVar("T")


RoleType = Literal["admin", "member", "viewer", "pending"]

RBAC_PERMISSIONS: dict[str, set[str]] = {
    "admin": {
        "settings:write",
        "api_keys:manage",
        "skills:manage",
        "models:manage",
        "mcp:manage",
        "skills:use",
        "models:use",
        "mcp:use",
        "users:manage",
        "tenants:manage",
        "collections:write",
        "docs:write",
        "docs:read",
        "chat:use",
    },
    "member": {
        "skills:use",
        "models:use",
        "mcp:use",
        "collections:write",
        "docs:write",
        "docs:read",
        "chat:use",
    },
    "viewer": {
        "docs:read",
        "chat:use",
    },
    "pending": set(),
}

_AVATAR_PALETTE = [
    "#18181b",
    "#0f766e",
    "#1d4ed8",
    "#6d28d9",
    "#be123c",
    "#b45309",
]

RBAC_STATE_KEY = "rbac_multitenant_state"
SESSION_COOKIE_NAME = "deltarag_session"
DEMO_SESSION_PREFIX = "demo."


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt.encode("ascii"),
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt$16384$8$1${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n_s, r_s, p_s, salt, digest_hex = stored.split("$", 5)
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt.encode("ascii"),
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=32,
        )
        return hmac.compare_digest(dk.hex(), digest_hex)
    except Exception:
        return False


def _token_digest(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def has_permission(role: str, permission: str) -> bool:
    return permission in RBAC_PERMISSIONS.get(role, set())


class RBACManager:
    """Multi-tenant RBAC manager (OpenWebUI role model + WeKnora tenant workspace isolation).

    Backed by StorageBackend settings KV so it works identically across SQLite and PostgreSQL
    without breaking existing single-user databases.
    """

    def __init__(
        self, storage: StorageBackend, *, session_ttl_hours: int = 168,
        allow_open_signup: bool = True,
    ) -> None:
        self.storage = storage
        self.session_ttl_hours = session_ttl_hours
        self._signup_default = allow_open_signup
        self._lock = asyncio.Lock()
        self._state_store = RbacStateStore(storage, RBAC_STATE_KEY, self._empty_state, self._lock)

    def _empty_state(self) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()
        return {
            "tenants": [
                {
                    "tenant_id": "default",
                    "name": "Default Workspace",
                    "slug": "default",
                    "plan": "personal",
                    "created_at": now,
                }
            ],
            "users": [],
            "sessions": {},
            "allow_open_signup": self._signup_default,
            "default_signup_role": "member",
            "min_password_length": 6,
            "session_ttl_hours": self.session_ttl_hours,
            "allowed_email_domains": [],
            "allow_workspace_creation": True,
            "collection_tenants": {"default": "default"},
            "conversation_tenants": {},
            "conversation_owners": {},
        }

    async def _load(self) -> dict[str, Any]:
        state, _ = await self._state_store.load()
        return state

    async def _mutate(self, update: Callable[[dict[str, Any], Callable[[], None]], T]) -> T:
        return await self._state_store.mutate(update)

    async def backfill_home_workspaces(self) -> None:
        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            workspaces = {tenant["tenant_id"]: tenant for tenant in state["tenants"]}
            for user in state["users"]:
                if user["user_id"].startswith("usr_demo_"):
                    continue
                home = workspaces.get(user.get("home_tenant_id"))
                if home and home.get("owner_user_id") == user["user_id"]:
                    continue
                provision_home_workspace(state, user)
                commit()

        await self._mutate(update)

    @staticmethod
    def _effective_role(u: dict[str, Any], tenant_id: str | None = None) -> str:
        global_role = str(u.get("role", "member"))
        if global_role in {"admin", "pending"}:
            return global_role
        tid = tenant_id or u.get("tenant_id")
        t_roles = u.get("tenant_roles") or {}
        override = t_roles.get(tid) if tid else None
        if override in RBAC_PERMISSIONS and override != "pending":
            return str(override)
        return global_role

    @classmethod
    def _public_user(cls, u: dict[str, Any], active_tenant_id: str | None = None) -> dict[str, Any]:
        eff_tid = active_tenant_id or u["tenant_id"]
        eff_role = cls._effective_role(u, eff_tid)
        return {
            "user_id": u["user_id"],
            "email": u["email"],
            "username": u["username"],
            "role": u["role"],
            "effective_role": eff_role,
            "tenant_id": eff_tid,
            "home_tenant_id": u.get("home_tenant_id"),
            "tenant_ids": list(u.get("tenant_ids") or [u["tenant_id"]]),
            "tenant_roles": dict(u.get("tenant_roles") or {}),
            "avatar_color": u.get("avatar_color", "#18181b"),
            "avatar_url": u.get("avatar_url") or "",
            "bio": u.get("bio") or "",
            "title": u.get("title") or "",
            "is_active": access_state(u) == "active",
            "access_status": access_state(u),
            "access_reason": public_reason(u) if access_state(u) != "active" else "",
            "permissions": sorted(RBAC_PERMISSIONS.get(eff_role, set())),
            "created_at": u.get("created_at", ""),
            "email_verified": bool(u.get("email_verified", True)),
            "terms_version": u.get("terms_version", ""),
            "terms_accepted_at": u.get("terms_accepted_at", ""),
            "required_terms_version": required_terms(u),
            "oauth_accounts": [
                {
                    "provider": link.get("provider"),
                    "email": link.get("email") or "",
                    "linked_at": link.get("linked_at") or "",
                }
                for link in (u.get("oauth_links") or [])
                if isinstance(link, dict)
            ],
            "passkeys": [
                {
                    "credential_id": item.get("credential_id"),
                    "name": item.get("name") or "Passkey",
                    "created_at": item.get("created_at") or "",
                }
                for item in (u.get("passkeys") or [])
                if isinstance(item, dict) and item.get("credential_id")
            ],
            "profile_visibility": "public" if u.get("profile_visibility") == "public" else "private",
            "people_enabled": u.get("people_enabled") is not False,
        }

    @staticmethod
    def _sso_workspace_current(
        state: dict[str, Any], session: dict[str, Any], user: dict[str, Any],
        tenant: dict[str, Any] | None,
    ) -> bool:
        scope = session["sso_workspace_id"]
        config = (state.get("workspace_sso_configs") or {}).get(scope) or {}
        return bool(
            tenant and tenant["tenant_id"] == scope and tenant.get("plan") == "enterprise"
            and workspace_state(tenant) == "active" and access_state(user) == "active"
            and user.get("role") != "pending"
            and scope in (user.get("tenant_ids") or [user.get("tenant_id")])
            and config.get("enabled") and config.get("revision")
            and config["revision"] == session.get("sso_revision")
        )

    @classmethod
    def _public_sso_user(cls, user: dict[str, Any], scope: str) -> dict[str, Any]:
        role = "viewer" if cls._effective_role(user, scope) == "viewer" else "member"
        scoped = {
            **user, "role": role, "tenant_ids": [scope], "tenant_roles": {scope: role},
            "home_tenant_id": None, "oauth_links": [], "passkeys": [], "people_enabled": False,
        }
        return {**cls._public_user(scoped, active_tenant_id=scope), "sso_workspace_id": scope}

    async def get_status(self, raw_token: str | None = None) -> dict[str, Any]:
        state = await self._load()
        initialized = len(state["users"]) > 0
        user_view = None
        access_block = None
        session_is_demo = False
        active_tenant = state["tenants"][0] if (state["tenants"] and not initialized) else None
        tenants_by_id = {t["tenant_id"]: t for t in state["tenants"]}

        if raw_token:
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token))
            if sess and sess.get("expires_at", "") > datetime.now(UTC).isoformat():
                u = next((x for x in state["users"] if x["user_id"] == sess["user_id"]), None)
                if u:
                    sso_scope = sess.get("sso_workspace_id")
                    if sso_scope:
                        allowed_tids = [sso_scope] if self._sso_workspace_current(
                            state, sess, u, tenants_by_id.get(sso_scope),
                        ) else []
                    else:
                        allowed_tids = (
                            list(tenants_by_id.keys())
                            if u.get("role") == "admin"
                            else [
                                t for t in (u.get("tenant_ids") or [u.get("tenant_id")])
                                if t in tenants_by_id
                            ]
                        )
                    if allowed_tids:
                        sess_tid = sess.get("tenant_id") or u.get("tenant_id")
                        eff_tid = sess_tid if sess_tid in allowed_tids else allowed_tids[0]
                        active_tenant = tenants_by_id[eff_tid]
                        user_view = (
                            self._public_sso_user(u, sso_scope) if sso_scope
                            else self._public_user(u, active_tenant_id=eff_tid)
                        )
                        session_is_demo = bool(sess.get("is_demo"))
                        access_block = describe_access(
                            state,
                            u,
                            active_tenant,
                            implicit_appeal=not session_is_demo,
                        )

        col_map = dict(state.get("collection_tenants") or {})
        col_map.setdefault("default", "default")
        users_all = state.get("users") or []

        def _enrich_tenant(t: dict[str, Any]) -> dict[str, Any]:
            tid = t["tenant_id"]
            member_count = sum(
                1
                for u in users_all
                if tid in (u.get("tenant_ids") or [u.get("tenant_id")])
            )
            collection_count = sum(1 for owner_tid in col_map.values() if owner_tid == tid)
            state_name = workspace_state(t)
            return {
                **t,
                "member_count": member_count,
                "collection_count": max(1 if tid == "default" else 0, collection_count),
                "access_status": state_name,
                "access_reason": public_reason(t) if state_name != "active" else "",
            }

        if initialized and user_view is None:
            enriched_tenants = []
            enriched_active = None
        else:
            enriched_tenants = [
                _enrich_tenant(t)
                for t in state["tenants"]
                if (
                    user_view is None
                    or user_view["role"] == "admin"
                    or t["tenant_id"] in user_view["tenant_ids"]
                )
            ]
            enriched_active = _enrich_tenant(active_tenant) if active_tenant else None

        return {
            "initialized": initialized,
            "total_users": len(state["users"]),
            "total_tenants": len(state["tenants"]),
            "allow_open_signup": bool(state.get("allow_open_signup", self._signup_default)),
            "default_signup_role": state.get("default_signup_role", "member"),
            "min_password_length": int(state.get("min_password_length", 6)),
            "session_ttl_hours": int(state.get("session_ttl_hours", self.session_ttl_hours)),
            "allowed_email_domains": list(state.get("allowed_email_domains") or []),
            "allow_workspace_creation": bool(state.get("allow_workspace_creation", True))
            and not bool(user_view and user_view.get("sso_workspace_id")),
            "current_user": user_view,
            "active_tenant": enriched_active,
            "tenants": enriched_tenants,
            "platform_contact_email": public_contact_email(state),
            "access_block": access_block if user_view else None,
            "session_is_demo": session_is_demo if user_view else False,
            "appeal_contact_user_id": (
                str(state.get("appeal_contact_user_id") or "")
                if user_view and user_view.get("role") == "admin"
                else ""
            ),
        }

    async def resolve_session(self, raw_token: str | None) -> dict[str, Any] | None:
        """Return an authorized principal.

        ``get_status`` may still describe a held session so the appeal screen can
        render. Identity, passkey, and IM callers must not treat that view as
        authorization. Platform management reads ``get_status`` directly and
        stays available to an active platform admin whose workspace is held.
        A workspace-issued SSO session is not a platform or personal identity.
        """
        if not raw_token:
            return None
        status = await self.get_status(raw_token)
        user = status.get("current_user")
        if not user or status.get("access_block") or user.get("required_terms_version") or user.get("sso_workspace_id"):
            return None
        return user

    async def register(
        self,
        *,
        email: str,
        username: str,
        password: str,
        tenant_name: str = "",
        email_verified: bool = True,
        allow_unverified_login: bool = False,
        invite_token: str = "",
        join_token: str = "",
        terms_version: str = "",
    ) -> tuple[dict[str, Any], str]:
        clean_email = email.strip().lower()
        clean_user = username.strip()
        if not clean_email or "@" not in clean_email:
            raise ValueError("Please provide a valid email address.")
        if len(clean_user) < 2:
            raise ValueError("Username must be at least 2 characters.")
        if len(password) < 6:
            raise ValueError("Password must be at least 6 characters.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> tuple[dict[str, Any], str]:
            if any(u["email"] == clean_email for u in state["users"]):
                raise ValueError("An account with this email already exists.")

            is_first_user = len(state["users"]) == 0
            min_pw = max(6, int(state.get("min_password_length", 6)))
            if len(password) < min_pw:
                raise ValueError(f"Password must be at least {min_pw} characters.")

            invited = self._consume_invite(state, invite_token, clean_email) if invite_token else None
            if invite_token and invited is None:
                raise ValueError("This invitation is invalid, expired, or was issued for a different email.")
            joined = self._take_join_link(state, join_token) if (join_token and invited is None) else None
            if join_token and invited is None and joined is None:
                raise ValueError("This invite link is invalid, expired, or has been used up.")

            if (
                not is_first_user
                and invited is None
                and joined is None
                and not state.get("allow_open_signup", self._signup_default)
            ):
                raise PermissionError("Open signup is disabled by the platform administrator.")

            allowed_domains = [
                str(d).strip().lower().lstrip("@")
                for d in (state.get("allowed_email_domains") or [])
                if str(d).strip()
            ]
            if not is_first_user and invited is None and joined is None and allowed_domains:
                domain = clean_email.split("@", 1)[-1]
                if domain not in allowed_domains:
                    raise PermissionError(
                        f"Registration is restricted to allowed domains: {', '.join(allowed_domains)}"
                    )

            now = datetime.now(UTC)
            now_iso = now.isoformat()
            ttl_hours = max(1, int(state.get("session_ttl_hours", self.session_ttl_hours)))

            tenant_roles: dict[str, str] = {}
            if is_first_user:
                role: RoleType = "admin"
                tenant_id = "default"
            elif invited is not None:
                inv_role = invited.get("role") if invited.get("role") in RBAC_PERMISSIONS else "member"
                role = "member" if inv_role == "admin" else inv_role
                tenant_id = str(invited["tenant_id"])
                tenant_roles = {tenant_id: str(inv_role)}
            elif joined is not None:
                inv_role = joined.get("role") if joined.get("role") in {"member", "viewer"} else "member"
                role = inv_role
                tenant_id = str(joined["tenant_id"])
                tenant_roles = {tenant_id: str(inv_role)}
            else:
                signup_role = state.get("default_signup_role", "member")
                role = signup_role if signup_role in {"member", "viewer", "pending"} else "member"
                tenant_id = ""

            if not is_first_user and tenant_id:
                chosen_tenant = next(
                    (item for item in state["tenants"] if item["tenant_id"] == tenant_id), None
                )
                if chosen_tenant is None or workspace_state(chosen_tenant) != "active":
                    raise PermissionError("This workspace is not accepting new members.")

            user_id = f"usr_{uuid.uuid4().hex[:12]}"
            user_rec = {
                "user_id": user_id,
                "email": clean_email,
                "username": clean_user[:48],
                "password_hash": hash_password(password),
                "role": role,
                "tenant_id": tenant_id,
                "tenant_ids": [tenant_id],
                "avatar_color": _AVATAR_PALETTE[len(state["users"]) % len(_AVATAR_PALETTE)],
                "is_active": True,
                "created_at": now_iso,
                # Only the addressed invitation was matched to clean_email.
                # A general join link grants membership, never mailbox ownership.
                "email_verified": is_first_user or invited is not None or (joined is None and email_verified),
                "oauth_links": [],
                "passkeys": [],
                "tenant_roles": tenant_roles,
                "profile_visibility": "private",
                "terms_version": terms_version.strip()[:40],
                "terms_accepted_at": now_iso if terms_version.strip() else "",
            }
            provision_home_workspace(state, user_rec, name=tenant_name, use_default=is_first_user)
            tenant_id = user_rec["tenant_id"]
            state["users"].append(user_rec)
            from deltarag.workspace_sso import local_sign_in_allowed

            local_sign_in_allowed(state, user_rec)

            raw_token = ""
            if allow_unverified_login and not user_rec["email_verified"]:
                user_rec["allow_unverified_login"] = True
            if user_rec["email_verified"] or allow_unverified_login:
                raw_token = secrets.token_urlsafe(32)
                state.setdefault("sessions", {})[_token_digest(raw_token)] = {
                    "user_id": user_id,
                    "tenant_id": tenant_id,
                    "created_at": now_iso,
                    "expires_at": (now + timedelta(hours=ttl_hours)).isoformat(),
                }
            commit()
            return self._public_user(user_rec, active_tenant_id=tenant_id), raw_token

        return await self._mutate(update)

    async def login(
        self, *, email: str, password: str, remember_me: bool = True
    ) -> tuple[dict[str, Any], str]:
        clean_email = email.strip().lower()

        def update(state: dict[str, Any], commit: Callable[[], None]) -> tuple[dict[str, Any], str]:
            user_rec = next((u for u in state["users"] if u["email"] == clean_email), None)
            stored_hash = user_rec.get("password_hash", "") if user_rec else ""
            if not user_rec or not stored_hash or not verify_password(password, stored_hash):
                raise ValueError("Invalid email or password.")
            if (
                access_state(user_rec) == "active"
                and not user_rec.get("email_verified", True)
                and not user_rec.get("allow_unverified_login", False)
            ):
                raise PermissionError("Verify your email before signing in.")
            from deltarag.workspace_sso import local_sign_in_allowed

            local_sign_in_allowed(state, user_rec)

            now = datetime.now(UTC)
            base_ttl = max(1, int(state.get("session_ttl_hours", self.session_ttl_hours)))
            ttl_hours = base_ttl if remember_me else min(24, base_ttl)
            raw_token = secrets.token_urlsafe(32)
            state.setdefault("sessions", {})[_token_digest(raw_token)] = {
                "user_id": user_rec["user_id"],
                "tenant_id": user_rec["tenant_id"],
                "created_at": now.isoformat(),
                "auth_method": "password",
                "expires_at": (now + timedelta(hours=ttl_hours)).isoformat(),
            }
            commit()
            return self._public_user(user_rec), raw_token

        return await self._mutate(update)

    async def logout(self, raw_token: str | None) -> None:
        if not raw_token:
            return

        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            sessions = state.get("sessions") or {}
            if sessions.pop(_token_digest(raw_token), None) is not None:
                commit()

        await self._mutate(update)

    async def ensure_demo_accounts(
        self,
        *,
        workspace_name: str = "DeltaRAG Live Demo",
        viewer_email: str = "demo@deltarag.local",
        viewer_name: str = "Demo Visitor",
    ) -> dict[str, Any]:
        """Idempotently initialize RBAC for online demo mode with a locked admin and viewer."""
        clean_email = viewer_email.strip().lower()
        clean_name = viewer_name.strip()[:48] or "Demo Visitor"

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            now_iso = datetime.now(UTC).isoformat()

            if state["tenants"]:
                default_tenant = next(
                    (t for t in state["tenants"] if t["tenant_id"] == "default"),
                    state["tenants"][0],
                )
                default_tenant["name"] = workspace_name.strip()[:60] or "DeltaRAG Live Demo"

            state["allow_open_signup"] = False
            state["default_signup_role"] = "viewer"
            state["allow_workspace_creation"] = False

            if not any(u.get("role") == "admin" for u in state["users"]):
                state["users"].append(
                    {
                        "user_id": "usr_demo_admin",
                        "email": "admin@deltarag.local",
                        "username": "Demo Admin",
                        "password_hash": hash_password(secrets.token_urlsafe(48)),
                        "role": "admin",
                        "tenant_id": "default",
                        "tenant_ids": ["default"],
                        "tenant_roles": {},
                        "avatar_color": "#18181b",
                        "is_active": True,
                        "created_at": now_iso,
                        "email_verified": True,
                        "oauth_links": [],
                        "passkeys": [],
                        "profile_visibility": "private",
                        "people_enabled": False,
                    }
                )

            viewer = next((u for u in state["users"] if u["email"] == clean_email), None)
            if viewer is None:
                viewer = {
                    "user_id": "usr_demo_viewer",
                    "email": clean_email,
                    "username": clean_name,
                    "password_hash": hash_password(secrets.token_urlsafe(48)),
                    "role": "viewer",
                    "tenant_id": "default",
                    "tenant_ids": ["default"],
                    "tenant_roles": {"default": "viewer"},
                    "avatar_color": "#0f766e",
                    "bio": "Read-only public sandbox visitor",
                    "title": "Live Demo",
                    "is_active": True,
                    "created_at": now_iso,
                    "email_verified": True,
                    "oauth_links": [],
                    "passkeys": [],
                    "profile_visibility": "private",
                    "people_enabled": False,
                }
                state["users"].append(viewer)
            else:
                viewer["role"] = "viewer"
                viewer["tenant_id"] = "default"
                viewer["tenant_ids"] = ["default"]
                viewer["tenant_roles"] = {"default": "viewer"}
                if viewer.get("access_status") not in {"disabled", "banned"}:
                    viewer["is_active"] = True
                    viewer["access_status"] = "active"
                viewer["email_verified"] = True
                viewer["people_enabled"] = False

            commit()
            return self._public_user(viewer, active_tenant_id="default")

        return await self._mutate(update)

    async def revoke_demo_sessions(self) -> None:
        """Invalidate viewer sessions left in a former standalone demo database."""
        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            sessions = state.get("sessions") or {}
            retained = {digest: session for digest, session in sessions.items() if not session.get("is_demo")}
            if len(retained) != len(sessions):
                state["sessions"] = retained
                commit()

        await self._mutate(update)

    async def issue_demo_session(
        self,
        viewer_email: str = "demo@deltarag.local",
        *,
        ttl_hours: int = 24,
        max_active_sessions: int = 500,
    ) -> tuple[dict[str, Any], str]:
        """Issue a bounded viewer session token for one-click online demo entry."""
        clean_email = viewer_email.strip().lower()

        def update(state: dict[str, Any], commit: Callable[[], None]) -> tuple[dict[str, Any], str]:
            viewer = next((u for u in state["users"] if u["email"] == clean_email), None)
            if viewer is None:
                raise ValueError("Demo viewer account is not initialized.")
            default_tenant = next(
                (item for item in state["tenants"] if item["tenant_id"] == "default"),
                state["tenants"][0] if state["tenants"] else None,
            )
            blocked = describe_access(state, viewer, default_tenant, implicit_appeal=False)
            if blocked:
                raise AccessBlocked(blocked)

            now = datetime.now(UTC)
            now_iso = now.isoformat()
            sessions = {
                digest: sess
                for digest, sess in (state.get("sessions") or {}).items()
                if sess.get("expires_at", "") > now_iso
            }

            demo_digests = [
                (digest, sess.get("created_at", ""))
                for digest, sess in sessions.items()
                if sess.get("user_id") == viewer["user_id"]
            ]
            if len(demo_digests) >= max_active_sessions:
                demo_digests.sort(key=lambda pair: pair[1])
                excess = len(demo_digests) - max_active_sessions + 1
                for digest, _ in demo_digests[:excess]:
                    sessions.pop(digest, None)

            raw_token = DEMO_SESSION_PREFIX + secrets.token_urlsafe(32)
            sessions[_token_digest(raw_token)] = {
                "user_id": viewer["user_id"],
                "tenant_id": "default",
                "created_at": now_iso,
                "expires_at": (now + timedelta(hours=max(1, ttl_hours))).isoformat(),
                "is_demo": True,
            }
            state["sessions"] = sessions
            commit()
            return self._public_user(viewer, active_tenant_id="default"), raw_token

        return await self._mutate(update)

    async def workspace_exists(self, workspace_id: str) -> bool:
        state = await self._load()
        return any(tenant["tenant_id"] == workspace_id for tenant in state["tenants"])

    async def create_tenant(
        self, *, name: str, plan: str = "team", owner_user_id: str | None = None
    ) -> dict[str, Any]:
        clean = name.strip()
        if len(clean) < 2:
            raise ValueError("Tenant workspace name must be at least 2 characters.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            now_iso = datetime.now(UTC).isoformat()
            slug = (
                re.sub(r"[^a-z0-9-]+", "-", clean.lower()).strip("-")
                or f"ws-{uuid.uuid4().hex[:6]}"
            )
            tenant = {
                "tenant_id": f"tn_{uuid.uuid4().hex[:10]}",
                "name": clean[:60],
                "slug": slug[:40],
                "plan": plan if plan in {"personal", "team", "enterprise"} else "team",
                "created_at": now_iso,
            }
            state["tenants"].append(tenant)
            if owner_user_id:
                for u in state["users"]:
                    if u["user_id"] == owner_user_id:
                        tids = list(u.get("tenant_ids") or [u["tenant_id"]])
                        if tenant["tenant_id"] not in tids:
                            tids.append(tenant["tenant_id"])
                        u["tenant_ids"] = tids
                        u.setdefault("tenant_roles", {})[tenant["tenant_id"]] = "admin"
                        tenant["owner_user_id"] = owner_user_id
                        break
            commit()
            return tenant

        return await self._mutate(update)

    async def update_tenant(
        self,
        tenant_id: str,
        *,
        name: str | None = None,
        plan: str | None = None,
    ) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            tenant = next((t for t in state["tenants"] if t["tenant_id"] == tenant_id), None)
            if not tenant:
                raise KeyError("Tenant workspace not found.")
            if name is not None:
                clean = name.strip()
                if len(clean) < 2:
                    raise ValueError("Tenant workspace name must be at least 2 characters.")
                tenant["name"] = clean[:60]
                if tenant_id != "default":
                    slug = (
                        re.sub(r"[^a-z0-9-]+", "-", clean.lower()).strip("-")
                        or tenant.get("slug")
                        or f"ws-{uuid.uuid4().hex[:6]}"
                    )
                    tenant["slug"] = slug[:40]
            if plan is not None:
                if plan not in {"personal", "team", "enterprise"}:
                    raise ValueError(f"Invalid plan: {plan}")
                tenant["plan"] = plan
            commit()
            return tenant

        return await self._mutate(update)

    @staticmethod
    def _require_moderation_actor(state: dict[str, Any], actor_user_id: str) -> None:
        """Re-read the actor from the CAS snapshot before a global moderation write."""
        actor = next(
            (user for user in state.get("users") or [] if user.get("user_id") == actor_user_id),
            None,
        )
        if actor is None or not is_active_platform_admin(actor):
            raise PermissionError("Platform admin role required.")

    async def set_user_access(
        self, *, actor_user_id: str, user_id: str, status: str, reason: str = ""
    ) -> dict[str, Any]:
        if status not in {"active", "disabled", "banned"}:
            raise ValueError("Access status must be active, disabled, or banned.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            self._require_moderation_actor(state, actor_user_id)
            target = next((user for user in state["users"] if user["user_id"] == user_id), None)
            if target is None:
                raise KeyError("User not found.")
            if actor_user_id == user_id and status != "active":
                raise ValueError("You cannot disable or ban your own account.")
            if target.get("role") == "admin" and status != "active" and not _other_active_admins(state, user_id):
                raise ValueError("Cannot disable or ban the last remaining platform administrator.")
            apply_user_status(target, status, reason)  # type: ignore[arg-type]
            commit()
            return self._public_user(target)

        return await self._mutate(update)

    async def set_workspace_access(
        self, *, actor_user_id: str, tenant_id: str, status: str, reason: str = ""
    ) -> dict[str, Any]:
        if status not in {"active", "disabled", "banned"}:
            raise ValueError("Access status must be active, disabled, or banned.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            self._require_moderation_actor(state, actor_user_id)
            tenant = next((item for item in state["tenants"] if item["tenant_id"] == tenant_id), None)
            if tenant is None:
                raise KeyError("Tenant workspace not found.")
            apply_workspace_status(tenant, status, reason)  # type: ignore[arg-type]
            commit()
            return tenant

        return await self._mutate(update)

    async def set_appeal_contact(self, *, actor_user_id: str, user_id: str | None) -> dict[str, Any]:
        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            self._require_moderation_actor(state, actor_user_id)
            if not user_id:
                state["appeal_contact_user_id"] = ""
                commit()
                return {"appeal_contact_user_id": "", "platform_contact_email": None}
            target = next((user for user in state["users"] if user["user_id"] == user_id), None)
            if target is None or not is_active_platform_admin(target):
                raise ValueError("Choose an active platform admin.")
            if not target.get("email_verified", True):
                raise ValueError("The platform contact must have a verified email address.")
            state["appeal_contact_user_id"] = user_id
            commit()
            return {
                "appeal_contact_user_id": user_id,
                "platform_contact_email": public_contact_email(state),
            }

        return await self._mutate(update)

    async def block_for_api_key(self, key: dict[str, Any]) -> dict[str, Any] | None:
        return api_key_hold(await self._load(), key)

    async def api_key_actor(self, key: dict[str, Any]) -> dict[str, Any] | None:
        return await self.workspace_actor(key.get("created_by") or "", key["tenant_id"])

    async def workspace_actor(self, user_id: str, tenant_id: str) -> dict[str, Any] | None:
        state = await self._load()
        user = next((row for row in state["users"] if row["user_id"] == user_id), None)
        tenant = next((row for row in state["tenants"] if row["tenant_id"] == tenant_id), None)
        if not user or not tenant or access_state(user) != "active" or workspace_state(tenant) != "active":
            return None
        if not self._member_of(user, tenant_id):
            return None
        return self._public_user(user, active_tenant_id=tenant_id)

    async def block_for_workspace_id(
        self, tenant_id: str, *, implicit_appeal: bool
    ) -> dict[str, Any] | None:
        state = await self._load()
        tenant = next((item for item in state["tenants"] if item["tenant_id"] == tenant_id), None)
        return workspace_hold(state, tenant, implicit_appeal=implicit_appeal)

    async def delete_tenant(self, tenant_id: str) -> dict[str, Any]:
        if tenant_id == "default":
            raise ValueError("Cannot delete the default workspace.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            target = next((t for t in state["tenants"] if t["tenant_id"] == tenant_id), None)
            if not target:
                raise KeyError("Tenant workspace not found.")
            if len(state["tenants"]) <= 1:
                raise ValueError("Cannot delete the last remaining workspace.")
            state["tenants"] = [t for t in state["tenants"] if t["tenant_id"] != tenant_id]
            remaining = {t["tenant_id"] for t in state["tenants"]}
            session_homes: dict[str, str] = {}
            displaced: set[str] = set()
            for u in state["users"]:
                memberships = u.get("tenant_ids") or [u.get("tenant_id")]
                if isinstance(u.get("tenant_roles"), dict):
                    u["tenant_roles"].pop(tenant_id, None)
                lost_home = u.get("home_tenant_id") == tenant_id
                if u.get("role") == "admin" and u.get("home_tenant_id") in remaining:
                    # Platform administrators can delete a team while switched into it.
                    session_homes[u["user_id"]] = u["home_tenant_id"]
                if not lost_home and tenant_id not in memberships and u.get("tenant_id") != tenant_id:
                    continue
                tids = [tid for tid in memberships if tid in remaining]
                u["tenant_ids"] = tids
                if u.get("tenant_id") not in tids:
                    u["tenant_id"] = tids[0] if tids else None
                if lost_home:
                    provision_home_workspace(state, u)
                    session_homes[u["user_id"]] = u["home_tenant_id"]
                elif not tids:
                    # A legacy account without a home gets a private one, never another team.
                    provision_home_workspace(state, u)
                    displaced.add(u["user_id"])
            sessions = state.get("sessions") or {}
            for key, sess in list(sessions.items()):
                uid = sess.get("user_id", "")
                if uid in displaced or sess.get("sso_workspace_id") == tenant_id:
                    del sessions[key]
                elif sess.get("tenant_id") == tenant_id:
                    if uid in session_homes:
                        sess["tenant_id"] = session_homes[uid]
                    else:
                        del sessions[key]
            state["join_links"] = [
                link for link in (state.get("join_links") or []) if link.get("tenant_id") != tenant_id
            ]
            col_map = dict(state.get("collection_tenants") or {})
            removed_cols = [c for c, tid in col_map.items() if tid == tenant_id and c != "default"]
            for c in removed_cols:
                col_map.pop(c, None)
            state["collection_tenants"] = col_map

            conv_map = dict(state.get("conversation_tenants") or {})
            owner_map = dict(state.get("conversation_owners") or {})
            removed_convs = [cid for cid, tid in conv_map.items() if tid == tenant_id]
            for cid in removed_convs:
                conv_map.pop(cid, None)
                owner_map.pop(cid, None)
            state["conversation_tenants"] = conv_map
            state["conversation_owners"] = owner_map
            acl = dict(state.get("collection_acl") or {})
            for name in removed_cols:
                acl.pop(name, None)
            state["collection_acl"] = acl
            state["invitations"] = [
                inv
                for inv in (state.get("invitations") or [])
                if inv.get("tenant_id") != tenant_id
            ]
            (state.get("workspace_sso_configs") or {}).pop(tenant_id, None)
            for key in ("workspace_sso_flows", "workspace_sso_links"):
                if key in state:
                    state[key] = {k: v for k, v in state[key].items() if v.get("tenant_id") != tenant_id}

            commit()
            return {
                "deleted": tenant_id,
                "name": target["name"],
                "removed_collections": removed_cols,
                "removed_conversations": removed_convs,
            }

        return await self._mutate(update)

    async def switch_tenant(self, raw_token: str, tenant_id: str) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token))
            if not sess or sess.get("expires_at", "") <= datetime.now(UTC).isoformat():
                raise PermissionError("Authentication required.")
            user_rec = next((u for u in state["users"] if u["user_id"] == sess["user_id"]), None)
            if not user_rec:
                raise PermissionError("User not found.")
            tenant = next((t for t in state["tenants"] if t["tenant_id"] == tenant_id), None)
            if sess.get("sso_workspace_id"):
                if not self._sso_workspace_current(state, sess, user_rec, tenant):
                    raise PermissionError("This enterprise sign-in is limited to its own workspace.")
                return tenant
            if not tenant:
                raise KeyError("Tenant not found.")
            if user_rec["role"] != "admin" and tenant_id not in (
                user_rec.get("tenant_ids") or [user_rec["tenant_id"]]
            ):
                raise PermissionError("You do not belong to this tenant workspace.")
            blocked = describe_access(
                state,
                user_rec,
                tenant,
                implicit_appeal=not bool(sess.get("is_demo")),
            )
            if blocked and (
                blocked["scope"] == "user" or blocked.get("tenant_id") == tenant_id
            ):
                raise AccessBlocked(blocked)
            sess["tenant_id"] = tenant_id
            user_rec["tenant_id"] = tenant_id
            commit()
            return tenant

        return await self._mutate(update)

    async def update_profile(
        self,
        raw_token: str,
        *,
        username: str | None = None,
        bio: str | None = None,
        title: str | None = None,
        avatar_color: str | None = None,
        avatar_url: str | None = None,
        trusted_avatar_upload: bool = False,
        profile_visibility: str | None = None,
        people_enabled: bool | None = None,
    ) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            target = self._session_user(state, raw_token)
            sess = state["sessions"][_token_digest(raw_token)]
            if username is not None:
                clean = username.strip()
                if len(clean) < 2:
                    raise ValueError("Username must be at least 2 characters.")
                target["username"] = clean[:48]
            if bio is not None:
                target["bio"] = bio.strip()[:280]
            if title is not None:
                target["title"] = title.strip()[:64]
            if avatar_color is not None:
                c = avatar_color.strip()
                if re.fullmatch(r"#[0-9a-fA-F]{6}", c):
                    target["avatar_color"] = c
            if avatar_url is not None:
                u = avatar_url.strip()
                if u == "":
                    target["avatar_url"] = ""
                elif (
                    (trusted_avatar_upload and u.startswith("/blobs/"))
                    or u == (target.get("avatar_url") or "")
                ):
                    target["avatar_url"] = u[:300]
                else:
                    raise ValueError("Avatar image must be uploaded via /api/v1/auth/profile/avatar.")
            if profile_visibility in {"public", "private"}:
                target["profile_visibility"] = profile_visibility
            if people_enabled is not None:
                target["people_enabled"] = bool(people_enabled)
            commit()
            tid = sess.get("tenant_id") or target["tenant_id"]
            return self._public_user(target, active_tenant_id=tid)

        return await self._mutate(update)

    async def change_password(
        self,
        raw_token: str,
        *,
        current_password: str,
        new_password: str,
        revoke_other_sessions: bool = False,
    ) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            digest = _token_digest(raw_token)
            target = self._session_user(state, raw_token)
            stored_hash = target.get("password_hash") or ""
            if stored_hash:
                if not verify_password(current_password, stored_hash):
                    raise ValueError("Current password is incorrect.")
            elif current_password:
                raise ValueError("Current password is incorrect.")
            min_pw = max(6, int(state.get("min_password_length", 6)))
            if len(new_password) < min_pw:
                raise ValueError(f"New password must be at least {min_pw} characters.")
            target["password_hash"] = hash_password(new_password)
            revoked = 0
            if revoke_other_sessions:
                sessions = state.get("sessions") or {}
                new_sessions = {}
                for k, v in sessions.items():
                    if v.get("user_id") == target["user_id"] and k != digest:
                        revoked += 1
                    else:
                        new_sessions[k] = v
                state["sessions"] = new_sessions
            commit()
            return {"ok": True, "revoked_sessions": revoked}

        return await self._mutate(update)

    async def list_users(self) -> list[dict[str, Any]]:
        state = await self._load()
        return [self._public_user(u) for u in state["users"]]

    async def create_user_admin(
        self,
        *,
        email: str,
        username: str,
        password: str,
        role: RoleType = "member",
        tenant_ids: list[str] | None = None,
        tenant_roles: dict[str, RoleType] | None = None,
    ) -> dict[str, Any]:
        clean_email = email.strip().lower()
        clean_user = username.strip()
        if not clean_email or "@" not in clean_email:
            raise ValueError("Please provide a valid email address.")
        if len(clean_user) < 2:
            raise ValueError("Username must be at least 2 characters.")
        if role not in RBAC_PERMISSIONS:
            raise ValueError(f"Invalid role: {role}")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            if any(u["email"] == clean_email for u in state["users"]):
                raise ValueError("An account with this email already exists.")
            min_pw = max(6, int(state.get("min_password_length", 6)))
            if len(password) < min_pw:
                raise ValueError(f"Password must be at least {min_pw} characters.")

            valid_tids = {t["tenant_id"] for t in state["tenants"]}
            chosen = [tid for tid in (tenant_ids or []) if tid in valid_tids]
            if not chosen:
                chosen = [state["tenants"][0]["tenant_id"] if state["tenants"] else "default"]

            clean_troles: dict[str, str] = {}
            for tid, r in (tenant_roles or {}).items():
                if tid in valid_tids and r in RBAC_PERMISSIONS and r != "pending":
                    clean_troles[tid] = r

            now_iso = datetime.now(UTC).isoformat()
            user_rec = {
                "user_id": f"usr_{uuid.uuid4().hex[:12]}",
                "email": clean_email,
                "username": clean_user[:48],
                "password_hash": hash_password(password),
                "role": role,
                "tenant_id": chosen[0],
                "tenant_ids": chosen,
                "tenant_roles": clean_troles,
                "avatar_color": _AVATAR_PALETTE[len(state["users"]) % len(_AVATAR_PALETTE)],
                "is_active": True,
                "created_at": now_iso,
            }
            provision_home_workspace(state, user_rec)
            state["users"].append(user_rec)
            commit()
            return self._public_user(user_rec)

        return await self._mutate(update)

    async def update_user(
        self,
        user_id: str,
        *,
        role: RoleType | None = None,
        is_active: bool | None = None,
        tenant_id: str | None = None,
        tenant_ids: list[str] | None = None,
        tenant_roles: dict[str, RoleType] | None = None,
        actor_user_id: str | None = None,
    ) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            target = next((u for u in state["users"] if u["user_id"] == user_id), None)
            if not target:
                raise KeyError("User not found.")
            if role is not None:
                if role not in RBAC_PERMISSIONS:
                    raise ValueError(f"Invalid role: {role}")
                # Last-admin protection keeps the existing error contract. Self-demotion
                # applies only once another active platform administrator remains.
                if target["role"] == "admin" and role != "admin":
                    if not _other_active_admins(state, user_id):
                        raise ValueError("Cannot demote the last remaining platform administrator.")
                    if actor_user_id and actor_user_id == user_id:
                        raise ValueError("You cannot remove your own platform admin role.")
                target["role"] = role
            if is_active is not None:
                if actor_user_id and actor_user_id == user_id and not is_active:
                    raise ValueError("You cannot disable your own account.")
                next_status = "active" if is_active else (
                    "banned" if access_state(target) == "banned" else "disabled"
                )
                if (
                    target["role"] == "admin"
                    and next_status != "active"
                    and not _other_active_admins(state, user_id)
                ):
                    raise ValueError("Cannot deactivate the last remaining platform administrator.")
                apply_user_status(
                    target,
                    next_status,
                    public_reason(target) if next_status != "active" else "",
                )
            valid_tids = {t["tenant_id"] for t in state["tenants"]}
            home_id = target.get("home_tenant_id")
            if tenant_ids is not None:
                cleaned = [tid for tid in dict.fromkeys(tenant_ids) if tid in valid_tids]
                if home_id in valid_tids and home_id not in cleaned:
                    cleaned.append(home_id)
                if not cleaned:
                    raise ValueError("A user must belong to at least one workspace.")
                target["tenant_ids"] = cleaned
                if target.get("tenant_id") not in cleaned:
                    target["tenant_id"] = cleaned[0]
                # Prune stale per-workspace roles outside current memberships
                if isinstance(target.get("tenant_roles"), dict):
                    target["tenant_roles"] = {
                        tid: r for tid, r in target["tenant_roles"].items() if tid in cleaned
                    }
            if tenant_id is not None:
                if tenant_id not in valid_tids:
                    raise KeyError("Tenant not found.")
                target["tenant_id"] = tenant_id
                tids = list(target.get("tenant_ids") or [])
                if tenant_id not in tids:
                    tids.append(tenant_id)
                target["tenant_ids"] = tids
            if tenant_roles is not None:
                allowed_role_tids = (
                    valid_tids
                    if target.get("role") == "admin"
                    else set(target.get("tenant_ids") or [target.get("tenant_id")])
                )
                clean_troles: dict[str, str] = {}
                for tid, r in tenant_roles.items():
                    if tid in allowed_role_tids and r in RBAC_PERMISSIONS and r != "pending":
                        clean_troles[tid] = r
                target["tenant_roles"] = clean_troles
            if home_id in valid_tids:
                target.setdefault("tenant_roles", {})[home_id] = "admin"
            # Clamp active sessions for non-admin users (including newly demoted admins)
            if target.get("role") != "admin":
                member_tids = list(target.get("tenant_ids") or [target.get("tenant_id")])
                for sess in (state.get("sessions") or {}).values():
                    if sess.get("user_id") == user_id and sess.get("tenant_id") not in member_tids:
                        sess["tenant_id"] = member_tids[0]
            commit()
            return self._public_user(target)

        return await self._mutate(update)

    async def delete_user(self, user_id: str, *, actor_user_id: str | None = None) -> dict[str, Any]:
        if actor_user_id and user_id == actor_user_id:
            raise ValueError("You cannot delete your own account.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            target = next((u for u in state["users"] if u["user_id"] == user_id), None)
            if not target:
                raise KeyError("User not found.")
            if target.get("role") == "admin" and not _other_active_admins(state, user_id):
                raise ValueError("Cannot delete the last remaining active platform administrator.")
            state["users"] = [u for u in state["users"] if u["user_id"] != user_id]
            sessions = state.get("sessions") or {}
            state["sessions"] = {
                k: v for k, v in sessions.items() if v.get("user_id") != user_id
            }
            if "workspace_sso_links" in state:
                state["workspace_sso_links"] = {
                    k: v for k, v in state["workspace_sso_links"].items() if v.get("user_id") != user_id
                }
            commit()
            return {"deleted": user_id, "username": target["username"]}

        return await self._mutate(update)

    async def update_policy(
        self,
        *,
        allow_open_signup: bool | None = None,
        default_signup_role: str | None = None,
        min_password_length: int | None = None,
        session_ttl_hours: int | None = None,
        allowed_email_domains: list[str] | None = None,
        allow_workspace_creation: bool | None = None,
    ) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            if allow_open_signup is not None:
                state["allow_open_signup"] = allow_open_signup
            if default_signup_role in {"member", "viewer", "pending"}:
                state["default_signup_role"] = default_signup_role
            if min_password_length is not None:
                state["min_password_length"] = max(6, min(32, int(min_password_length)))
            if session_ttl_hours is not None:
                state["session_ttl_hours"] = max(1, min(720, int(session_ttl_hours)))
            if allowed_email_domains is not None:
                state["allowed_email_domains"] = [
                    d.strip().lower().lstrip("@")
                    for d in allowed_email_domains
                    if d.strip()
                ]
            if allow_workspace_creation is not None:
                state["allow_workspace_creation"] = allow_workspace_creation
            commit()
            return {
                "allow_open_signup": bool(state.get("allow_open_signup", self._signup_default)),
                "default_signup_role": state.get("default_signup_role", "member"),
                "min_password_length": int(state.get("min_password_length", 6)),
                "session_ttl_hours": int(state.get("session_ttl_hours", self.session_ttl_hours)),
                "allowed_email_domains": list(state.get("allowed_email_domains") or []),
                "allow_workspace_creation": bool(state.get("allow_workspace_creation", True)),
            }

        return await self._mutate(update)

    # --- Tenant Resource Isolation (Collections & Conversations) ---

    async def list_user_cards(self) -> list[dict[str, Any]]:
        """Public identity cards used to label knowledge-base creators."""
        state = await self._load()
        cards = []
        for user in state.get("users") or []:
            if not user.get("is_active", True):
                continue
            tenant_ids = list(user.get("tenant_ids") or [user.get("tenant_id") or "default"])
            cards.append(
                {
                    "user_id": user["user_id"],
                    "username": user.get("username") or user.get("email") or "",
                    "avatar_url": user.get("avatar_url") or "",
                    "avatar_color": user.get("avatar_color") or "#18181b",
                    "created_at": user.get("created_at") or "",
                    "role": user.get("role") or "member",
                    "tenant_ids": tenant_ids,
                }
            )
        return cards

    async def get_collection_tenant_map(self) -> dict[str, str]:
        state = await self._load()
        col_map = dict(state.get("collection_tenants") or {})
        col_map.setdefault("default", "default")
        return col_map

    async def get_collection_owner(self, collection_name: str) -> str:
        col_map = await self.get_collection_tenant_map()
        return col_map.get(collection_name, "default")

    async def assign_collection(self, collection_name: str, tenant_id: str) -> None:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            col_map = dict(state.get("collection_tenants") or {})
            col_map.setdefault("default", "default")
            col_map[collection_name] = tenant_id
            state["collection_tenants"] = col_map
            commit()

        await self._mutate(update)

    async def rename_collection(self, old_name: str, new_name: str) -> None:
        if old_name == new_name:
            return

        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            col_map = dict(state.get("collection_tenants") or {})
            owner = col_map.pop(old_name, None)
            if owner is not None:
                col_map[new_name] = owner
            state["collection_tenants"] = col_map
            acl = dict(state.get("collection_acl") or {})
            if old_name in acl:
                acl[new_name] = acl.pop(old_name)
                state["collection_acl"] = acl
            commit()

        await self._mutate(update)

    async def unassign_collection(self, collection_name: str) -> None:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            col_map = dict(state.get("collection_tenants") or {})
            acl = dict(state.get("collection_acl") or {})
            changed = col_map.pop(collection_name, None) is not None
            if collection_name in acl:
                acl.pop(collection_name, None)
                state["collection_acl"] = acl
                changed = True
            if changed:
                state["collection_tenants"] = col_map
                commit()

        await self._mutate(update)

    async def get_conversation_tenant_map(self) -> dict[str, str]:
        state = await self._load()
        return dict(state.get("conversation_tenants") or {})

    async def get_conversation_owner(self, conversation_id: str) -> str:
        conv_map = await self.get_conversation_tenant_map()
        return conv_map.get(conversation_id, "default")

    async def get_conversation_creator_map(self) -> dict[str, str]:
        state = await self._load()
        return dict(state.get("conversation_owners") or {})

    async def assign_conversation(
        self, conversation_id: str, tenant_id: str, user_id: str | None = None
    ) -> None:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            conv_map = dict(state.get("conversation_tenants") or {})
            conv_map[conversation_id] = tenant_id
            state["conversation_tenants"] = conv_map
            if user_id:
                owner_map = dict(state.get("conversation_owners") or {})
                owner_map[conversation_id] = user_id
                state["conversation_owners"] = owner_map
            commit()

        await self._mutate(update)

    async def unassign_conversation(self, conversation_id: str) -> None:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            conv_map = dict(state.get("conversation_tenants") or {})
            owner_map = dict(state.get("conversation_owners") or {})
            changed = False
            if conv_map.pop(conversation_id, None) is not None:
                state["conversation_tenants"] = conv_map
                changed = True
            if owner_map.pop(conversation_id, None) is not None:
                state["conversation_owners"] = owner_map
                changed = True
            if changed:
                commit()

        await self._mutate(update)

    def _issue_session(
        self, state: dict[str, Any], user_rec: dict[str, Any], *,
        remember_me: bool = True, auth_method: str = "",
        workspace_sso: tuple[str, str] | None = None,
    ) -> str:
        now = datetime.now(UTC)
        base_ttl = max(1, int(state.get("session_ttl_hours", self.session_ttl_hours)))
        ttl_hours = base_ttl if remember_me else min(24, base_ttl)
        raw_token = secrets.token_urlsafe(32)
        record = {
            "user_id": user_rec["user_id"],
            "tenant_id": user_rec.get("tenant_id") or "default",
            "created_at": now.isoformat(),
            "auth_method": "workspace_sso" if workspace_sso else auth_method,
            "expires_at": (now + timedelta(hours=ttl_hours)).isoformat(),
        }
        if workspace_sso:
            scope, revision = workspace_sso
            record.update(tenant_id=scope, sso_workspace_id=scope, sso_revision=revision)
        else:
            from deltarag.workspace_sso import local_sign_in_allowed

            local_sign_in_allowed(state, user_rec)
        state.setdefault("sessions", {})[_token_digest(raw_token)] = record
        return raw_token

    def _consume_invite(
        self, state: dict[str, Any], raw_token: str, email: str
    ) -> dict[str, Any] | None:
        digest = _token_digest(raw_token)
        now = datetime.now(UTC).isoformat()
        for invite in state.get("invitations") or []:
            if invite.get("token_hash") != digest or invite.get("accepted_at"):
                continue
            if str(invite.get("expires_at") or "") <= now:
                return None
            if str(invite.get("email") or "") != email:
                return None
            invite["accepted_at"] = now
            return invite
        return None

    async def issue_email_verification(self, user_id: str) -> str:
        raw = secrets.token_urlsafe(32)

        def update(state: dict[str, Any], commit: Callable[[], None]) -> str:
            target = next((u for u in state["users"] if u["user_id"] == user_id), None)
            if not target:
                raise KeyError("User not found.")
            target["email_verify_hash"] = _token_digest(raw)
            target["email_verify_expires"] = (datetime.now(UTC) + timedelta(hours=24)).isoformat()
            target["email_verify_sent_at"] = datetime.now(UTC).isoformat()
            commit()
            return raw

        return await self._mutate(update)

    async def verify_email(self, raw_token: str) -> tuple[dict[str, Any], str]:
        digest = _token_digest(raw_token)

        def update(state: dict[str, Any], commit: Callable[[], None]) -> tuple[dict[str, Any], str]:
            now = datetime.now(UTC).isoformat()
            target = next(
                (
                    u
                    for u in state["users"]
                    if u.get("email_verify_hash") == digest
                    and str(u.get("email_verify_expires") or "") > now
                ),
                None,
            )
            if not target:
                raise ValueError("This verification link is invalid or has expired.")
            target["email_verified"] = True
            target["email_verify_hash"] = ""
            target["email_verify_expires"] = ""
            token = self._issue_session(state, target)
            commit()
            return self._public_user(target), token

        return await self._mutate(update)

    async def resend_verification(self, email: str) -> str | None:
        clean = email.strip().lower()

        def update(state: dict[str, Any], commit: Callable[[], None]) -> str | None:
            target = next((u for u in state["users"] if u["email"] == clean), None)
            if not target or target.get("email_verified", True):
                return None
            sent_at = str(target.get("email_verify_sent_at") or "")
            if sent_at:
                try:
                    elapsed = (datetime.now(UTC) - datetime.fromisoformat(sent_at)).total_seconds()
                except ValueError:
                    elapsed = 60
                if elapsed < 60:
                    wait = int(60 - elapsed)
                    raise PermissionError(
                        f"Wait {wait} seconds before requesting another code."
                    )
            raw = secrets.token_urlsafe(32)
            target["email_verify_hash"] = _token_digest(raw)
            target["email_verify_expires"] = (datetime.now(UTC) + timedelta(hours=24)).isoformat()
            target["email_verify_sent_at"] = datetime.now(UTC).isoformat()
            commit()
            return raw

        return await self._mutate(update)

    def _recent_oauth_binding_user(
        self, state: dict[str, Any], token: str,
    ) -> dict[str, Any]:
        message = "Sign in again with a password or passkey before linking a custom provider."
        user = self._session_user(state, token)
        session = state["sessions"][_token_digest(token)]
        if (
            session.get("auth_method") not in {"password", "passkey"}
            or str(session.get("created_at") or "") <= (datetime.now(UTC) - timedelta(minutes=15)).isoformat()
            or access_state(user) != "active"
            or required_terms(user)
        ):
            raise PermissionError(message)
        return user

    async def recent_oauth_binding_user(self, token: str) -> str:
        if not await self.resolve_session(token):
            raise PermissionError("Sign in before linking an identity provider.")
        return self._recent_oauth_binding_user(await self._load(), token)["user_id"]

    async def complete_oauth(
        self,
        *,
        provider: str,
        subject: str,
        email: str,
        username: str,
        avatar_url: str = "",
        bind_user_id: str | None = None,
        bind_session_token: str = "",
        custom_email_verified: bool = False,
        invite_token: str = "",
        join_token: str = "",
    ) -> tuple[dict[str, Any], str]:
        clean_email = email.strip().lower()
        clean_subject = subject.strip()
        custom = provider.startswith("oc_")
        if custom:
            if not re.fullmatch(r"v2:[0-9a-f]{64}", clean_subject):
                raise ValueError("Re-link this account with the current custom provider configuration.")
        elif provider not in {"github", "google"} or not clean_subject or "@" not in clean_email:
            raise ValueError("The identity provider did not return a usable account.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> tuple[dict[str, Any], str]:
            owner = self._user_by_oauth(state, provider, clean_subject)
            if bind_user_id:
                if custom and self._recent_oauth_binding_user(state, bind_session_token)["user_id"] != bind_user_id:
                    raise PermissionError("Your session changed. Start account linking again.")
                target = next((u for u in state["users"] if u["user_id"] == bind_user_id), None)
                if not target or not target.get("is_active", True):
                    raise PermissionError("Sign in again before linking this account.")
                if owner and owner["user_id"] != target["user_id"]:
                    raise ValueError("This provider account is already linked to another user.")
                self._attach_oauth(target, provider, clean_subject, clean_email)
                if not target.get("avatar_url") and avatar_url.startswith("https://"):
                    target["avatar_url"] = avatar_url[:300]
                token = self._issue_session(state, target)
                commit()
                return self._public_user(target), token
            if owner:
                if not custom:
                    owner["email_verified"] = True
                token = self._issue_session(state, owner)
                commit()
                return self._public_user(owner), token
            if custom and (not custom_email_verified or "@" not in clean_email):
                raise PermissionError("A verified provider email is required to create an account.")
            existing = next((u for u in state["users"] if u["email"] == clean_email), None)
            if existing:
                if custom:
                    raise PermissionError("Sign in to the existing account and link this provider from Profile.")
                self._attach_oauth(existing, provider, clean_subject, clean_email)
                existing["email_verified"] = True
                token = self._issue_session(state, existing)
                commit()
                return self._public_user(existing), token
            invited = self._consume_invite(state, invite_token, clean_email) if invite_token else None
            if invite_token and invited is None:
                raise ValueError(
                    "This invitation is invalid, expired, or was issued for a different email."
                )
            joined = self._take_join_link(state, join_token) if join_token and invited is None else None
            if join_token and invited is None and joined is None:
                raise ValueError("This invite link is invalid, expired, or has been used up.")
            if (
                state["users"]
                and invited is None
                and joined is None
                and not state.get("allow_open_signup", self._signup_default)
            ):
                raise PermissionError("Open signup is disabled. Ask an administrator to invite you.")
            allowed_domains = [
                str(d).strip().lower().lstrip("@")
                for d in (state.get("allowed_email_domains") or [])
                if str(d).strip()
            ]
            if state["users"] and invited is None and joined is None and allowed_domains:
                domain = clean_email.split("@", 1)[-1]
                if domain not in allowed_domains:
                    listed = ", ".join(allowed_domains)
                    raise PermissionError(f"Registration is restricted to allowed domains: {listed}")
            now = datetime.now(UTC)
            role: RoleType
            tenant_id: str
            tenant_roles: dict[str, str]
            if not state["users"]:
                role = "admin"
                tenant_id = "default"
                tenant_roles = {}
            elif invited is not None:
                inv_role = invited.get("role") if invited.get("role") in RBAC_PERMISSIONS else "member"
                role = "member" if inv_role == "admin" else inv_role
                tenant_id = str(invited["tenant_id"])
                tenant_roles = {tenant_id: str(inv_role)}
            elif joined is not None:
                inv_role = joined.get("role") if joined.get("role") in {"member", "viewer"} else "member"
                role = inv_role
                tenant_id = str(joined["tenant_id"])
                tenant_roles = {tenant_id: str(inv_role)}
            else:
                signup_role = state.get("default_signup_role", "member")
                role = signup_role if signup_role in {"member", "viewer", "pending"} else "member"
                tenant_id = ""
                tenant_roles = {}
            if state["users"] and tenant_id:
                chosen_tenant = next(
                    (item for item in state["tenants"] if item["tenant_id"] == tenant_id), None
                )
                if chosen_tenant is None or workspace_state(chosen_tenant) != "active":
                    raise PermissionError("This workspace is not accepting new members.")
            user_rec = {
                "user_id": f"usr_{uuid.uuid4().hex[:12]}",
                "email": clean_email,
                "username": (username.strip() or clean_email.split("@", 1)[0])[:48],
                "password_hash": "",
                "role": role if role in RBAC_PERMISSIONS else "member",
                "tenant_id": tenant_id,
                "tenant_ids": [tenant_id],
                "tenant_roles": tenant_roles,
                "avatar_color": _AVATAR_PALETTE[len(state["users"]) % len(_AVATAR_PALETTE)],
                "avatar_url": avatar_url[:300] if avatar_url.startswith("https://") else "",
                "is_active": True,
                "created_at": now.isoformat(),
                "email_verified": True,
                "oauth_links": [],
                "passkeys": [],
                "profile_visibility": "private",
                "oauth_terms_pending": True,
            }
            provision_home_workspace(state, user_rec, use_default=not state["users"])
            self._attach_oauth(user_rec, provider, clean_subject, clean_email)
            state["users"].append(user_rec)
            token = self._issue_session(state, user_rec)
            commit()
            return self._public_user(user_rec), token

        return await self._mutate(update)

    async def pending_oauth_terms(self, raw_token: str) -> str | None:
        try:
            user = self._session_user(await self._load(), raw_token, allow_workspace_sso=True)
        except PermissionError:
            return None
        return required_terms(user)

    async def accept_oauth_terms(self, raw_token: str, version: str) -> None:
        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            user = self._session_user(state, raw_token, allow_workspace_sso=True)
            pending = required_terms(user)
            if pending is None:
                return
            if version != pending:
                raise ValueError("The terms have changed. Review the current version.")
            user.pop("oauth_terms_pending")
            user["terms_version"] = version
            user["terms_accepted_at"] = datetime.now(UTC).isoformat()
            commit()

        await self._mutate(update)

    async def unlink_oauth(self, raw_token: str, provider: str) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            target = self._session_user(state, raw_token)
            links = [
                link
                for link in (target.get("oauth_links") or [])
                if link.get("provider") != provider
            ]
            target["oauth_links"] = links
            commit()
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token)) or {}
            return self._public_user(target, active_tenant_id=sess.get("tenant_id"))

        return await self._mutate(update)

    def _session_user(
        self, state: dict[str, Any], raw_token: str, *, allow_workspace_sso: bool = False,
    ) -> dict[str, Any]:
        sess = (state.get("sessions") or {}).get(_token_digest(raw_token))
        if not sess or sess.get("expires_at", "") <= datetime.now(UTC).isoformat():
            raise PermissionError("Authentication required.")
        target = next((u for u in state["users"] if u["user_id"] == sess["user_id"]), None)
        if not target or not target.get("is_active", True):
            raise PermissionError("User not found or deactivated.")
        if scope := sess.get("sso_workspace_id"):
            tenant = next((t for t in state["tenants"] if t["tenant_id"] == scope), None)
            if not allow_workspace_sso or not self._sso_workspace_current(state, sess, target, tenant):
                raise PermissionError("Sign in with your existing DeltaRAG account to continue.")
        return target

    @staticmethod
    def _user_by_oauth(state: dict[str, Any], provider: str, subject: str) -> dict[str, Any] | None:
        for user in state["users"]:
            for link in user.get("oauth_links") or []:
                if link.get("provider") == provider and link.get("subject") == subject:
                    return user
        return None

    @staticmethod
    def _attach_oauth(user: dict[str, Any], provider: str, subject: str, email: str) -> None:
        links = [link for link in (user.get("oauth_links") or []) if link.get("provider") != provider]
        links.append(
            {
                "provider": provider,
                "subject": subject,
                "email": email,
                "linked_at": datetime.now(UTC).isoformat(),
            }
        )
        user["oauth_links"] = links

    async def add_passkey(
        self, raw_token: str, *, credential_id: str, cose_key_b64: str, sign_count: int, name: str
    ) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            target = self._session_user(state, raw_token)
            for user in state["users"]:
                for item in user.get("passkeys") or []:
                    if item.get("credential_id") == credential_id:
                        raise ValueError("This passkey is already registered.")
            keys = list(target.get("passkeys") or [])
            keys.append(
                {
                    "credential_id": credential_id,
                    "cose_key": cose_key_b64,
                    "sign_count": int(sign_count),
                    "name": (name or "Passkey").strip()[:40] or "Passkey",
                    "created_at": datetime.now(UTC).isoformat(),
                }
            )
            target["passkeys"] = keys
            commit()
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token)) or {}
            return self._public_user(target, active_tenant_id=sess.get("tenant_id"))

        return await self._mutate(update)

    async def delete_passkey(self, raw_token: str, credential_id: str) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            target = self._session_user(state, raw_token)
            target["passkeys"] = [
                item
                for item in (target.get("passkeys") or [])
                if item.get("credential_id") != credential_id
            ]
            commit()
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token)) or {}
            return self._public_user(target, active_tenant_id=sess.get("tenant_id"))

        return await self._mutate(update)

    async def passkey_for_login(self, credential_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        state = await self._load()
        for user in state["users"]:
            for item in user.get("passkeys") or []:
                if item.get("credential_id") == credential_id:
                    return user, item
        raise ValueError("This passkey is not registered.")

    async def finish_passkey_login(self, credential_id: str, sign_count: int) -> tuple[dict[str, Any], str]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> tuple[dict[str, Any], str]:
            found: tuple[dict[str, Any], dict[str, Any]] | None = None
            for user in state["users"]:
                for item in user.get("passkeys") or []:
                    if item.get("credential_id") == credential_id:
                        found = (user, item)
            if not found:
                raise ValueError("This passkey is not registered.")
            user, item = found
            previous = int(item.get("sign_count") or 0)
            if sign_count > 0 and previous > 0 and sign_count <= previous:
                raise PermissionError("This passkey was rejected because its signature counter did not advance.")
            if sign_count > 0:
                item["sign_count"] = sign_count
            token = self._issue_session(state, user, auth_method="passkey")
            commit()
            return self._public_user(user), token

        return await self._mutate(update)

    async def create_workspace_invite(
        self,
        *,
        actor: dict[str, Any],
        tenant_id: str,
        email: str = "",
        username: str = "",
        role: str,
    ) -> dict[str, Any]:
        supplied_email = email.strip().lower()
        clean_username = username.strip()
        if "@" not in supplied_email and len(clean_username) < 2:
            raise ValueError("Invite someone by a public username or an email address.")
        if role not in {"admin", "member", "viewer"}:
            raise ValueError("Invitation role must be admin, member, or viewer.")
        if not self._is_workspace_admin(actor, tenant_id):
            raise PermissionError("Only a workspace administrator can invite members.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            clean_email = supplied_email
            tenant = next((t for t in state["tenants"] if t["tenant_id"] == tenant_id), None)
            if not tenant:
                raise KeyError("Tenant workspace not found.")
            if "@" not in clean_email:
                matches = [
                    user
                    for user in state["users"]
                    if user.get("is_active", True)
                    and user.get("profile_visibility") == "public"
                    and str(user.get("username") or "").lower() == clean_username.lower()
                ]
                if not matches:
                    raise ValueError("No public profile uses that username.")
                if len(matches) > 1:
                    raise ValueError("That username matches more than one public profile. Use an email instead.")
                clean_email = str(matches[0].get("email") or "").lower()
            if "@" not in clean_email:
                raise ValueError("Please provide a valid email address.")
            existing = next((u for u in state["users"] if u["email"] == clean_email), None)
            if existing:
                tids = list(existing.get("tenant_ids") or [existing.get("tenant_id")])
                if tenant_id in tids or existing.get("role") == "admin":
                    raise ValueError("This person is already in the workspace.")
            pending = [
                row
                for row in (state.get("invitations") or [])
                if row.get("email") == clean_email
                and row.get("tenant_id") == tenant_id
                and not row.get("accepted_at")
                and not row.get("declined_at")
            ]
            if pending:
                raise ValueError("An invitation for this email is already waiting.")
            raw = secrets.token_urlsafe(32)
            invite = {
                "invite_id": f"inv_{uuid.uuid4().hex[:10]}",
                "email": clean_email,
                "tenant_id": tenant_id,
                "role": role,
                "token_hash": _token_digest(raw),
                "invited_by": actor.get("user_id") or "",
                "created_at": datetime.now(UTC).isoformat(),
                "expires_at": (datetime.now(UTC) + timedelta(days=7)).isoformat(),
                "accepted_at": "",
                "declined_at": "",
                "decline_reason": "",
                "existing_user": existing is not None,
            }
            state.setdefault("invitations", []).append(invite)
            commit()
            return {
                "status": "invited",
                "email": clean_email,
                "role": role,
                "tenant_id": tenant_id,
                "invite_id": invite["invite_id"],
                "token": raw,
                "expires_at": invite["expires_at"],
                "existing_user": existing is not None,
            }

        return await self._mutate(update)

    async def list_workspace_invites(self, tenant_id: str) -> list[dict[str, Any]]:
        state = await self._load()
        now = datetime.now(UTC).isoformat()
        rows = []
        for invite in state.get("invitations") or []:
            if invite.get("tenant_id") != tenant_id or invite.get("accepted_at"):
                continue
            rows.append(
                {
                    "invite_id": invite.get("invite_id"),
                    "email": invite.get("email"),
                    "role": invite.get("role"),
                    "expires_at": invite.get("expires_at"),
                    "expired": str(invite.get("expires_at") or "") <= now,
                    "created_at": invite.get("created_at") or "",
                    "status": "declined" if invite.get("declined_at") else "pending",
                    "decline_reason": invite.get("decline_reason") or "",
                }
            )
        return rows

    async def revoke_workspace_invite(self, *, actor: dict[str, Any], tenant_id: str, invite_id: str) -> None:
        if not self._is_workspace_admin(actor, tenant_id):
            raise PermissionError("Only a workspace administrator can revoke invitations.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            before = len(state.get("invitations") or [])
            state["invitations"] = [
                invite
                for invite in (state.get("invitations") or [])
                if not (invite.get("invite_id") == invite_id and invite.get("tenant_id") == tenant_id)
            ]
            if len(state["invitations"]) == before:
                raise KeyError("Invitation not found.")
            commit()

        await self._mutate(update)

    async def preview_invite(self, raw_token: str) -> dict[str, Any]:
        state = await self._load()
        digest = _token_digest(raw_token)
        now = datetime.now(UTC).isoformat()
        invite = next(
            (
                row
                for row in (state.get("invitations") or [])
                if row.get("token_hash") == digest and not row.get("accepted_at")
            ),
            None,
        )
        if not invite or str(invite.get("expires_at") or "") <= now:
            raise ValueError("This invitation is invalid or has expired.")
        tenant = next((t for t in state["tenants"] if t["tenant_id"] == invite.get("tenant_id")), None)
        return {
            "email": invite.get("email"),
            "role": invite.get("role"),
            "tenant_name": tenant.get("name") if tenant else "",
            "expires_at": invite.get("expires_at"),
            "sso_available": bool(
                tenant and tenant.get("plan") == "enterprise" and workspace_state(tenant) == "active"
                and not invite.get("declined_at")
                and (state.get("workspace_sso_configs") or {}).get(tenant["tenant_id"], {}).get("enabled")
            ),
        }

    @staticmethod
    def _is_workspace_admin(user: dict[str, Any], tenant_id: str) -> bool:
        if user.get("role") == "admin":
            return True
        return (user.get("tenant_roles") or {}).get(tenant_id) == "admin"

    def _member_of(self, user: dict[str, Any], tenant_id: str) -> bool:
        if user.get("role") == "admin":
            return True
        return tenant_id in (user.get("tenant_ids") or [user.get("tenant_id")])

    def access_level(
        self,
        state: dict[str, Any],
        user: dict[str, Any] | None,
        *,
        name: str,
        tenant_id: str,
        created_by: str,
    ) -> str | None:
        if user is None:
            return "write"
        if user.get("role") == "admin":
            return "write"
        if not self._member_of(user, tenant_id):
            return None
        if self._effective_role(user, tenant_id) == "admin":
            return "write"
        if created_by and created_by == user.get("user_id"):
            return "write"
        acl = (state.get("collection_acl") or {}).get(name) or {}
        if (acl.get("mode") or "inherit") == "custom":
            grant = (acl.get("grants") or {}).get(user.get("user_id"))
            return grant if grant in {"read", "write"} else None
        role = self._effective_role(user, tenant_id)
        if role == "member":
            return "write"
        if role == "viewer":
            return "read"
        return None

    async def collection_access_level(
        self,
        user: dict[str, Any] | None,
        *,
        name: str,
        tenant_id: str,
        created_by: str,
    ) -> str | None:
        state = await self._load()
        return self.access_level(
            state, user, name=name, tenant_id=tenant_id, created_by=created_by
        )

    async def readable_collection_names(
        self, user: dict[str, Any] | None, collections: list[Any],
    ) -> list[str]:
        state = await self._load()
        return [
            item.name for item in collections
            if self.access_level(state, user, name=item.name, tenant_id=item.tenant_id, created_by=item.created_by)
        ]

    async def annotate_collections(
        self, specs: list[dict[str, Any]], user: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        state = await self._load()
        cards = []
        for account in state.get("users") or []:
            if not account.get("is_active", True):
                continue
            cards.append(
                {
                    "user_id": account["user_id"],
                    "username": account.get("username") or "",
                    "avatar_url": account.get("avatar_url") or "",
                    "avatar_color": account.get("avatar_color") or "#18181b",
                    "role": account.get("role") or "member",
                    "tenant_ids": list(account.get("tenant_ids") or [account.get("tenant_id")]),
                    "tenant_roles": dict(account.get("tenant_roles") or {}),
                    "created_at": account.get("created_at") or "",
                }
            )
        by_id = {card["user_id"]: card for card in cards}
        annotated = []
        for spec in specs:
            name = spec["name"]
            tenant_id = spec["tenant_id"]
            created_by = spec.get("created_by") or ""
            level = self.access_level(
                state, user, name=name, tenant_id=tenant_id, created_by=created_by
            )
            acl = (state.get("collection_acl") or {}).get(name) or {}
            mode = acl.get("mode") or "inherit"
            contributors = []
            for card in cards:
                if card["user_id"] == created_by:
                    continue
                account = next(
                    (u for u in state["users"] if u["user_id"] == card["user_id"]),
                    None,
                )
                if account is not None and self._effective_role(account, tenant_id) == "admin":
                    continue
                other = self.access_level(
                    state,
                    account,
                    name=name,
                    tenant_id=tenant_id,
                    created_by=created_by,
                )
                if other == "write":
                    contributors.append(
                        {
                            "user_id": card["user_id"],
                            "username": card["username"],
                            "avatar_url": card["avatar_url"],
                            "avatar_color": card["avatar_color"],
                        }
                    )
            can_manage = False
            if user is not None:
                can_manage = self._is_workspace_admin(user, tenant_id) or user.get("user_id") == created_by
            annotated.append(
                {
                    "my_access": level or "",
                    "access_mode": mode,
                    "can_manage_access": can_manage,
                    "contributors": contributors[:5],
                    "creator": by_id.get(created_by),
                }
            )
        return annotated

    async def collection_access_detail(
        self, *, name: str, tenant_id: str, created_by: str
    ) -> dict[str, Any]:
        state = await self._load()
        acl = (state.get("collection_acl") or {}).get(name) or {}
        mode = acl.get("mode") or "inherit"
        grants = dict(acl.get("grants") or {})
        members = []
        for user in state.get("users") or []:
            if not user.get("is_active", True) or not self._member_of(user, tenant_id):
                continue
            if user.get("role") == "admin" and tenant_id not in (
                user.get("tenant_ids") or [user.get("tenant_id")]
            ):
                continue
            level = self.access_level(
                state, user, name=name, tenant_id=tenant_id, created_by=created_by
            )
            explicit = grants.get(user["user_id"]) if mode == "custom" else None
            members.append(
                {
                    "user_id": user["user_id"],
                    "username": user.get("username") or "",
                    "email": user.get("email") or "",
                    "avatar_url": user.get("avatar_url") or "",
                    "avatar_color": user.get("avatar_color") or "#18181b",
                    "effective_role": self._effective_role(user, tenant_id),
                    "access": explicit or level or "none",
                    "locked": user.get("role") == "admin"
                    or self._effective_role(user, tenant_id) == "admin"
                    or user["user_id"] == created_by,
                }
            )
        return {"mode": mode, "members": members}

    async def set_collection_access(
        self, *, name: str, tenant_id: str, mode: str, grants: dict[str, str]
    ) -> dict[str, Any]:
        if mode not in {"inherit", "custom"}:
            raise ValueError("Access mode must be inherit or custom.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            clean: dict[str, str] = {}
            if mode == "custom":
                for user in state.get("users") or []:
                    if not self._member_of(user, tenant_id):
                        continue
                    grant = grants.get(user["user_id"])
                    if grant in {"read", "write"}:
                        clean[user["user_id"]] = grant
            acl = dict(state.get("collection_acl") or {})
            acl[name] = {"mode": mode, "grants": clean}
            state["collection_acl"] = acl
            commit()
            return {"mode": mode, "grants": clean}

        return await self._mutate(update)

    async def workspace_directory(self, *, actor: dict[str, Any], tenant_id: str) -> dict[str, Any]:
        if not tenant_id:
            raise ValueError("Choose a workspace first.")
        if actor.get("role") != "admin" and not self._member_of(actor, tenant_id):
            raise PermissionError("You are not a member of this workspace.")
        state = await self._load()
        members: list[dict[str, Any]] = []
        for user in state.get("users") or []:
            if not user.get("is_active", True) or tenant_id not in (user.get("tenant_ids") or [user.get("tenant_id")]):
                continue
            members.append(self._member_card(user, actor, tenant_id))
        members.sort(key=lambda row: (row["role"] != "admin", row["username"]))
        incoming = self._incoming_invites(state, actor)
        return {"members": members, "incoming": incoming}

    def _member_card(self, user: dict[str, Any], actor: dict[str, Any], tenant_id: str) -> dict[str, Any]:
        public = user.get("profile_visibility") == "public"
        own = user.get("user_id") == actor.get("user_id")
        admin = self._is_workspace_admin(actor, tenant_id)
        card: dict[str, Any] = {
            "user_id": user["user_id"],
            "username": user.get("username") or "",
            "avatar_url": user.get("avatar_url") or "",
            "avatar_color": user.get("avatar_color") or "#18181b",
            "role": self._effective_role(user, tenant_id),
            "profile_public": public,
            "email": (user.get("email") or "") if (public or own or admin) else "",
            "title": (user.get("title") or "") if (public or own) else "",
            "bio": (user.get("bio") or "") if (public or own) else "",
        }
        return card

    async def search_public_profiles(self, *, actor: dict[str, Any], query: str) -> list[dict[str, Any]]:
        if actor.get("role") == "pending":
            raise PermissionError("Account pending approval.")
        needle = query.strip().lower()
        if len(needle) < 2 or needle in {"@", "."}:
            return []
        state = await self._load()
        rows: list[dict[str, Any]] = []
        for user in state.get("users") or []:
            if not user.get("is_active", True) or user.get("profile_visibility") != "public":
                continue
            username = str(user.get("username") or "")
            email = str(user.get("email") or "")
            if needle not in username.lower() and needle not in email.lower():
                continue
            rows.append(
                {
                    "user_id": user["user_id"],
                    "username": username,
                    "email": email,
                    "avatar_url": user.get("avatar_url") or "",
                    "avatar_color": user.get("avatar_color") or "#18181b",
                    "title": user.get("title") or "",
                    "bio": user.get("bio") or "",
                }
            )
            if len(rows) >= 8:
                break
        return rows

    async def create_join_link(
        self,
        *,
        actor: dict[str, Any],
        tenant_id: str,
        role: str,
        expires_in_days: int,
        max_uses: int,
    ) -> dict[str, Any]:
        if role not in {"member", "viewer"}:
            raise ValueError("An open invite link can only grant member or viewer access.")
        if not 1 <= int(expires_in_days) <= 30:
            raise ValueError("Choose an expiry between 1 and 30 days.")
        if not 1 <= int(max_uses) <= 100:
            raise ValueError("Choose between 1 and 100 uses.")
        if not self._is_workspace_admin(actor, tenant_id):
            raise PermissionError("Only a workspace administrator can create invite links.")
        raw = secrets.token_urlsafe(24)

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            tenant = next((t for t in state["tenants"] if t["tenant_id"] == tenant_id), None)
            if not tenant:
                raise KeyError("Tenant workspace not found.")
            link = {
                "link_id": f"jl_{uuid.uuid4().hex[:10]}",
                "tenant_id": tenant_id,
                "role": role,
                "token_hash": _token_digest(raw),
                "token": raw,
                "created_by": actor.get("user_id") or "",
                "created_at": datetime.now(UTC).isoformat(),
                "expires_at": (datetime.now(UTC) + timedelta(days=int(expires_in_days))).isoformat(),
                "max_uses": int(max_uses),
                "use_count": 0,
            }
            state.setdefault("join_links", []).append(link)
            commit()
            return self._public_join_link(link)

        return await self._mutate(update)

    async def list_join_links(self, *, actor: dict[str, Any], tenant_id: str) -> list[dict[str, Any]]:
        if not self._is_workspace_admin(actor, tenant_id):
            raise PermissionError("Only a workspace administrator can view invite links.")
        state = await self._load()
        now = datetime.now(UTC).isoformat()
        return [
            self._public_join_link(link, now=now)
            for link in (state.get("join_links") or [])
            if link.get("tenant_id") == tenant_id
        ]

    async def delete_join_link(self, *, actor: dict[str, Any], tenant_id: str, link_id: str) -> None:
        if not self._is_workspace_admin(actor, tenant_id):
            raise PermissionError("Only a workspace administrator can delete invite links.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> None:
            before = len(state.get("join_links") or [])
            state["join_links"] = [
                link
                for link in (state.get("join_links") or [])
                if not (link.get("link_id") == link_id and link.get("tenant_id") == tenant_id)
            ]
            if len(state["join_links"]) == before:
                raise KeyError("Invite link not found.")
            commit()

        await self._mutate(update)

    def preview_join_link(self, state: dict[str, Any], raw_token: str) -> dict[str, Any]:
        link = self._join_link_by_token(state, raw_token)
        if not self._join_link_usable(link):
            raise ValueError("This invite link is invalid, expired, or has been used up.")
        assert link is not None
        tenant = next((t for t in state["tenants"] if t["tenant_id"] == link.get("tenant_id")), {})
        remaining = int(link.get("max_uses") or 0) - int(link.get("use_count") or 0)
        return {
            "workspace": tenant.get("name") or link.get("tenant_id") or "",
            "role": link.get("role") or "member",
            "expires_at": link.get("expires_at") or "",
            "remaining_uses": remaining,
        }

    async def preview_join_link_token(self, raw_token: str) -> dict[str, Any]:
        state = await self._load()
        return self.preview_join_link(state, raw_token)

    async def redeem_join_link(self, *, actor: dict[str, Any], token: str) -> dict[str, Any]:
        if actor.get("role") == "pending":
            raise PermissionError("Account pending approval.")

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            link = self._join_link_by_token(state, token)
            if not self._join_link_usable(link):
                raise ValueError("This invite link is invalid, expired, or has been used up.")
            assert link is not None
            user = next((row for row in state["users"] if row["user_id"] == actor["user_id"]), None)
            if not user:
                raise PermissionError("Authentication required.")
            tenant_id = str(link.get("tenant_id") or "")
            if self._member_of(user, tenant_id):
                raise ValueError("You are already in this workspace.")
            taken = self._take_join_link(state, token)
            if taken is None:
                raise ValueError("This invite link is invalid, expired, or has been used up.")
            tids = list(user.get("tenant_ids") or [user.get("tenant_id")])
            tids.append(tenant_id)
            user["tenant_ids"] = tids
            roles = dict(user.get("tenant_roles") or {})
            roles[tenant_id] = taken.get("role") or "member"
            user["tenant_roles"] = roles
            commit()
            return {"status": "joined", "tenant_id": tenant_id, "role": taken.get("role") or "member"}

        return await self._mutate(update)

    def _join_link_by_token(self, state: dict[str, Any], raw_token: str) -> dict[str, Any] | None:
        if not raw_token:
            return None
        digest = _token_digest(raw_token)
        return next(
            (link for link in (state.get("join_links") or []) if link.get("token_hash") == digest),
            None,
        )

    def _join_link_usable(self, link: dict[str, Any] | None, *, now: str | None = None) -> bool:
        if not link:
            return False
        current = now or datetime.now(UTC).isoformat()
        if str(link.get("expires_at") or "") <= current:
            return False
        return int(link.get("use_count") or 0) < int(link.get("max_uses") or 0)

    def _take_join_link(self, state: dict[str, Any], raw_token: str) -> dict[str, Any] | None:
        link = self._join_link_by_token(state, raw_token)
        if not self._join_link_usable(link):
            return None
        assert link is not None
        link["use_count"] = int(link.get("use_count") or 0) + 1
        return link

    @staticmethod
    def _public_join_link(link: dict[str, Any], *, now: str | None = None) -> dict[str, Any]:
        current = now or datetime.now(UTC).isoformat()
        return {
            "link_id": link.get("link_id"),
            "role": link.get("role") or "member",
            "expires_at": link.get("expires_at") or "",
            "expired": str(link.get("expires_at") or "") <= current,
            "max_uses": int(link.get("max_uses") or 0),
            "use_count": int(link.get("use_count") or 0),
            "created_at": link.get("created_at") or "",
            "token": link.get("token") or "",
        }

    @staticmethod
    def _verified_invitee(state: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any] | None:
        # Re-read on each transaction retry; the session snapshot may be stale.
        user = next((u for u in state["users"] if u["user_id"] == actor["user_id"]), None)
        if not user or user.get("email_verified") is not True or not user.get("email"):
            return None
        return user

    def _incoming_invites(self, state: dict[str, Any], actor: dict[str, Any]) -> list[dict[str, Any]]:
        user = self._verified_invitee(state, actor)
        if user is None:
            return []
        now = datetime.now(UTC).isoformat()
        email = user["email"].lower()
        rows: list[dict[str, Any]] = []
        for invite in state.get("invitations") or []:
            if str(invite.get("email") or "").lower() != email:
                continue
            if invite.get("accepted_at") or invite.get("declined_at"):
                continue
            if str(invite.get("expires_at") or "") <= now:
                continue
            tenant_id = str(invite.get("tenant_id") or "")
            if self._member_of(user, tenant_id):
                continue
            tenant = next((t for t in state.get("tenants") or [] if t.get("tenant_id") == tenant_id), {})
            inviter = next(
                (u for u in state.get("users") or [] if u.get("user_id") == invite.get("invited_by")),
                {},
            )
            rows.append(
                {
                    "invite_id": invite.get("invite_id"),
                    "tenant_id": tenant_id,
                    "workspace": tenant.get("name") or tenant_id,
                    "role": invite.get("role") or "member",
                    "inviter": inviter.get("display_name") or inviter.get("username") or "",
                    "expires_at": invite.get("expires_at") or "",
                    "created_at": invite.get("created_at") or "",
                }
            )
        return rows

    async def respond_invite(
        self,
        *,
        actor: dict[str, Any],
        invite_id: str,
        accept: bool,
        reason: str = "",
    ) -> dict[str, Any]:

        def update(state: dict[str, Any], commit: Callable[[], None]) -> dict[str, Any]:
            user = self._verified_invitee(state, actor)
            if user is None:
                raise PermissionError("Verify your email before responding to invitations.")
            invite = next(
                (row for row in state.get("invitations") or [] if row.get("invite_id") == invite_id),
                None,
            )
            if not invite:
                raise KeyError("Invitation not found.")
            if str(invite.get("email") or "").lower() != user["email"].lower():
                raise PermissionError("This invitation is for a different account.")
            if invite.get("accepted_at") or invite.get("declined_at"):
                raise ValueError("This invitation has already been answered.")
            if str(invite.get("expires_at") or "") <= datetime.now(UTC).isoformat():
                raise ValueError("This invitation has expired.")
            tenant_id = str(invite.get("tenant_id") or "")
            if accept:
                if not self._member_of(user, tenant_id):
                    tids = list(user.get("tenant_ids") or [user.get("tenant_id")])
                    tids.append(tenant_id)
                    user["tenant_ids"] = tids
                    roles = dict(user.get("tenant_roles") or {})
                    roles[tenant_id] = invite.get("role") or "member"
                    user["tenant_roles"] = roles
                if user.get("role") == "pending":
                    user["role"] = "member"
                invite["accepted_at"] = datetime.now(UTC).isoformat()
            else:
                invite["declined_at"] = datetime.now(UTC).isoformat()
                invite["decline_reason"] = reason.strip()[:280]
            commit()
            return {"status": "accepted" if accept else "declined", "tenant_id": tenant_id}

        return await self._mutate(update)

    async def request_password_code(self, account: str) -> tuple[dict[str, Any], str]:
        clean = account.strip()

        def update(state: dict[str, Any], commit: Callable[[], None]) -> tuple[dict[str, Any], str]:
            user = next(
                (
                    row
                    for row in state.get("users") or []
                    if row.get("username", "").lower() == clean.lower()
                    or row.get("email", "").lower() == clean.lower()
                ),
                None,
            )
            if user is None or not user.get("is_active", True):
                raise KeyError("No account matches that username or email.")
            if not user.get("email"):
                raise ValueError("This account has no email address.")
            reset = dict(user.get("password_reset") or {})
            sent_at = reset.get("sent_at") or ""
            if sent_at:
                elapsed = (datetime.now(UTC) - datetime.fromisoformat(sent_at)).total_seconds()
                if elapsed < 60:
                    raise PermissionError(f"Wait {int(60 - elapsed)} seconds before requesting another code.")
            code = f"{secrets.randbelow(1_000_000):06d}"
            user["password_reset"] = {
                "hash": hashlib.sha256(f"{user['user_id']}:{code}".encode()).hexdigest(),
                "sent_at": datetime.now(UTC).isoformat(),
                "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
            }
            commit()
            return user, code

        return await self._mutate(update)

    async def consume_password_code(
        self, *, account: str, code: str, new_password: str | None
    ) -> tuple[dict[str, Any], str]:
        clean = account.strip()

        def update(state: dict[str, Any], commit: Callable[[], None]) -> tuple[dict[str, Any], str]:
            user = next(
                (
                    row
                    for row in state.get("users") or []
                    if row.get("username", "").lower() == clean.lower()
                    or row.get("email", "").lower() == clean.lower()
                ),
                None,
            )
            if user is None:
                raise KeyError("No account matches that username or email.")
            reset = dict(user.get("password_reset") or {})
            if access_state(user) != "active":
                expected = reset.get("hash") or ""
                expires = reset.get("expires_at") or ""
                digest = hashlib.sha256(f"{user['user_id']}:{code.strip()}".encode()).hexdigest()
                code_ok = bool(
                    expected
                    and expires > datetime.now(UTC).isoformat()
                    and hmac.compare_digest(expected, digest)
                )
                if code_ok:
                    raise AccessBlocked(
                        describe_access(state, user, None, implicit_appeal=True) or {
                            "code": "access_blocked",
                            "scope": "user",
                            "status": access_state(user),
                            "message": "This account is disabled.",
                        }
                    )
                raise PermissionError("This account is disabled.")
            expected = reset.get("hash") or ""
            expires = reset.get("expires_at") or ""
            if not expected or expires <= datetime.now(UTC).isoformat():
                raise ValueError("That code has expired. Request a new one.")
            digest = hashlib.sha256(f"{user['user_id']}:{code.strip()}".encode()).hexdigest()
            if not hmac.compare_digest(expected, digest):
                reset["failed_attempts"] = int(reset.get("failed_attempts") or 0) + 1
                if reset["failed_attempts"] >= 5:
                    reset.pop("hash", None)
                user["password_reset"] = reset
                commit()
                raise ValueError("That code is not correct.")
            if new_password:
                min_pw = max(6, int(state.get("min_password_length", 6)))
                if len(new_password) < min_pw:
                    raise ValueError(f"Password must be at least {min_pw} characters.")
                user["password_hash"] = hash_password(new_password)
            elif not user.get("password_hash"):
                raise ValueError("Set a password to sign in. This account does not have one yet.")
            user["password_reset"] = {}
            user["email_verified"] = True
            token = self._issue_session(state, user, remember_me=True)
            commit()
            public = self._public_user(user)
            return public, token

        return await self._mutate(update)
