from __future__ import annotations

import base64
import json
import logging
import platform
import secrets
import shutil
import tempfile
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from deltarag import __version__
from deltarag.auth import SESSION_COOKIE_NAME, RoleType, has_permission
from deltarag.config import load_config
from deltarag.engine.chat_engine import (
    AVAILABLE_SKILLS,
    encode_image_data_uri,
    list_all_chat_skills,
    list_all_chat_tools,
    suggested_models_for_config,
)
from deltarag.engine.demo_seed import list_sample_datasets
from deltarag.engine.service import DeltaRAGService
from deltarag.models import (
    ChunkRecord,
    CollectionInfo,
    CustomSkillCreateRequest,
    CustomSkillView,
    DeleteReceipt,
    DiffReceipt,
    DocLineage,
    DocVersion,
    ExternalMcpServerCreateRequest,
    ExternalMcpServerView,
    FetchModelsRequest,
    FetchModelsResponse,
    FusionMode,
    SearchLatencyMode,
    SearchResponse,
    SearchTemporalMode,
    SystemHealth,
    SystemSettingsResponse,
    SystemSettingsUpdateRequest,
    TestConnectionRequest,
    TestConnectionResponse,
    VersionCompareResult,
)


class ToggleEnabledRequest(BaseModel):
    enabled: bool


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    username: str = Field(min_length=2, max_length=48)
    password: str = Field(min_length=6, max_length=128)
    tenant_name: str = ""


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=128)
    remember_me: bool = True


class CreateTenantRequest(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    plan: str = "team"


class UpdateTenantRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=60)
    plan: str | None = None


class SwitchTenantRequest(BaseModel):
    tenant_id: str = Field(min_length=1)


class UpdateProfileRequest(BaseModel):
    username: str | None = Field(default=None, min_length=2, max_length=48)
    bio: str | None = Field(default=None, max_length=280)
    title: str | None = Field(default=None, max_length=64)
    avatar_color: str | None = Field(default=None, max_length=16)
    avatar_url: str | None = Field(default=None, max_length=300)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)
    revoke_other_sessions: bool = False


class AdminCreateUserRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    username: str = Field(min_length=2, max_length=48)
    password: str = Field(min_length=6, max_length=128)
    role: RoleType = "member"
    tenant_ids: list[str] = Field(default_factory=list)
    tenant_roles: dict[str, RoleType] = Field(default_factory=dict)


class AdminUpdateUserRequest(BaseModel):
    role: RoleType | None = None
    is_active: bool | None = None
    tenant_id: str | None = None
    tenant_ids: list[str] | None = None
    tenant_roles: dict[str, RoleType] | None = None


class AdminPolicyUpdateRequest(BaseModel):
    allow_open_signup: bool | None = None
    default_signup_role: str | None = None
    min_password_length: int | None = None
    session_ttl_hours: int | None = None
    allowed_email_domains: list[str] | None = None
    allow_workspace_creation: bool | None = None


class CreateCollectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    description: str = ""


class UpsertTextRequest(BaseModel):
    external_id: str = Field(min_length=1)
    title: str | None = None
    content: str = Field(min_length=1)
    source_format: str = "md"
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    async_embed: bool = False


class SearchRequest(BaseModel):
    query: str = ""
    temporal_mode: SearchTemporalMode = "latest"
    latency_mode: SearchLatencyMode = "accurate"
    fusion_mode: FusionMode = "rrf"
    tree_boost_enabled: bool = True
    at_time: datetime | None = None
    at_tx_time: datetime | None = None
    top_k: int = Field(default=5, ge=1, le=30)


class CreateConversationRequest(BaseModel):
    collection_name: str = "default"
    title: str = "New Chat"
    model: str = ""


class UpdateConversationRequest(BaseModel):
    title: str | None = None
    model: str | None = None
    collection_name: str | None = None


def _resolve_harness_config_paths() -> dict[str, Path]:
    home = Path.home()
    sys_name = platform.system()
    if sys_name == "Darwin":
        claude_desktop = (
            home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        )
    elif sys_name == "Windows":
        claude_desktop = home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
    else:
        claude_desktop = home / ".config" / "Claude" / "claude_desktop_config.json"

    return {
        "cursor": home / ".cursor" / "mcp.json",
        "claude_desktop": claude_desktop,
        "windsurf": home / ".codeium" / "windsurf" / "mcp_config.json",
        "cline": home / ".cline" / "mcp_settings.json",
    }


