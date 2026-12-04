from __future__ import annotations

import base64
import json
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
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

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


class SwitchTenantRequest(BaseModel):
    tenant_id: str = Field(min_length=1)


class AdminUpdateUserRequest(BaseModel):
    role: RoleType | None = None
    is_active: bool | None = None
    tenant_id: str | None = None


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

    def _require_settings_access(request: Request) -> None:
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

        client_host = request.client.host if request.client else ""
        if svc.cfg.server.host not in {"127.0.0.1", "localhost", "::1"} and client_host not in {
            "127.0.0.1",
            "::1",
            "localhost",
            "testclient",
        }:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Remote access to /api/v1/system/settings is blocked unless "
                    "DELTARAG_ADMIN_TOKEN is configured."
                ),
            )

    @app.get("/api/v1/system/health", response_model=SystemHealth)
    async def system_health(probe: bool = Query(default=False)) -> SystemHealth:
        return await svc.health(probe_embedder=probe)

    @app.get("/api/v1/system/infrastructure")
    async def system_infrastructure() -> list[dict[str, Any]]:
        return svc.infrastructure_status()

    # --- Multi-Tenant Auth & RBAC (OpenWebUI + WeKnora Hybrid) ---

    def _extract_session_token(request: Request) -> str | None:
        cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if cookie:
            return cookie.strip()
        auth_h = request.headers.get("Authorization", "")
        if auth_h.lower().startswith("bearer "):
            return auth_h[7:].strip()
        return None

    async def _require_admin_user(request: Request) -> dict[str, Any] | None:
        status = await svc.rbac.get_status(_extract_session_token(request))
        if not status["initialized"]:
            return None
        user = status["current_user"]
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if not has_permission(user["role"], "users:manage"):
            raise HTTPException(status_code=403, detail="Admin role required.")
        return user

    @app.get("/api/v1/auth/status")
    async def auth_status(request: Request) -> dict[str, Any]:
        return await svc.rbac.get_status(_extract_session_token(request))

    @app.post("/api/v1/auth/register")
    async def auth_register(req: RegisterRequest, response: Response) -> dict[str, Any]:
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
            max_age=max_age,
        )
        return {"user": user, "token": token}

    @app.post("/api/v1/auth/logout")
    async def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        await svc.rbac.logout(_extract_session_token(request))
        response.delete_cookie(SESSION_COOKIE_NAME)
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

    @app.get("/api/v1/tenants")
    async def list_tenants(request: Request) -> list[dict[str, Any]]:
        status = await svc.rbac.get_status(_extract_session_token(request))
        return list(status["tenants"])

    @app.post("/api/v1/tenants")
    async def create_tenant(req: CreateTenantRequest, request: Request) -> dict[str, Any]:
        user = await _require_admin_user(request)
        try:
            return await svc.rbac.create_tenant(
                name=req.name,
                plan=req.plan,
                owner_user_id=user["user_id"] if user else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/admin/users")
    async def admin_list_users(request: Request) -> list[dict[str, Any]]:
        await _require_admin_user(request)
        return await svc.rbac.list_users()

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

    @app.get(
        "/api/v1/skills",
        dependencies=[Depends(_require_settings_access)],
    )
    async def list_skills() -> dict[str, Any]:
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

    @app.post("/api/v1/system/activate-staged")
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
                "name": "Cursor",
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
    async def list_chat_conversations() -> list[dict[str, Any]]:
        return await svc.storage.list_conversations(limit=60)

    @app.post("/api/v1/chat/conversations")
    async def create_chat_conversation(req: CreateConversationRequest) -> dict[str, Any]:
        return await svc.storage.create_conversation(
            conversation_id=str(uuid.uuid4()),
            collection_name=req.collection_name,
            title=req.title or "New Chat",
            model=req.model or svc.cfg.models.llm.model,
        )

    @app.patch("/api/v1/chat/conversations/{conversation_id}")
    async def update_chat_conversation(
        conversation_id: str, req: UpdateConversationRequest
    ) -> dict[str, Any]:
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
    async def delete_chat_conversation(conversation_id: str) -> dict[str, Any]:
        ok = await svc.storage.delete_conversation(conversation_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return {"deleted": conversation_id}

    @app.get("/api/v1/chat/conversations/{conversation_id}/messages")
    async def list_chat_messages(conversation_id: str) -> list[dict[str, Any]]:
        return await svc.storage.list_chat_messages(conversation_id)

    @app.delete("/api/v1/chat/conversations/{conversation_id}/messages/{message_id}")
    async def delete_chat_message(conversation_id: str, message_id: str) -> dict[str, Any]:
        ok = await svc.storage.delete_chat_message(conversation_id, message_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Message not found.")
        return {"deleted": message_id}

    @app.post("/api/v1/chat/conversations/{conversation_id}/stream")
    async def stream_chat_message(
        conversation_id: str,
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
        conv = await svc.storage.get_conversation(conversation_id)
        if not conv:
            await svc.storage.create_conversation(
                conversation_id=conversation_id,
                collection_name=collection_name,
                title=message.strip().splitlines()[0][:36] or "New Chat",
                model=model or svc.cfg.models.llm.model,
            )

        tools_list = json.loads(enabled_tools) if enabled_tools.strip() else None
        skills_list = json.loads(enabled_skills) if enabled_skills.strip() else None
        search_cols_list = json.loads(search_collections) if search_collections.strip() else None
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
    async def stop_chat_stream(conversation_id: str) -> dict[str, Any]:
        cancelled = await svc.stream_broker.cancel_conversation(conversation_id)
        return {"conversation_id": conversation_id, "cancelled": cancelled}

    @app.get("/api/v1/chat/conversations/{conversation_id}/active-stream")
    async def get_active_chat_stream(conversation_id: str) -> dict[str, Any]:
        snap = await svc.stream_broker.get_active_stream(conversation_id)
        return {"active": bool(snap and snap["active"]), "snapshot": snap}

    # --- Collections ---

    @app.get("/api/v1/collections", response_model=list[CollectionInfo])
    async def list_collections() -> list[CollectionInfo]:
        return await svc.list_collections()

    @app.post("/api/v1/collections", response_model=CollectionInfo)
    async def create_collection(req: CreateCollectionRequest) -> CollectionInfo:
        return await svc.ensure_collection(req.name, description=req.description)

    @app.delete("/api/v1/collections/{name}")
    async def delete_collection(name: str) -> dict[str, Any]:
        if name == "default":
            raise HTTPException(status_code=400, detail="Cannot delete the default collection.")
        purged = await svc.delete_collection(name)
        return {"deleted": name, "blobs_purged": purged}

    @app.post("/api/v1/collections/{name}/seed-demo", response_model=list[DiffReceipt])
    async def seed_demo(
        name: str,
        dataset: str = Query(default="saas_sla"),
    ) -> list[DiffReceipt]:
        try:
            return await svc.seed_demo(name, dataset=dataset)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/collections/{name}/compact")
    async def compact_collection(name: str) -> dict[str, Any]:
        try:
            return await svc.compact_collection(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/collections/{name}/commits")
    async def recent_commits(
        name: str, limit: int = Query(default=20, ge=1, le=100)
    ) -> list[dict[str, Any]]:
        return await svc.get_recent_commits(name, limit=limit)

    # --- Documents & Delta Ingestion ---

    @app.get("/api/v1/collections/{name}/documents", response_model=list[DocLineage])
    async def list_documents(name: str, include_deleted: bool = True) -> list[DocLineage]:
        return await svc.list_documents(name, include_deleted=include_deleted)

    @app.post("/api/v1/collections/{name}/documents/upsert-text", response_model=DiffReceipt)
    async def upsert_text(name: str, req: UpsertTextRequest) -> DiffReceipt:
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
        file: UploadFile = File(...),
        external_id: str | None = Form(default=None),
        title: str | None = Form(default=None),
        valid_from: str | None = Form(default=None),
        valid_to: str | None = Form(default=None),
        async_embed: bool = Form(default=False),
    ) -> DiffReceipt:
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
        hard_delete: bool = Query(default=False),
    ) -> DeleteReceipt:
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
    async def list_versions(name: str, lineage_id: str) -> list[DocVersion]:
        _ = name
        return await svc.list_versions(lineage_id)

    @app.get("/api/v1/collections/{name}/lineages/{lineage_id}/diff", response_model=VersionCompareResult)
    async def compare_versions(
        name: str,
        lineage_id: str,
        from_v: int | None = Query(default=None),
        to_v: int | None = Query(default=None),
    ) -> VersionCompareResult:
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
        version: int | None = Query(default=None),
        section_path: str = Query(default=""),
    ) -> dict[str, Any]:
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
    async def anchor_chain(name: str, anchor_id: str) -> list[ChunkRecord]:
        return await svc.get_anchor_chain(name, anchor_id)

    # --- Retrieval ---

    @app.post("/api/v1/collections/{name}/search", response_model=SearchResponse)
    async def search_json(name: str, req: SearchRequest) -> SearchResponse:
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

    # --- Local CAS Read-Only Serving ---

    @app.get("/blobs/{blob_path:path}")
    async def get_blob(blob_path: str) -> Response:
        try:
            data = svc.cas.read_bytes(f"blobs/{blob_path}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if data is None:
            raise HTTPException(status_code=404, detail="Blob not found")
        return Response(content=data, media_type="image/png")

    # --- Optional Built React+Vite SPA Fallback ---

    dist_dir = Path("frontend/dist").resolve()
    if svc.cfg.server.serve_frontend_dist and dist_dir.exists() and (dist_dir / "index.html").exists():

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            if full_path.startswith(("api/", "blobs/", "docs", "openapi.json")):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist_dir / full_path).resolve()
            if candidate.is_file() and str(candidate).startswith(str(dist_dir)):
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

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
