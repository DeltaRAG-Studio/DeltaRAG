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
            "collection_tenants": {"default": "default"},
            "conversation_tenants": {},
            "conversation_owners": {},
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
            "tenant_ids": list(u.get("tenant_ids") or [u["tenant_id"]]),
            "tenant_roles": dict(u.get("tenant_roles") or {}),
            "avatar_color": u.get("avatar_color", "#18181b"),
            "avatar_url": u.get("avatar_url") or "",
            "bio": u.get("bio") or "",
            "title": u.get("title") or "",
            "is_active": bool(u.get("is_active", True)),
            "permissions": sorted(RBAC_PERMISSIONS.get(eff_role, set())),
            "created_at": u.get("created_at", ""),
        }

    async def get_status(self, raw_token: str | None = None) -> dict[str, Any]:
        state = await self._load()
        initialized = len(state["users"]) > 0
        user_view = None
        active_tenant = state["tenants"][0] if (state["tenants"] and not initialized) else None
        tenants_by_id = {t["tenant_id"]: t for t in state["tenants"]}

        if raw_token:
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token))
            if sess and sess.get("expires_at", "") > datetime.now(UTC).isoformat():
                u = next((x for x in state["users"] if x["user_id"] == sess["user_id"]), None)
                if u and u.get("is_active", True):
                    allowed_tids = (
                        list(tenants_by_id.keys())
                        if u.get("role") == "admin"
                        else [
                            t
                            for t in (u.get("tenant_ids") or [u.get("tenant_id")])
                            if t in tenants_by_id
                        ]
                    )
                    if allowed_tids:
                        sess_tid = sess.get("tenant_id") or u.get("tenant_id")
                        eff_tid = sess_tid if sess_tid in allowed_tids else allowed_tids[0]
                        active_tenant = tenants_by_id[eff_tid]
                        user_view = self._public_user(u, active_tenant_id=eff_tid)

        col_map = dict(state.get("collection_tenants") or {})
        col_map.setdefault("default", "default")
        users_all = state.get("users") or []

        def _enrich_tenant(t: dict[str, Any]) -> dict[str, Any]:
            tid = t["tenant_id"]
            member_count = sum(
                1
                for u in users_all
                if u.get("role") == "admin"
                or tid in (u.get("tenant_ids") or [u.get("tenant_id")])
            )
            collection_count = sum(1 for owner_tid in col_map.values() if owner_tid == tid)
            return {
                **t,
                "member_count": member_count,
                "collection_count": max(1 if tid == "default" else 0, collection_count),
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
            "allow_open_signup": bool(state.get("allow_open_signup", True)),
            "default_signup_role": state.get("default_signup_role", "member"),
            "min_password_length": int(state.get("min_password_length", 6)),
            "session_ttl_hours": int(state.get("session_ttl_hours", self.session_ttl_hours)),
            "allowed_email_domains": list(state.get("allowed_email_domains") or []),
            "allow_workspace_creation": bool(state.get("allow_workspace_creation", True)),
            "current_user": user_view,
            "active_tenant": enriched_active,
            "tenants": enriched_tenants,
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

    async def update_tenant(
        self,
        tenant_id: str,
        *,
        name: str | None = None,
        plan: str | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            state = await self._load()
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
            await self._save(state)
            return tenant

    async def delete_tenant(self, tenant_id: str) -> dict[str, Any]:
        if tenant_id == "default":
            raise ValueError("Cannot delete the default workspace.")
        async with self._lock:
            state = await self._load()
            target = next((t for t in state["tenants"] if t["tenant_id"] == tenant_id), None)
            if not target:
                raise KeyError("Tenant workspace not found.")
            if len(state["tenants"]) <= 1:
                raise ValueError("Cannot delete the last remaining workspace.")
            state["tenants"] = [t for t in state["tenants"] if t["tenant_id"] != tenant_id]
            fallback_id = state["tenants"][0]["tenant_id"]
            user_fallback_by_id: dict[str, str] = {}
            for u in state["users"]:
                tids = [tid for tid in (u.get("tenant_ids") or []) if tid != tenant_id]
                if not tids:
                    tids = [fallback_id]
                u["tenant_ids"] = tids
                if u.get("tenant_id") == tenant_id:
                    u["tenant_id"] = tids[0]
                if isinstance(u.get("tenant_roles"), dict):
                    u["tenant_roles"].pop(tenant_id, None)
                user_fallback_by_id[u["user_id"]] = u["tenant_id"]
            for sess in (state.get("sessions") or {}).values():
                if sess.get("tenant_id") == tenant_id:
                    sess["tenant_id"] = user_fallback_by_id.get(
                        sess.get("user_id", ""), fallback_id
                    )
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

            await self._save(state)
            return {
                "deleted": tenant_id,
                "name": target["name"],
                "removed_collections": removed_cols,
                "removed_conversations": removed_convs,
            }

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
    ) -> dict[str, Any]:
        async with self._lock:
            state = await self._load()
            sess = (state.get("sessions") or {}).get(_token_digest(raw_token))
            if not sess or sess.get("expires_at", "") <= datetime.now(UTC).isoformat():
                raise PermissionError("Authentication required.")
            target = next((u for u in state["users"] if u["user_id"] == sess["user_id"]), None)
            if not target or not target.get("is_active", True):
                raise PermissionError("User not found or deactivated.")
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
            await self._save(state)
            tid = sess.get("tenant_id") or target["tenant_id"]
            return self._public_user(target, active_tenant_id=tid)

    async def change_password(
        self,
        raw_token: str,
        *,
        current_password: str,
        new_password: str,
        revoke_other_sessions: bool = False,
    ) -> dict[str, Any]:
        async with self._lock:
            state = await self._load()
            digest = _token_digest(raw_token)
            sess = (state.get("sessions") or {}).get(digest)
            if not sess or sess.get("expires_at", "") <= datetime.now(UTC).isoformat():
                raise PermissionError("Authentication required.")
            target = next((u for u in state["users"] if u["user_id"] == sess["user_id"]), None)
            if not target or not target.get("is_active", True):
                raise PermissionError("User not found or deactivated.")
            if not verify_password(current_password, target.get("password_hash", "")):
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
            await self._save(state)
            return {"ok": True, "revoked_sessions": revoked}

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

        async with self._lock:
            state = await self._load()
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
            state["users"].append(user_rec)
            await self._save(state)
            return self._public_user(user_rec)

    async def update_user(
        self,
        user_id: str,
        *,
        role: RoleType | None = None,
        is_active: bool | None = None,
        tenant_id: str | None = None,
        tenant_ids: list[str] | None = None,
        tenant_roles: dict[str, RoleType] | None = None,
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
                if not is_active:
                    # Revoke active sessions of deactivated user immediately
                    sessions = state.get("sessions") or {}
                    state["sessions"] = {
                        k: v for k, v in sessions.items() if v.get("user_id") != user_id
                    }
            valid_tids = {t["tenant_id"] for t in state["tenants"]}
            if tenant_ids is not None:
                cleaned = [tid for tid in dict.fromkeys(tenant_ids) if tid in valid_tids]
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
            # Clamp active sessions for non-admin users (including newly demoted admins)
            if target.get("role") != "admin":
                member_tids = list(target.get("tenant_ids") or [target.get("tenant_id")])
                for sess in (state.get("sessions") or {}).values():
                    if sess.get("user_id") == user_id and sess.get("tenant_id") not in member_tids:
                        sess["tenant_id"] = member_tids[0]
            await self._save(state)
            return self._public_user(target)

    async def delete_user(self, user_id: str, *, actor_user_id: str | None = None) -> dict[str, Any]:
        if actor_user_id and user_id == actor_user_id:
            raise ValueError("You cannot delete your own account.")
        async with self._lock:
            state = await self._load()
            target = next((u for u in state["users"] if u["user_id"] == user_id), None)
            if not target:
                raise KeyError("User not found.")
            if target.get("role") == "admin":
                other_admins = [
                    u
                    for u in state["users"]
                    if u["user_id"] != user_id
                    and u.get("role") == "admin"
                    and u.get("is_active", True)
                ]
                if not other_admins:
                    raise ValueError("Cannot delete the last remaining active admin.")
            state["users"] = [u for u in state["users"] if u["user_id"] != user_id]
            sessions = state.get("sessions") or {}
            state["sessions"] = {
                k: v for k, v in sessions.items() if v.get("user_id") != user_id
            }
            await self._save(state)
            return {"deleted": user_id, "username": target["username"]}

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
        async with self._lock:
            state = await self._load()
            col_map = dict(state.get("collection_tenants") or {})
            col_map.setdefault("default", "default")
            col_map[collection_name] = tenant_id
            state["collection_tenants"] = col_map
            await self._save(state)

    async def rename_collection(self, old_name: str, new_name: str) -> None:
        if old_name == new_name:
            return
        async with self._lock:
            state = await self._load()
            col_map = dict(state.get("collection_tenants") or {})
            owner = col_map.pop(old_name, None)
            if owner is not None:
                col_map[new_name] = owner
            state["collection_tenants"] = col_map
            await self._save(state)

    async def unassign_collection(self, collection_name: str) -> None:
        async with self._lock:
            state = await self._load()
            col_map = dict(state.get("collection_tenants") or {})
            if col_map.pop(collection_name, None) is not None:
                state["collection_tenants"] = col_map
                await self._save(state)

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
        async with self._lock:
            state = await self._load()
            conv_map = dict(state.get("conversation_tenants") or {})
            conv_map[conversation_id] = tenant_id
            state["conversation_tenants"] = conv_map
            if user_id:
                owner_map = dict(state.get("conversation_owners") or {})
                owner_map[conversation_id] = user_id
                state["conversation_owners"] = owner_map
            await self._save(state)

    async def unassign_conversation(self, conversation_id: str) -> None:
        async with self._lock:
            state = await self._load()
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
                await self._save(state)
