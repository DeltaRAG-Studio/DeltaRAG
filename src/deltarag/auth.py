from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from deltarag.storage.base import StorageBackend

RoleType = Literal["admin", "member", "viewer", "pending"]

RBAC_PERMISSIONS: dict[str, set[str]] = {
    "admin": {
        "settings:write",
        "users:manage",
        "tenants:manage",
        "collections:write",
        "docs:write",
        "docs:read",
        "chat:use",
    },
    "member": {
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

    def __init__(self, storage: StorageBackend, *, session_ttl_hours: int = 168) -> None:
        self.storage = storage
        self.session_ttl_hours = session_ttl_hours
        self._lock = asyncio.Lock()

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
            "allow_open_signup": True,
            "default_signup_role": "member",
            "min_password_length": 6,
            "session_ttl_hours": self.session_ttl_hours,
            "allowed_email_domains": [],
            "allow_workspace_creation": True,
        }

    async def _load(self) -> dict[str, Any]:
        row = await self.storage.get_setting(RBAC_STATE_KEY)
        if not row:
            return self._empty_state()
        data, _ = row
        if not isinstance(data, dict) or "tenants" not in data:
            return self._empty_state()
        return data

    async def _save(self, state: dict[str, Any]) -> None:
        await self.storage.put_setting(RBAC_STATE_KEY, state)

    @staticmethod
    def _public_user(u: dict[str, Any]) -> dict[str, Any]:
        return {
            "user_id": u["user_id"],
            "email": u["email"],
            "username": u["username"],
            "role": u["role"],
            "tenant_id": u["tenant_id"],
            "tenant_ids": list(u.get("tenant_ids") or [u["tenant_id"]]),
            "avatar_color": u.get("avatar_color", "#18181b"),
            "is_active": bool(u.get("is_active", True)),
            "permissions": sorted(RBAC_PERMISSIONS.get(u["role"], set())),
            "created_at": u.get("created_at", ""),
        }

    async def get_status(self, raw_token: str | None = None) -> dict[str, Any]:
        state = await self._load()
        user_view = None
        active_tenant = state["tenants"][0] if state["tenants"] else None

        if raw_token:
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token))
            if sess and sess.get("expires_at", "") > datetime.now(UTC).isoformat():
                u = next((x for x in state["users"] if x["user_id"] == sess["user_id"]), None)
                if u and u.get("is_active", True):
                    user_view = self._public_user(u)
                    tid = sess.get("tenant_id") or u["tenant_id"]
                    found_t = next((t for t in state["tenants"] if t["tenant_id"] == tid), None)
                    if found_t:
                        active_tenant = found_t
                        user_view["tenant_id"] = tid

        return {
            "initialized": len(state["users"]) > 0,
            "total_users": len(state["users"]),
            "total_tenants": len(state["tenants"]),
            "allow_open_signup": bool(state.get("allow_open_signup", True)),
            "default_signup_role": state.get("default_signup_role", "member"),
            "min_password_length": int(state.get("min_password_length", 6)),
            "session_ttl_hours": int(state.get("session_ttl_hours", self.session_ttl_hours)),
            "allowed_email_domains": list(state.get("allowed_email_domains") or []),
            "allow_workspace_creation": bool(state.get("allow_workspace_creation", True)),
            "current_user": user_view,
            "active_tenant": active_tenant,
            "tenants": [
                t
                for t in state["tenants"]
                if (
                    user_view is None
                    or user_view["role"] == "admin"
                    or t["tenant_id"] in user_view["tenant_ids"]
                )
            ],
        }

    async def resolve_session(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token:
            return None
        status = await self.get_status(raw_token)
        return status["current_user"]

    async def register(
        self,
        *,
        email: str,
        username: str,
        password: str,
        tenant_name: str = "",
    ) -> tuple[dict[str, Any], str]:
        clean_email = email.strip().lower()
        clean_user = username.strip()
        if not clean_email or "@" not in clean_email:
            raise ValueError("Please provide a valid email address.")
        if len(clean_user) < 2:
            raise ValueError("Username must be at least 2 characters.")
        if len(password) < 6:
            raise ValueError("Password must be at least 6 characters.")

        async with self._lock:
            state = await self._load()
            if any(u["email"] == clean_email for u in state["users"]):
                raise ValueError("An account with this email already exists.")

            is_first_user = len(state["users"]) == 0
            min_pw = max(6, int(state.get("min_password_length", 6)))
            if len(password) < min_pw:
                raise ValueError(f"Password must be at least {min_pw} characters.")

            if not is_first_user and not state.get("allow_open_signup", True):
                raise PermissionError("Open signup is disabled by the workspace administrator.")

            allowed_domains = [
                str(d).strip().lower().lstrip("@")
                for d in (state.get("allowed_email_domains") or [])
                if str(d).strip()
            ]
            if not is_first_user and allowed_domains:
                domain = clean_email.split("@", 1)[-1]
                if domain not in allowed_domains:
                    raise PermissionError(
                        f"Registration is restricted to allowed domains: {', '.join(allowed_domains)}"
                    )

            now = datetime.now(UTC)
            now_iso = now.isoformat()
            ttl_hours = max(1, int(state.get("session_ttl_hours", self.session_ttl_hours)))

            if is_first_user:
                role: RoleType = "admin"
                tenant_id = "default"
                if tenant_name.strip() and state["tenants"]:
                    state["tenants"][0]["name"] = tenant_name.strip()[:60]
            else:
                role = state.get("default_signup_role", "member")
                if tenant_name.strip() and state.get("allow_workspace_creation", True):
                    slug = (
                        re.sub(r"[^a-z0-9-]+", "-", tenant_name.strip().lower()).strip("-")
                        or f"ws-{uuid.uuid4().hex[:6]}"
                    )
                    tenant_id = f"tn_{uuid.uuid4().hex[:10]}"
                    state["tenants"].append(
                        {
                            "tenant_id": tenant_id,
                            "name": tenant_name.strip()[:60],
                            "slug": slug[:40],
                            "plan": "team",
                            "created_at": now_iso,
                        }
                    )
                else:
                    tenant_id = "default"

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
            }
            state["users"].append(user_rec)

            raw_token = secrets.token_urlsafe(32)
            state.setdefault("sessions", {})[_token_digest(raw_token)] = {
                "user_id": user_id,
                "tenant_id": tenant_id,
                "created_at": now_iso,
                "expires_at": (now + timedelta(hours=ttl_hours)).isoformat(),
            }
            await self._save(state)
            return self._public_user(user_rec), raw_token

    async def login(
        self, *, email: str, password: str, remember_me: bool = True
    ) -> tuple[dict[str, Any], str]:
        clean_email = email.strip().lower()
        async with self._lock:
            state = await self._load()
            user_rec = next((u for u in state["users"] if u["email"] == clean_email), None)
            if not user_rec or not verify_password(password, user_rec.get("password_hash", "")):
                raise ValueError("Invalid email or password.")
            if not user_rec.get("is_active", True):
                raise PermissionError("This account has been deactivated by an administrator.")

            now = datetime.now(UTC)
            base_ttl = max(1, int(state.get("session_ttl_hours", self.session_ttl_hours)))
            ttl_hours = base_ttl if remember_me else min(24, base_ttl)
            raw_token = secrets.token_urlsafe(32)
            state.setdefault("sessions", {})[_token_digest(raw_token)] = {
                "user_id": user_rec["user_id"],
                "tenant_id": user_rec["tenant_id"],
                "created_at": now.isoformat(),
                "expires_at": (now + timedelta(hours=ttl_hours)).isoformat(),
            }
            await self._save(state)
            return self._public_user(user_rec), raw_token

    async def logout(self, raw_token: str | None) -> None:
        if not raw_token:
            return
        async with self._lock:
            state = await self._load()
            sessions = state.get("sessions") or {}
            if sessions.pop(_token_digest(raw_token), None) is not None:
                await self._save(state)

    async def create_tenant(
        self, *, name: str, plan: str = "team", owner_user_id: str | None = None
    ) -> dict[str, Any]:
        clean = name.strip()
        if len(clean) < 2:
            raise ValueError("Tenant workspace name must be at least 2 characters.")
        async with self._lock:
            state = await self._load()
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
            await self._save(state)
            return tenant

    async def switch_tenant(self, raw_token: str, tenant_id: str) -> dict[str, Any]:
        async with self._lock:
            state = await self._load()
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token))
            if not sess:
                raise PermissionError("Authentication required.")
            user_rec = next((u for u in state["users"] if u["user_id"] == sess["user_id"]), None)
            if not user_rec:
                raise PermissionError("User not found.")
            tenant = next((t for t in state["tenants"] if t["tenant_id"] == tenant_id), None)
            if not tenant:
                raise KeyError("Tenant not found.")
            if user_rec["role"] != "admin" and tenant_id not in (
                user_rec.get("tenant_ids") or [user_rec["tenant_id"]]
            ):
                raise PermissionError("You do not belong to this tenant workspace.")
            sess["tenant_id"] = tenant_id
            user_rec["tenant_id"] = tenant_id
            await self._save(state)
            return tenant

    async def list_users(self) -> list[dict[str, Any]]:
        state = await self._load()
        return [self._public_user(u) for u in state["users"]]

    async def update_user(
        self,
        user_id: str,
        *,
        role: RoleType | None = None,
        is_active: bool | None = None,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            state = await self._load()
            target = next((u for u in state["users"] if u["user_id"] == user_id), None)
            if not target:
                raise KeyError("User not found.")
            if role is not None:
                if role not in RBAC_PERMISSIONS:
                    raise ValueError(f"Invalid role: {role}")
                # Prevent demoting the last active admin
                if target["role"] == "admin" and role != "admin":
                    other_admins = [
                        u
                        for u in state["users"]
                        if u["user_id"] != user_id
                        and u["role"] == "admin"
                        and u.get("is_active", True)
                    ]
                    if not other_admins:
                        raise ValueError("Cannot demote the last remaining workspace admin.")
                target["role"] = role
            if is_active is not None:
                if target["role"] == "admin" and not is_active:
                    other_admins = [
                        u
                        for u in state["users"]
                        if u["user_id"] != user_id
                        and u["role"] == "admin"
                        and u.get("is_active", True)
                    ]
                    if not other_admins:
                        raise ValueError("Cannot deactivate the last remaining admin.")
                target["is_active"] = is_active
            if tenant_id is not None:
                if not any(t["tenant_id"] == tenant_id for t in state["tenants"]):
                    raise KeyError("Tenant not found.")
                target["tenant_id"] = tenant_id
                tids = list(target.get("tenant_ids") or [])
                if tenant_id not in tids:
                    tids.append(tenant_id)
                target["tenant_ids"] = tids
            await self._save(state)
            return self._public_user(target)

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
        async with self._lock:
            state = await self._load()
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
            await self._save(state)
            return {
                "allow_open_signup": bool(state.get("allow_open_signup", True)),
                "default_signup_role": state.get("default_signup_role", "member"),
                "min_password_length": int(state.get("min_password_length", 6)),
                "session_ttl_hours": int(state.get("session_ttl_hours", self.session_ttl_hours)),
                "allowed_email_domains": list(state.get("allowed_email_domains") or []),
                "allow_workspace_creation": bool(state.get("allow_workspace_creation", True)),
            }