def create_app(service: DeltaRAGService | None = None) -> FastAPI:
    svc = service or DeltaRAGService(load_config())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await svc.start()
        try:
            yield
        finally:
            await svc.stop()

    app = FastAPI(
        title="DeltaRAG API",
        version=__version__,
        description="LLM-Free Incremental Multimodal RAG Engine with Three-Partition Bi-Temporal Isolation",
        lifespan=lifespan,
    )
    app.state.service = svc

    app.add_middleware(
        CORSMiddleware,
        allow_origins=svc.cfg.server.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # --- System, Encrypted Settings & MCP Config ---

    async def _require_settings_access(request: Request) -> None:
        admin_token = svc.cfg.server.resolved_admin_token()
        if admin_token:
            supplied = request.headers.get("X-DeltaRAG-Admin-Token", "").strip()
            if not supplied:
                auth_header = request.headers.get("Authorization", "")
                if auth_header.lower().startswith("bearer "):
                    supplied = auth_header[7:].strip()
            if not supplied or not secrets.compare_digest(supplied, admin_token):
                raise HTTPException(
                    status_code=401,
                    detail="Admin token required. Provide X-DeltaRAG-Admin-Token header.",
                )
            return

        # Without an admin token, settings are only reachable when the server is bound to
        # loopback. `request.client.host` is deliberately NOT used as a trust signal: behind
        # a reverse proxy it reports the proxy address (usually 127.0.0.1), which would make
        # this check pass for every internet caller.
        if not svc.cfg.server.is_loopback_bound():
            raise HTTPException(
                status_code=403,
                detail=(
                    "Remote access to /api/v1/system/settings is blocked unless "
                    "DELTARAG_ADMIN_TOKEN is configured."
                ),
            )

        # When multi-tenant RBAC is initialized, enforce platform admin (global role) on global settings APIs
        status = await svc.rbac.get_status(_extract_session_token(request))
        if status["initialized"]:
            user = status.get("current_user")
            if not user:
                raise HTTPException(status_code=401, detail="Authentication required.")
            if not has_permission(user["role"], "settings:write"):
                raise HTTPException(status_code=403, detail="Platform admin role required.")

    @app.get("/api/v1/system/health", response_model=SystemHealth)
    async def system_health(probe: bool = Query(default=False)) -> SystemHealth:
        return await svc.health(probe_embedder=probe)

    @app.get("/api/v1/system/infrastructure")
    async def system_infrastructure() -> list[dict[str, Any]]:
        return svc.infrastructure_status()

    @app.get("/api/v1/system/check-update")
    async def system_check_update() -> dict[str, Any]:
        import httpx

        repo_slug = "DeltaRAG-Studio/DeltaRAG"
        repo_url = f"https://github.com/{repo_slug}"
        releases_url = f"{repo_url}/releases"
        api_url = f"https://api.github.com/repos/{repo_slug}/releases/latest"

        def _parse_ver(v: str) -> tuple[int, ...]:
            cleaned = v.strip().lstrip("vV").split("-", 1)[0]
            parts: list[int] = []
            for p in cleaned.split("."):
                try:
                    parts.append(int(p))
                except ValueError:
                    parts.append(0)
            return tuple(parts) or (0,)

        try:
            async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
                resp = await client.get(
                    api_url,
                    headers={
                        "Accept": "application/vnd.github+json",
                        "User-Agent": f"DeltaRAG/{__version__}",
                    },
                )
            if resp.status_code == 404:
                return {
                    "status": "no_releases",
                    "current_version": __version__,
                    "latest_version": __version__,
                    "has_update": False,
                    "repo_url": repo_url,
                    "release_url": releases_url,
                    "release_name": "",
                    "published_at": "",
                    "detail": "No GitHub releases published yet.",
                }
            resp.raise_for_status()
            data = resp.json()
            tag = str(data.get("tag_name") or "").strip()
            latest = tag.lstrip("vV") or __version__
            has_update = _parse_ver(latest) > _parse_ver(__version__)
            return {
                "status": "ok",
                "current_version": __version__,
                "latest_version": latest,
                "has_update": has_update,
                "repo_url": repo_url,
                "release_url": str(data.get("html_url") or releases_url),
                "release_name": str(data.get("name") or tag),
                "published_at": str(data.get("published_at") or ""),
                "detail": "",
            }
        except Exception as exc:
            return {
                "status": "error",
                "current_version": __version__,
                "latest_version": __version__,
                "has_update": False,
                "repo_url": repo_url,
                "release_url": releases_url,
                "release_name": "",
                "published_at": "",
                "detail": str(exc)[:180],
            }

    # --- Multi-Tenant Auth & RBAC (OpenWebUI + WeKnora Hybrid) ---

    def _extract_session_token(request: Request) -> str | None:
        auth_h = request.headers.get("Authorization", "")
        if auth_h.lower().startswith("bearer "):
            return auth_h[7:].strip()
        cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if cookie:
            return cookie.strip()
        return None

    async def _require_admin_user(request: Request) -> dict[str, Any] | None:
        status = await svc.rbac.get_status(_extract_session_token(request))
        if not status["initialized"]:
            # Tenant and user administration must not be reachable anonymously. On a
            # loopback-only deployment this keeps the zero-config experience, but an
            # instance bound to a network interface must not be administered before the
            # first account exists.
            if not svc.cfg.server.is_loopback_bound():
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

    async def _resolve_tenant_context(
        request: Request, *, required_permission: str | None = None
    ) -> tuple[bool, str, dict[str, Any] | None, dict[str, Any] | None]:
        """Resolve (rbac_enabled, active_tenant_id, active_tenant, user) & enforce per-workspace role."""
        status = await svc.rbac.get_status(_extract_session_token(request))
        if not status["initialized"]:
            # Before the first account exists there is no RBAC state to enforce. Loopback-only
            # deployments keep the zero-config single-user experience intact. When the server is
            # bound to a network interface, writes are refused until an administrator registers,
            # so a reachable-but-uninitialized instance cannot be written to anonymously.
            if (
                required_permission
                and not required_permission.endswith(":read")
                and not svc.cfg.server.is_loopback_bound()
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

    async def _ensure_tenant_starter_collection(tenant: dict[str, Any]) -> CollectionInfo:
        tid = str(tenant["tenant_id"])
        if tid == "default":
            col = await svc.ensure_collection(
                "default", description="Default knowledge base", tenant_id="default"
            )
            await svc.rbac.assign_collection(col.name, "default")
            return col
        slug = str(tenant.get("slug") or tid).strip("-") or "workspace"
        base_name = f"{slug}-kb"
        existing_col = await svc.get_collection(base_name)
        candidate = base_name
        if existing_col and existing_col.tenant_id != tid:
            candidate = f"{slug}-{tid[-4:]}-kb"
        col = await svc.ensure_collection(
            candidate,
            description=f"Default knowledge base for {tenant.get('name', slug)}",
            tenant_id=tid,
        )
        await svc.rbac.assign_collection(col.name, tid)
        return col

    async def _get_collection_owner_tid(collection_name: str) -> str:
        col = await svc.get_collection(collection_name)
        if col is not None:
            return col.tenant_id
        return await svc.rbac.get_collection_owner(collection_name)

    async def _assert_collection_access(
        request: Request, collection_name: str, *, required_permission: str = "docs:read"
    ) -> str:
        rbac_active, active_tid, _, _ = await _resolve_tenant_context(
            request, required_permission=required_permission
        )
        if rbac_active:
            owner = await _get_collection_owner_tid(collection_name)
            if owner != active_tid:
                raise HTTPException(
                    status_code=403,
                    detail=f"Collection '{collection_name}' does not belong to the active workspace.",
                )
        return active_tid

    async def _assert_conversation_access(
        request: Request, conversation_id: str, *, required_permission: str = "chat:use"
    ) -> str:
        rbac_active, active_tid, _, user = await _resolve_tenant_context(
            request, required_permission=required_permission
        )
        if rbac_active:
            conv = await svc.storage.get_conversation(conversation_id)
            owner_tid = (
                conv.get("tenant_id", "default")
                if conv is not None
                else await svc.rbac.get_conversation_owner(conversation_id)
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
                    else (await svc.rbac.get_conversation_creator_map()).get(conversation_id, "")
                )
                if creator_uid and creator_uid != user["user_id"]:
                    raise HTTPException(
                        status_code=403,
                        detail="You do not have access to another member's private conversation.",
                    )
        return active_tid

    @app.get("/api/v1/auth/status")
    async def auth_status(request: Request) -> dict[str, Any]:
        return await svc.rbac.get_status(_extract_session_token(request))

    @app.post("/api/v1/auth/register")
    async def auth_register(
        req: RegisterRequest, response: Response, request: Request
    ) -> dict[str, Any]:
        status = await svc.rbac.get_status(_extract_session_token(request))
        if not status["initialized"] and not svc.cfg.server.is_loopback_bound():
            # Creating the first administrator on a network-bound instance requires the
            # one-time bootstrap token. Without it, whoever reaches the port first would
            # otherwise be granted admin. The token is accepted only while no user exists.
            expected = svc.cfg.server.resolved_bootstrap_token()
            supplied = request.headers.get("X-DeltaRAG-Bootstrap-Token", "").strip()
            if not expected:
                raise HTTPException(
                    status_code=401,
                    detail=(
                        "First-run registration is disabled while the server is bound to a "
                        "network interface. Set DELTARAG_BOOTSTRAP_TOKEN and supply it via the "
                        "X-DeltaRAG-Bootstrap-Token header, or initialize on loopback."
                    ),
                )
            if not supplied or not secrets.compare_digest(supplied, expected):
                raise HTTPException(
                    status_code=401,
                    detail="A valid X-DeltaRAG-Bootstrap-Token header is required.",
                )
        try:
            user, token = await svc.rbac.register(
                email=req.email,
                username=req.username,
                password=req.password,
                tenant_name=req.tenant_name,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=svc.cfg.server.resolved_cookie_secure(),
            max_age=svc.cfg.auth.session_ttl_hours * 3600,
        )
        return {"user": user, "token": token}

    @app.post("/api/v1/auth/login")
    async def auth_login(req: LoginRequest, response: Response) -> dict[str, Any]:
        try:
            user, token = await svc.rbac.login(
                email=req.email,
                password=req.password,
                remember_me=req.remember_me,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        max_age = (svc.cfg.auth.session_ttl_hours if req.remember_me else 24) * 3600
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=svc.cfg.server.resolved_cookie_secure(),
            max_age=max_age,
        )
        return {"user": user, "token": token}

    @app.post("/api/v1/auth/logout")
    async def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        await svc.rbac.logout(_extract_session_token(request))
        # A browser only overwrites a cookie when name, domain and path match. The session
        # cookie is issued with `secure` on non-loopback deployments, so the deletion must
        # carry the same attributes or the cookie survives a logout over HTTPS.
        response.delete_cookie(
            SESSION_COOKIE_NAME,
            httponly=True,
            samesite="lax",
            secure=svc.cfg.server.resolved_cookie_secure(),
        )
        return {"ok": True}

    @app.post("/api/v1/auth/switch-tenant")
    async def auth_switch_tenant(req: SwitchTenantRequest, request: Request) -> dict[str, Any]:
        token = _extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            tenant = await svc.rbac.switch_tenant(token, req.tenant_id)
            return {"active_tenant": tenant}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.patch("/api/v1/auth/profile")
    async def auth_update_profile(req: UpdateProfileRequest, request: Request) -> dict[str, Any]:
        token = _extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            user = await svc.rbac.update_profile(
                token,
                username=req.username,
                bio=req.bio,
                title=req.title,
                avatar_color=req.avatar_color,
                avatar_url=req.avatar_url,
            )
            return {"user": user}
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/auth/profile/avatar")
    async def auth_upload_avatar(
        request: Request, file: UploadFile = File(...)
    ) -> dict[str, Any]:
        token = _extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        current_user = await svc.rbac.resolve_session(token)
        if not current_user:
            raise HTTPException(status_code=401, detail="Authentication required.")

        max_bytes = 2 * 1024 * 1024
        raw = await file.read(max_bytes + 1)
        if not raw or len(raw) > max_bytes:
            raise HTTPException(status_code=400, detail="Avatar file must be under 2 MB.")

        # Sniff actual image magic bytes instead of trusting client MIME/extension
        ext: str | None = None
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            ext = "png"
        elif raw.startswith(b"\xff\xd8\xff"):
            ext = "jpg"
        elif raw.startswith((b"GIF87a", b"GIF89a")):
            ext = "gif"
        elif len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            ext = "webp"
        if not ext:
            raise HTTPException(
                status_code=400,
                detail="Only valid PNG, JPEG, WebP, or GIF image files are supported.",
            )

        blob_uri, _, _ = svc.cas.put_bytes(raw, ext=ext)
        public_url = f"/{blob_uri.lstrip('/')}"
        await svc.storage.delete_blob_acls_for_resource("avatar", current_user["user_id"])
        await svc.storage.add_blob_acl(
            blob_uri=blob_uri,
            resource_kind="avatar",
            resource_id=current_user["user_id"],
            tenant_id=current_user["tenant_id"],
            owner_user_id=current_user["user_id"],
        )
        try:
            user = await svc.rbac.update_profile(
                token, avatar_url=public_url, trusted_avatar_upload=True
            )
            return {"user": user, "avatar_url": public_url}
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/auth/change-password")
    async def auth_change_password(
        req: ChangePasswordRequest, request: Request
    ) -> dict[str, Any]:
        token = _extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            return await svc.rbac.change_password(
                token,
                current_password=req.current_password,
                new_password=req.new_password,
                revoke_other_sessions=req.revoke_other_sessions,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/tenants")
    async def list_tenants(request: Request) -> list[dict[str, Any]]:
        status = await svc.rbac.get_status(_extract_session_token(request))
        return list(status["tenants"])

    @app.post("/api/v1/tenants")
    async def create_tenant(req: CreateTenantRequest, request: Request) -> dict[str, Any]:
        user = await _require_admin_user(request)
        try:
            tenant = await svc.rbac.create_tenant(
                name=req.name,
                plan=req.plan,
                owner_user_id=user["user_id"] if user else None,
            )
            await _ensure_tenant_starter_collection(tenant)
            return tenant
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/v1/tenants/{tenant_id}")
    async def update_tenant(
        tenant_id: str, req: UpdateTenantRequest, request: Request
    ) -> dict[str, Any]:
        await _require_admin_user(request)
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

    @app.delete("/api/v1/tenants/{tenant_id}")
    async def delete_tenant(tenant_id: str, request: Request) -> dict[str, Any]:
        await _require_admin_user(request)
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
                        await svc.storage.delete_blob_acls_for_resource("doc_chunk", target_c.collection_id)
                except Exception as exc:
                    log.warning("Failed deleting collection %s for tenant %s: %s", col_name, tenant_id, exc)
        conv_ids = set(res.get("removed_conversations") or []) | {
            c["conversation_id"] for c in tenant_convs
        }
        for conv_id in conv_ids:
            try:
                await svc.storage.delete_conversation(conv_id)
                await svc.storage.delete_blob_acls_for_resource("chat_attachment", conv_id)
            except Exception as exc:
                log.warning("Failed deleting conversation %s for tenant %s: %s", conv_id, tenant_id, exc)
        return {"deleted": res["deleted"], "name": res["name"]}

    @app.get("/api/v1/admin/users")
    async def admin_list_users(request: Request) -> list[dict[str, Any]]:
        await _require_admin_user(request)
        return await svc.rbac.list_users()

    @app.post("/api/v1/admin/users")
    async def admin_create_user(req: AdminCreateUserRequest, request: Request) -> dict[str, Any]:
        await _require_admin_user(request)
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

    @app.patch("/api/v1/admin/users/{user_id}")
    async def admin_update_user(
        user_id: str, req: AdminUpdateUserRequest, request: Request
    ) -> dict[str, Any]:
        await _require_admin_user(request)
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

    @app.delete("/api/v1/admin/users/{user_id}")
    async def admin_delete_user(user_id: str, request: Request) -> dict[str, Any]:
        actor = await _require_admin_user(request)
        try:
            return await svc.rbac.delete_user(
                user_id, actor_user_id=actor["user_id"] if actor else None
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/v1/admin/policy")
    async def admin_update_policy(
        req: AdminPolicyUpdateRequest, request: Request
    ) -> dict[str, Any]:
        await _require_admin_user(request)
        return await svc.rbac.update_policy(
            allow_open_signup=req.allow_open_signup,
            default_signup_role=req.default_signup_role,
            min_password_length=req.min_password_length,
            session_ttl_hours=req.session_ttl_hours,
            allowed_email_domains=req.allowed_email_domains,
            allow_workspace_creation=req.allow_workspace_creation,
        )

    @app.get(
        "/api/v1/system/settings",
        response_model=SystemSettingsResponse,
        dependencies=[Depends(_require_settings_access)],
    )
    async def get_system_settings() -> SystemSettingsResponse:
        return await svc.get_masked_settings()

    @app.put(
        "/api/v1/system/settings",
        response_model=SystemSettingsResponse,
        dependencies=[Depends(_require_settings_access)],
    )
    async def update_system_settings(
        req: SystemSettingsUpdateRequest,
    ) -> SystemSettingsResponse:
        try:
            return await svc.update_settings(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/v1/system/settings/test-connection",
        response_model=TestConnectionResponse,
        dependencies=[Depends(_require_settings_access)],
    )
    async def test_provider_connection(
        req: TestConnectionRequest,
    ) -> TestConnectionResponse:
        try:
            return await svc.test_provider_connection(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/v1/system/settings/fetch-models",
        response_model=FetchModelsResponse,
        dependencies=[Depends(_require_settings_access)],
    )
    async def fetch_provider_models(
        req: FetchModelsRequest,
    ) -> FetchModelsResponse:
        try:
            return await svc.fetch_provider_models(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- External MCP Servers ---

    @app.get(
        "/api/v1/mcp/external",
        response_model=list[ExternalMcpServerView],
        dependencies=[Depends(_require_settings_access)],
    )
    async def list_external_mcp() -> list[ExternalMcpServerView]:
        return await svc.list_external_mcp_servers()

    @app.post(
        "/api/v1/mcp/external",
        response_model=ExternalMcpServerView,
        dependencies=[Depends(_require_settings_access)],
    )
    async def create_external_mcp(
        req: ExternalMcpServerCreateRequest,
    ) -> ExternalMcpServerView:
        try:
            return await svc.create_external_mcp_server(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch(
        "/api/v1/mcp/external/{server_id}",
        response_model=ExternalMcpServerView,
        dependencies=[Depends(_require_settings_access)],
    )
    async def toggle_external_mcp(
        server_id: str, req: ToggleEnabledRequest
    ) -> ExternalMcpServerView:
        try:
            return await svc.toggle_external_mcp_server(server_id, req.enabled)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete(
        "/api/v1/mcp/external/{server_id}",
        dependencies=[Depends(_require_settings_access)],
    )
    async def delete_external_mcp(server_id: str) -> dict[str, Any]:
        deleted = await svc.delete_external_mcp_server(server_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="External MCP server not found.")
        return {"deleted": server_id}

    @app.post(
        "/api/v1/mcp/external/{server_id}/test",
        response_model=ExternalMcpServerView,
        dependencies=[Depends(_require_settings_access)],
    )
    async def test_external_mcp(server_id: str) -> ExternalMcpServerView:
        try:
            return await svc.test_external_mcp_server(server_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Skills Management (Built-in + Custom Uploaded/Created) ---

    @app.get("/api/v1/skills")
    async def list_skills(request: Request) -> dict[str, Any]:
        await _resolve_tenant_context(request, required_permission="chat:use")
        custom = await svc.list_custom_skills()
        return {
            "builtin": [
                {
                    "id": s["id"],
                    "name_zh": s["name_zh"],
                    "name_en": s["name_en"],
                    "desc_zh": s["desc_zh"],
                    "desc_en": s["desc_en"],
                    "prompt": s["prompt"],
                    "builtin": True,
                    "enabled": True,
                }
                for s in AVAILABLE_SKILLS
            ],
            "custom": [c.model_dump(mode="json") for c in custom],
        }

    @app.post(
        "/api/v1/skills",
        response_model=CustomSkillView,
        dependencies=[Depends(_require_settings_access)],
    )
    async def create_skill(req: CustomSkillCreateRequest) -> CustomSkillView:
        return await svc.create_custom_skill(req)

    @app.post(
        "/api/v1/skills/upload",
        response_model=CustomSkillView,
        dependencies=[Depends(_require_settings_access)],
    )
    async def upload_skill(file: UploadFile = File(...)) -> CustomSkillView:
        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded skill file is empty.")
        if len(raw_bytes) > 256 * 1024:
            raise HTTPException(status_code=400, detail="Skill file exceeds 256 KB limit.")
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        try:
            return await svc.upload_custom_skill(file.filename or "SKILL.md", raw_text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch(
        "/api/v1/skills/{skill_id}",
        response_model=CustomSkillView,
        dependencies=[Depends(_require_settings_access)],
    )
    async def toggle_skill(skill_id: str, req: ToggleEnabledRequest) -> CustomSkillView:
        try:
            return await svc.toggle_custom_skill(skill_id, req.enabled)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete(
        "/api/v1/skills/{skill_id}",
        dependencies=[Depends(_require_settings_access)],
    )
    async def delete_skill(skill_id: str) -> dict[str, Any]:
        deleted = await svc.delete_custom_skill(skill_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Custom skill not found.")
        return {"deleted": skill_id}

    @app.post(
        "/api/v1/system/activate-staged",
        dependencies=[Depends(_require_settings_access)],
    )
    async def activate_staged() -> dict[str, int]:
        promoted = await svc.activate_due_staged()
        return {"promoted_chunks": promoted}

    @app.get("/api/v1/system/sample-datasets")
    async def sample_datasets() -> list[dict[str, Any]]:
        return list_sample_datasets()

    @app.get("/api/v1/system/mcp-config")
    async def mcp_config() -> dict[str, Any]:
        project_root = str(Path.cwd().resolve())
        settings_view = await svc.get_masked_settings()
        uses_ui_secrets = any(
            r.api_key_source == "ui"
            for r in (settings_view.embedding, settings_view.reranker, settings_view.llm)
        )
        stdio_server: dict[str, Any] = {
            "command": "uv",
            "args": ["--directory", project_root, "run", "deltarag-mcp"],
        }
        if not uses_ui_secrets:
            stdio_server["env"] = {"DASHSCOPE_API_KEY": "${DASHSCOPE_API_KEY}"}

        cursor_b64 = base64.b64encode(
            json.dumps(stdio_server, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        cursor_deeplink = (
            f"cursor://anysphere.cursor-deeplink/mcp/install?name=deltarag&config={quote(cursor_b64)}"
        )

        vscode_payload = json.dumps(
            {"name": "deltarag", **stdio_server}, separators=(",", ":")
        )
        vscode_deeplink = f"vscode:mcp/install?{quote(vscode_payload)}"

        claude_code_cli = f'claude mcp add deltarag -- uv --directory "{project_root}" run deltarag-mcp'
        codex_cli = f'codex mcp add deltarag -- uv --directory "{project_root}" run deltarag-mcp'

        paths = _resolve_harness_config_paths()
        harnesses = [
            {
                "id": "cursor",
                "name": "Grok Build",
                "kind": "deeplink_and_local",
                "deeplink": cursor_deeplink,
                "config_path": str(paths["cursor"]),
                "can_local_install": True,
            },
            {
                "id": "claude_desktop",
                "name": "Claude Desktop",
                "kind": "local",
                "config_path": str(paths["claude_desktop"]),
                "can_local_install": True,
            },
            {
                "id": "claude_code",
                "name": "Claude Code",
                "kind": "cli",
                "cli_command": claude_code_cli,
                "can_local_install": False,
            },
            {
                "id": "vscode",
                "name": "VS Code",
                "kind": "deeplink",
                "deeplink": vscode_deeplink,
                "can_local_install": False,
            },
            {
                "id": "windsurf",
                "name": "Windsurf",
                "kind": "local",
                "config_path": str(paths["windsurf"]),
                "can_local_install": True,
            },
            {
                "id": "codex",
                "name": "Codex CLI",
                "kind": "cli",
                "cli_command": codex_cli,
                "can_local_install": False,
            },
        ]

        return {
            "shared_db_credentials": uses_ui_secrets,
            "stdio": {"mcpServers": {"deltarag": stdio_server}},
            "harnesses": harnesses,
            "streamable_http": {
                "mcpServers": {
                    "deltarag": {
                        "url": "http://127.0.0.1:8001/mcp",
                    }
                }
            },
            "tools": [
                {
                    "name": "upsert_document",
                    "description": "Incrementally ingest or update a document (BLAKE3 exact diff, SPLIT/MERGE DAG, optional future valid_from staging & LSM async embed).",
                    "params": ["collection", "external_id", "content?", "file_path?", "title?", "valid_from?", "async_embed?"],
                },
                {
                    "name": "delete_document",
                    "description": "Soft-archive (zero-ghost immediately, time-travel preserved) or hard-purge a document and dereference CAS blobs.",
                    "params": ["collection", "external_id", "hard_delete?"],
                },
                {
                    "name": "search_latest",
                    "description": "3-way modality-stratified search against CURRENT active chunks (0% stale/future contamination) with RRF/PoTAS fusion & Anti-Black-Hole TOC soft scoping.",
                    "params": ["collection", "query", "image_path?", "top_k?", "mode?", "fusion_mode?", "tree_boost?"],
                },
                {
                    "name": "time_travel_search",
                    "description": "True bi-temporal query: reconstruct knowledge valid at `at_time` (business valid time), optionally `as_known_at` (system audit tx time).",
                    "params": ["collection", "query", "at_time", "as_known_at?", "top_k?"],
                },
                {
                    "name": "compare_versions",
                    "description": "Zero-vector Merkle TOC Tree Diff (with RENAME detection) + Evolution DAG (MODIFIED/SPLIT/MERGE) comparison.",
                    "params": ["collection", "external_id", "version_a?", "version_b?"],
                },
                {
                    "name": "browse_doc_tree",
                    "description": "PageIndex-style hierarchical TOC tree navigation and targeted section chunk inspection.",
                    "params": ["collection", "external_id", "version?", "section_path?"],
                },
            ],
        }

    @app.post(
        "/api/v1/system/mcp-install/{harness}",
        dependencies=[Depends(_require_settings_access)],
    )
    async def install_mcp_to_harness(harness: str) -> dict[str, Any]:
        paths = _resolve_harness_config_paths()
        if harness not in paths:
            raise HTTPException(status_code=400, detail=f"Unsupported harness: {harness}")

        target_path = paths[harness]
        project_root = str(Path.cwd().resolve())
        entry = {
            "command": "uv",
            "args": ["--directory", project_root, "run", "deltarag-mcp"],
        }

        target_path.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, Any] = {}
        if target_path.exists():
            raw = target_path.read_text(encoding="utf-8").strip()
            if raw:
                try:
                    existing = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Existing config at {target_path} is not valid JSON: {exc}",
                    ) from exc

        servers = existing.get("mcpServers")
        if not isinstance(servers, dict):
            servers = {}
        servers["deltarag"] = entry
        existing["mcpServers"] = servers
        target_path.write_text(
            json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return {"ok": True, "harness": harness, "config_path": str(target_path)}

    # --- AI Chat & Agentic MCP Tool-Calling ---

    @app.get("/api/v1/chat/meta")
    async def chat_meta() -> dict[str, Any]:
        all_skills = await list_all_chat_skills(svc)
        all_tools, _ = await list_all_chat_tools(svc)
        ws_cfg = svc.cfg.models.web_search
        return {
            "default_model": svc.cfg.models.llm.model,
            "default_utility_model": svc.cfg.models.llm.resolved_default_model(),
            "llm_configured": svc.cfg.models.llm.provider != "none"
            and (
                svc.cfg.models.llm.provider == "vllm"
                or bool(svc.cfg.models.llm.resolved_api_key())
            ),
            "web_search_configured": ws_cfg.provider != "none"
            and bool(ws_cfg.resolved_api_key()),
            "web_search_provider": ws_cfg.provider,
            "models": suggested_models_for_config(svc),
            "skills": [
                {
                    "id": s["id"],
                    "name_zh": s["name_zh"],
                    "name_en": s["name_en"],
                    "desc_zh": s["desc_zh"],
                    "desc_en": s["desc_en"],
                    "builtin": bool(s.get("builtin", True)),
                }
                for s in all_skills
            ],
            "tools": all_tools,
        }

    @app.get("/api/v1/chat/conversations")
    async def list_chat_conversations(request: Request) -> list[dict[str, Any]]:
        rbac_active, active_tid, _, user = await _resolve_tenant_context(
            request, required_permission="chat:use"
        )
        if not rbac_active:
            return await svc.storage.list_conversations(limit=60)
        is_admin = bool(user and (user.get("effective_role") or user["role"]) == "admin")
        uid = user["user_id"] if user else ""
        return await svc.storage.list_conversations(
            limit=60,
            tenant_id=active_tid,
            owner_user_id=None if is_admin else uid,
        )

    @app.post("/api/v1/chat/conversations")
    async def create_chat_conversation(
        req: CreateConversationRequest, request: Request
    ) -> dict[str, Any]:
        rbac_active, active_tid, active_tenant, user = await _resolve_tenant_context(
            request, required_permission="chat:use"
        )
        col_name = req.collection_name
        if rbac_active:
            owner = await _get_collection_owner_tid(col_name)
            if owner != active_tid:
                starter = await _ensure_tenant_starter_collection(
                    active_tenant or {"tenant_id": active_tid, "slug": active_tid}
                )
                col_name = starter.name
        uid = user["user_id"] if user else ""
        conv = await svc.storage.create_conversation(
            conversation_id=str(uuid.uuid4()),
            collection_name=col_name,
            title=req.title or "New Chat",
            model=req.model or svc.cfg.models.llm.model,
            tenant_id=active_tid,
            owner_user_id=uid,
        )
        await svc.rbac.assign_conversation(
            conv["conversation_id"],
            active_tid,
            user_id=uid or None,
        )
        return conv

    @app.patch("/api/v1/chat/conversations/{conversation_id}")
    async def update_chat_conversation(
        conversation_id: str, req: UpdateConversationRequest, request: Request
    ) -> dict[str, Any]:
        active_tid = await _assert_conversation_access(
            request, conversation_id, required_permission="chat:use"
        )
        if req.collection_name is not None:
            col = await svc.get_collection(req.collection_name)
            if not col:
                raise HTTPException(
                    status_code=404,
                    detail=f"Collection '{req.collection_name}' not found.",
                )
            rbac_status = await svc.rbac.get_status(_extract_session_token(request))
            if rbac_status["initialized"] and col.tenant_id != active_tid:
                raise HTTPException(
                    status_code=403,
                    detail=f"Collection '{req.collection_name}' does not belong to the active workspace.",
                )
        updated = await svc.storage.update_conversation(
            conversation_id,
            title=req.title,
            model=req.model,
            collection_name=req.collection_name,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return updated

    @app.delete("/api/v1/chat/conversations/{conversation_id}")
    async def delete_chat_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
        await _assert_conversation_access(request, conversation_id, required_permission="chat:use")
        ok = await svc.storage.delete_conversation(conversation_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        await svc.storage.delete_blob_acls_for_resource("chat_attachment", conversation_id)
        await svc.rbac.unassign_conversation(conversation_id)
        return {"deleted": conversation_id}

    @app.get("/api/v1/chat/conversations/{conversation_id}/messages")
    async def list_chat_messages(conversation_id: str, request: Request) -> list[dict[str, Any]]:
        await _assert_conversation_access(request, conversation_id, required_permission="chat:use")
        return await svc.storage.list_chat_messages(conversation_id)

    @app.delete("/api/v1/chat/conversations/{conversation_id}/messages/{message_id}")
    async def delete_chat_message(
        conversation_id: str, message_id: str, request: Request
    ) -> dict[str, Any]:
        await _assert_conversation_access(request, conversation_id, required_permission="chat:use")
        ok = await svc.storage.delete_chat_message(conversation_id, message_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Message not found.")
        return {"deleted": message_id}

    @app.post("/api/v1/chat/conversations/{conversation_id}/stream")
    async def stream_chat_message(
        conversation_id: str,
        request: Request,
        message: str = Form(...),
        collection_name: str = Form(default="default"),
        model: str = Form(default=""),
        reasoning_effort: str = Form(default="medium"),
        enabled_tools: str = Form(default=""),
        enabled_skills: str = Form(default=""),
        search_collections: str = Form(default=""),
        search_lineage_ids: str = Form(default=""),
        save_attachments_to_kb: bool = Form(default=False),
        files: list[UploadFile] = File(default=[]),
    ) -> StreamingResponse:
        rbac_active, active_tid, active_tenant, user = await _resolve_tenant_context(
            request, required_permission="chat:use"
        )
        if save_attachments_to_kb and rbac_active:
            await _resolve_tenant_context(request, required_permission="docs:write")

        conv = await svc.storage.get_conversation(conversation_id)
        if conv and rbac_active:
            owner = conv.get("tenant_id", "default")
            if owner != active_tid:
                raise HTTPException(
                    status_code=403,
                    detail="Conversation does not belong to the active workspace.",
                )
            if user and (user.get("effective_role") or user["role"]) != "admin":
                creator_uid = conv.get("owner_user_id") or ""
                if creator_uid and creator_uid != user["user_id"]:
                    raise HTTPException(
                        status_code=403,
                        detail="You do not have access to another member's private conversation.",
                    )

        allowed_cols_for_turn: list[str] | None = None
        if rbac_active:
            all_cols = await svc.list_collections()
            tenant_col_names = [c.name for c in all_cols if c.tenant_id == active_tid]
            if collection_name not in tenant_col_names:
                starter = await _ensure_tenant_starter_collection(
                    active_tenant or {"tenant_id": active_tid, "slug": active_tid}
                )
                collection_name = starter.name
                if collection_name not in tenant_col_names:
                    tenant_col_names.append(collection_name)
            allowed_cols_for_turn = tenant_col_names

        uid = user["user_id"] if user else ""
        if not conv:
            await svc.storage.create_conversation(
                conversation_id=conversation_id,
                collection_name=collection_name,
                title=message.strip().splitlines()[0][:36] or "New Chat",
                model=model or svc.cfg.models.llm.model,
                tenant_id=active_tid,
                owner_user_id=uid,
            )
            await svc.rbac.assign_conversation(
                conversation_id, active_tid, user_id=uid or None
            )

        tools_list = json.loads(enabled_tools) if enabled_tools.strip() else None
        skills_list = json.loads(enabled_skills) if enabled_skills.strip() else None
        search_cols_list = json.loads(search_collections) if search_collections.strip() else None
        if allowed_cols_for_turn is not None and search_cols_list:
            allowed_set = set(allowed_cols_for_turn)
            search_cols_list = [
                c for c in search_cols_list if c in allowed_set
            ] or [collection_name]
        search_lids_list = json.loads(search_lineage_ids) if search_lineage_ids.strip() else None

        attachments_meta: list[dict[str, Any]] = []
        image_uris: list[str] = []
        first_img_bytes: bytes | None = None
        doc_texts: list[str] = []

        for uf in files:
            raw_bytes = await uf.read()
            if not raw_bytes:
                continue
            fname = uf.filename or "attachment"
            ctype = uf.content_type or "application/octet-stream"
            is_img = ctype.startswith("image/") or Path(fname).suffix.lower() in {
                ".png",
                ".jpg",
                ".jpeg",
                ".webp",
                ".gif",
            }
            if is_img:
                blob_uri, _, _ = svc.cas.put_bytes(raw_bytes, ext=Path(fname).suffix or ".png")
                await svc.storage.add_blob_acl(
                    blob_uri=blob_uri,
                    resource_kind="chat_attachment",
                    resource_id=conversation_id,
                    tenant_id=active_tid,
                    owner_user_id=uid,
                )
                image_uris.append(encode_image_data_uri(raw_bytes, ctype))
                if first_img_bytes is None:
                    first_img_bytes = raw_bytes
                attachments_meta.append(
                    {
                        "name": fname,
                        "mime_type": ctype,
                        "kind": "image",
                        "preview_uri": f"/{blob_uri}",
                        "size": len(raw_bytes),
                    }
                )
            else:
                suffix = Path(fname).suffix or ".txt"
                with tempfile.TemporaryDirectory(prefix="deltarag_chat_") as tmpdir:
                    dest = Path(tmpdir) / f"att{suffix}"
                    dest.write_bytes(raw_bytes)
                    extracted = ""
                    if save_attachments_to_kb:
                        await svc.upsert_file(
                            collection_name=collection_name,
                            external_id=f"chat-uploads/{fname}",
                            file_path=dest,
                            title=Path(fname).stem,
                        )
                    try:
                        parsed = await svc.parser.parse_file(dest)
                        extracted = "\n\n".join(u.text_content for u in parsed.units if u.text_content)
                    except Exception:
                        extracted = raw_bytes.decode("utf-8", errors="ignore")
                if extracted:
                    doc_texts.append(f"### File: {fname}\n{extracted[:4000]}")
                attachments_meta.append(
                    {
                        "name": fname,
                        "mime_type": ctype,
                        "kind": "document",
                        "size": len(raw_bytes),
                        "indexed_to_kb": save_attachments_to_kb,
                    }
                )

        stream_id = svc.stream_broker.start_turn(
            svc,
            conversation_id=conversation_id,
            kwargs={
                "collection_name": collection_name,
                "user_content": message,
                "model_override": model or None,
                "reasoning_effort": reasoning_effort,
                "enabled_tools": tools_list,
                "enabled_skills": skills_list,
                "search_collections": search_cols_list,
                "search_lineage_ids": search_lids_list,
                "allowed_collections": allowed_cols_for_turn,
                "attachments": attachments_meta,
                "image_data_uris": image_uris,
                "attached_image_bytes": first_img_bytes,
                "attachment_context_text": "\n\n".join(doc_texts),
            },
        )

        async def _sse_generator():
            yield f"data: {json.dumps({'type': 'stream_started', 'stream_id': stream_id}, ensure_ascii=False)}\n\n"
            async for ev in svc.stream_broker.subscribe(stream_id):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/v1/chat/conversations/{conversation_id}/stop")
    async def stop_chat_stream(conversation_id: str, request: Request) -> dict[str, Any]:
        await _assert_conversation_access(request, conversation_id, required_permission="chat:use")
        cancelled = await svc.stream_broker.cancel_conversation(conversation_id)
        return {"conversation_id": conversation_id, "cancelled": cancelled}

    @app.get("/api/v1/chat/conversations/{conversation_id}/active-stream")
    async def get_active_chat_stream(conversation_id: str, request: Request) -> dict[str, Any]:
        await _assert_conversation_access(request, conversation_id, required_permission="chat:use")
        snap = await svc.stream_broker.get_active_stream(conversation_id)
        return {"active": bool(snap and snap["active"]), "snapshot": snap}

    # --- Collections ---

    @app.get("/api/v1/collections", response_model=list[CollectionInfo])
    async def list_collections(request: Request) -> list[CollectionInfo]:
        rbac_active, active_tid, active_tenant, _ = await _resolve_tenant_context(
            request, required_permission="docs:read"
        )
        all_cols = await svc.list_collections()
        if not rbac_active:
            return all_cols
        scoped = [c for c in all_cols if c.tenant_id == active_tid]
        if not scoped:
            starter = await _ensure_tenant_starter_collection(
                active_tenant or {"tenant_id": active_tid, "slug": active_tid}
            )
            scoped = [starter]
        return scoped

    @app.post("/api/v1/collections", response_model=CollectionInfo)
    async def create_collection(
        req: CreateCollectionRequest, request: Request
    ) -> CollectionInfo:
        rbac_active, active_tid, _, _ = await _resolve_tenant_context(
            request, required_permission="collections:write"
        )
        existing_col = await svc.get_collection(req.name)
        if existing_col and rbac_active and existing_col.tenant_id != active_tid:
            raise HTTPException(
                status_code=409,
                detail=f"Collection name '{req.name}' is already in use by another workspace.",
            )
        col = await svc.ensure_collection(
            req.name, description=req.description, tenant_id=active_tid
        )
        if rbac_active and col.tenant_id != active_tid:
            raise HTTPException(
                status_code=409,
                detail=f"Collection name '{req.name}' is already in use by another workspace.",
            )
        await svc.rbac.assign_collection(col.name, active_tid)
        return col

    @app.delete("/api/v1/collections/{name}")
    async def delete_collection(name: str, request: Request) -> dict[str, Any]:
        active_tid = await _assert_collection_access(
            request, name, required_permission="collections:write"
        )
        if name == "default":
            raise HTTPException(status_code=400, detail="Cannot delete the default collection.")
        all_cols = await svc.list_collections()
        tenant_cols = [c for c in all_cols if c.tenant_id == active_tid]
        if len(tenant_cols) <= 1 and any(c.name == name for c in tenant_cols):
            raise HTTPException(
                status_code=400,
                detail="Cannot delete the last remaining knowledge base in this workspace.",
            )
        target_col = next((c for c in tenant_cols if c.name == name), None)
        purged = await svc.delete_collection(name)
        if target_col is not None:
            await svc.storage.delete_blob_acls_for_resource("doc_chunk", target_col.collection_id)
        await svc.rbac.unassign_collection(name)
        return {"deleted": name, "blobs_purged": purged}

    @app.post("/api/v1/collections/{name}/seed-demo", response_model=list[DiffReceipt])
    async def seed_demo(
        name: str,
        request: Request,
        dataset: str = Query(default="saas_sla"),
    ) -> list[DiffReceipt]:
        await _assert_collection_access(request, name, required_permission="docs:write")
        try:
            return await svc.seed_demo(name, dataset=dataset)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/collections/{name}/compact")
    async def compact_collection(name: str, request: Request) -> dict[str, Any]:
        await _assert_collection_access(request, name, required_permission="collections:write")
        try:
            return await svc.compact_collection(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/collections/{name}/commits")
    async def recent_commits(
        name: str, request: Request, limit: int = Query(default=20, ge=1, le=100)
    ) -> list[dict[str, Any]]:
        await _assert_collection_access(request, name, required_permission="docs:read")
        return await svc.get_recent_commits(name, limit=limit)

    # --- Documents & Delta Ingestion ---

    @app.get("/api/v1/collections/{name}/documents", response_model=list[DocLineage])
    async def list_documents(
        name: str, request: Request, include_deleted: bool = True
    ) -> list[DocLineage]:
        await _assert_collection_access(request, name, required_permission="docs:read")
        return await svc.list_documents(name, include_deleted=include_deleted)

    @app.post("/api/v1/collections/{name}/documents/upsert-text", response_model=DiffReceipt)
    async def upsert_text(
        name: str, req: UpsertTextRequest, request: Request
    ) -> DiffReceipt:
        await _assert_collection_access(request, name, required_permission="docs:write")
        try:
            return await svc.upsert_text(
                collection_name=name,
                external_id=req.external_id,
                text_content=req.content,
                title=req.title,
                source_format=req.source_format,
                valid_from=req.valid_from,
                valid_to=req.valid_to,
                async_embed=req.async_embed,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/collections/{name}/documents/upsert-file", response_model=DiffReceipt)
    async def upsert_file(
        name: str,
        request: Request,
        file: UploadFile = File(...),
        external_id: str | None = Form(default=None),
        title: str | None = Form(default=None),
        valid_from: str | None = Form(default=None),
        valid_to: str | None = Form(default=None),
        async_embed: bool = Form(default=False),
    ) -> DiffReceipt:
        await _assert_collection_access(request, name, required_permission="docs:write")
        filename = file.filename or "upload.txt"
        suffix = Path(filename).suffix or ".txt"
        ext_id = external_id or filename
        parsed_vf = datetime.fromisoformat(valid_from) if valid_from else None
        parsed_vt = datetime.fromisoformat(valid_to) if valid_to else None
        with tempfile.TemporaryDirectory(prefix="deltarag_up_") as tmpdir:
            dest = Path(tmpdir) / f"doc{suffix}"
            with dest.open("wb") as out:
                shutil.copyfileobj(file.file, out)
            try:
                return await svc.upsert_file(
                    collection_name=name,
                    external_id=ext_id,
                    file_path=dest,
                    title=title or Path(filename).stem,
                    valid_from=parsed_vf,
                    valid_to=parsed_vt,
                    async_embed=async_embed,
                )
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/collections/{name}/documents/{external_id:path}", response_model=DeleteReceipt)
    async def delete_document(
        name: str,
        external_id: str,
        request: Request,
        hard_delete: bool = Query(default=False),
    ) -> DeleteReceipt:
        await _assert_collection_access(request, name, required_permission="docs:write")
        try:
            return await svc.delete_document(
                collection_name=name,
                external_id=external_id,
                hard_delete=hard_delete,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Versions, Diff Workbench & TOC Tree ---

    @app.get("/api/v1/collections/{name}/lineages/{lineage_id}/versions", response_model=list[DocVersion])
    async def list_versions(name: str, lineage_id: str, request: Request) -> list[DocVersion]:
        await _assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.list_versions(lineage_id, collection_name=name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/collections/{name}/lineages/{lineage_id}/diff", response_model=VersionCompareResult)
    async def compare_versions(
        name: str,
        lineage_id: str,
        request: Request,
        from_v: int | None = Query(default=None),
        to_v: int | None = Query(default=None),
    ) -> VersionCompareResult:
        await _assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.compare_versions(
                collection_name=name,
                lineage_id=lineage_id,
                version_a=from_v,
                version_b=to_v,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/collections/{name}/lineages/{lineage_id}/tree")
    async def browse_tree(
        name: str,
        lineage_id: str,
        request: Request,
        version: int | None = Query(default=None),
        section_path: str = Query(default=""),
    ) -> dict[str, Any]:
        await _assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.browse_doc_tree(
                collection_name=name,
                lineage_id=lineage_id,
                version=version,
                section_path=section_path,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/collections/{name}/anchors/{anchor_id}", response_model=list[ChunkRecord])
    async def anchor_chain(name: str, anchor_id: str, request: Request) -> list[ChunkRecord]:
        await _assert_collection_access(request, name, required_permission="docs:read")
        return await svc.get_anchor_chain(name, anchor_id)

    # --- Retrieval ---

    @app.post("/api/v1/collections/{name}/search", response_model=SearchResponse)
    async def search_json(name: str, req: SearchRequest, request: Request) -> SearchResponse:
        await _assert_collection_access(request, name, required_permission="docs:read")
        try:
            return await svc.search(
                collection_name=name,
                query=req.query,
                temporal_mode=req.temporal_mode,
                latency_mode=req.latency_mode,
                fusion_mode=req.fusion_mode,
                tree_boost_enabled=req.tree_boost_enabled,
                at_time=req.at_time,
                at_tx_time=req.at_tx_time,
                top_k=req.top_k,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/collections/{name}/search-multimodal", response_model=SearchResponse)
    async def search_multimodal(
        name: str,
        request: Request,
        query: str = Form(default=""),
        temporal_mode: SearchTemporalMode = Form(default="latest"),
        latency_mode: SearchLatencyMode = Form(default="accurate"),
        fusion_mode: FusionMode = Form(default="rrf"),
        tree_boost_enabled: bool = Form(default=True),
        at_time: str | None = Form(default=None),
        at_tx_time: str | None = Form(default=None),
        top_k: int = Form(default=5),
        image: UploadFile | None = File(default=None),
    ) -> SearchResponse:
        await _assert_collection_access(request, name, required_permission="docs:read")
        img_bytes = await image.read() if image is not None else None
        parsed_time = datetime.fromisoformat(at_time) if at_time else None
        parsed_tx = datetime.fromisoformat(at_tx_time) if at_tx_time else None
        try:
            return await svc.search(
                collection_name=name,
                query=query,
                image_bytes=img_bytes,
                temporal_mode=temporal_mode,
                latency_mode=latency_mode,
                fusion_mode=fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                at_time=parsed_time,
                at_tx_time=parsed_tx,
                top_k=top_k,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Local CAS Read-Only Serving (Tenant-Scoped ACL) ---

    @app.get("/blobs/{blob_path:path}")
    async def get_blob(blob_path: str, request: Request) -> Response:
        blob_uri = f"blobs/{blob_path.lstrip('/')}"
        status = await svc.rbac.get_status(_extract_session_token(request))
        if status["initialized"]:
            user = status.get("current_user")
            if not user:
                raise HTTPException(status_code=401, detail="Authentication required.")
            eff_role = user.get("effective_role") or user["role"]
            if eff_role == "pending":
                raise HTTPException(status_code=403, detail="Account pending approval.")
            active_tenant = status.get("active_tenant") or {"tenant_id": "default"}
            active_tid = str(active_tenant["tenant_id"])
            uid = user["user_id"]
            is_platform_admin = user["role"] == "admin"

            acls = await svc.storage.list_blob_acls(blob_uri)
            authorized = False
            for acl in acls:
                kind = acl["resource_kind"]
                if kind == "avatar" and (
                    is_platform_admin
                    or acl["owner_user_id"] == uid
                    or acl["tenant_id"] == active_tid
                ):
                    authorized = True
                    break
                if (
                    kind == "doc_chunk"
                    and acl["tenant_id"] == active_tid
                    and has_permission(eff_role, "docs:read")
                ):
                    authorized = True
                    break
                if (
                    kind == "chat_attachment"
                    and acl["tenant_id"] == active_tid
                    and has_permission(eff_role, "chat:use")
                    and (
                        eff_role == "admin"
                        or not acl["owner_user_id"]
                        or acl["owner_user_id"] == uid
                    )
                ):
                    authorized = True
                    break
            if not authorized:
                # Return 404 for unauthorized or nonexistent blobs to prevent existence oracle
                raise HTTPException(status_code=404, detail="Blob not found")

        try:
            data = svc.cas.read_bytes(blob_uri)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if data is None:
            raise HTTPException(status_code=404, detail="Blob not found")
        ext = Path(blob_path).suffix.lower()
        media_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".svg": "image/svg+xml",
        }
        return Response(content=data, media_type=media_map.get(ext, "application/octet-stream"))

    # --- Optional Built React+Vite SPA Fallback (Post-Routing 404 Handler) ---
    # Implemented as a 404 exception handler (NOT a catch-all GET route!) so API routes
    # always preserve exact 404 / 405 (Allow) / 307 trailing-slash semantics.

    dist_dir = Path("frontend/dist").resolve()
    if svc.cfg.server.serve_frontend_dist and dist_dir.exists() and (dist_dir / "index.html").exists():
        _reserved_prefixes = ("api", "blobs", "docs", "redoc", "openapi.json")

        @app.exception_handler(StarletteHTTPException)
        async def spa_http_exception_handler(request: Request, exc: StarletteHTTPException):
            if (
                exc.status_code == 404
                and request.method == "GET"
                and exc.detail == "Not Found"
            ):
                rel_path = request.url.path.lstrip("/")
                first_seg = rel_path.split("/", 1)[0]
                if first_seg not in _reserved_prefixes:
                    if rel_path:
                        candidate = (dist_dir / rel_path).resolve()
                        if candidate.is_file() and candidate.is_relative_to(dist_dir):
                            return FileResponse(candidate)
                        # Missing static asset (has file extension like .js/.css/.png) -> keep 404
                        if "." in Path(rel_path).name:
                            return JSONResponse(status_code=404, content={"detail": "Not Found"})
                    accept = request.headers.get("accept", "")
                    if "text/html" in accept or "*/*" in accept or not accept:
                        return FileResponse(dist_dir / "index.html")
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=exc.headers,
            )

    return app


app = create_app()


def main() -> None:
    cfg = load_config()
    uvicorn.run(
        "deltarag.interfaces.api:app",
        host=cfg.server.host,
        port=cfg.server.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
