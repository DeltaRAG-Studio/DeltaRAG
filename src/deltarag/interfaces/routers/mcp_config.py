from __future__ import annotations

import base64
import json
import platform
from pathlib import Path
from shlex import quote as shell_quote
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request

from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import load_identity
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.mcp_access import MCP_TOOL_SCOPES
from deltarag.interfaces.request_origin import resolve_request_origin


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


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/system/mcp-config")
    async def mcp_config(request: Request) -> dict[str, Any]:
        status = await svc.rbac.get_status(access.extract_session_token(request))
        user = status.get("current_user")
        valid_admin = access.valid_admin_token(request)
        if status.get("access_block") and not valid_admin:
            raise HTTPException(status_code=403, detail=status["access_block"])
        if status["initialized"] and not (user or valid_admin):
            raise HTTPException(status_code=401, detail="Authentication required.")
        platform_admin = (
            valid_admin or bool(user and user["role"] == "admin")
            or (not status["initialized"] and svc.cfg.server.is_loopback_bound())
        )
        local_install = platform_admin and not svc.cfg.demo.enabled
        project_root = str(Path.cwd().resolve()) if local_install else "<path-to-DeltaRAG>"
        uses_ui_secrets = False
        if local_install:
            settings_view = await svc.get_masked_settings()
            uses_ui_secrets = any(
                r.api_key_source == "ui"
                for r in (settings_view.embedding, settings_view.reranker, settings_view.llm)
            )
        identity = await load_identity(svc.storage)
        origin = resolve_request_origin(
            request, configured_base_url=identity.get("public_base_url", ""),
            trusted_proxy_ips=svc.cfg.server.trusted_proxy_ips,
        )
        ssl_detected = origin.startswith("https://")
        mcp_url = f"{origin}/mcp"
        stdio_server: dict[str, Any] = {
            "command": "uv",
            "args": ["--directory", project_root, "run", "deltarag-mcp"],
        }
        stdio_env = {}
        if status["initialized"] or not svc.cfg.server.is_loopback_bound():
            stdio_env["DELTARAG_API_KEY"] = "${DELTARAG_API_KEY}"
        if not uses_ui_secrets:
            stdio_env["DASHSCOPE_API_KEY"] = "${DASHSCOPE_API_KEY}"
        if stdio_env:
            stdio_server["env"] = stdio_env

        cursor_b64 = base64.b64encode(
            json.dumps(stdio_server, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        cursor_deeplink = f"cursor://anysphere.cursor-deeplink/mcp/install?name=deltarag&config={quote(cursor_b64)}"

        vscode_payload = json.dumps({"name": "deltarag", **stdio_server}, separators=(",", ":"))
        vscode_deeplink = f"vscode:mcp/install?{quote(vscode_payload)}"

        claude_code_cli = (
            f'claude mcp add deltarag -- uv --directory "{project_root}" run deltarag-mcp'
        )
        codex_cli = (
            f"codex mcp add deltarag --url {shell_quote(mcp_url)} "
            "--bearer-token-env-var DELTARAG_API_KEY"
        )

        paths = (
            {
                "cursor": Path("~/.cursor/mcp.json"),
                "claude_desktop": Path("~/.config/Claude/claude_desktop_config.json"),
                "windsurf": Path("~/.codeium/windsurf/mcp_config.json"),
                "cline": Path("~/.cline/mcp_settings.json"),
            }
            if not local_install
            else _resolve_harness_config_paths()
        )
        harnesses = [
            {
                "id": "cursor",
                "name": "Grok Build",
                "kind": "deeplink_and_local",
                "deeplink": cursor_deeplink,
                "config_path": str(paths["cursor"]),
                "can_local_install": local_install,
            },
            {
                "id": "claude_desktop",
                "name": "Claude Desktop",
                "kind": "local",
                "config_path": str(paths["claude_desktop"]),
                "can_local_install": local_install,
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
                "can_local_install": local_install,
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
            "project_root": project_root,
            "resolved_base_url": origin,
            "ssl_detected": ssl_detected,
            "shared_db_credentials": uses_ui_secrets,
            "stdio": {"mcpServers": {"deltarag": stdio_server}},
            "harnesses": harnesses,
            "streamable_http": {
                "mcpServers": {
                    "deltarag": {
                        "url": mcp_url,
                        "headers": {"Authorization": "Bearer ${DELTARAG_API_KEY}"},
                    }
                }
            },
            "tools": [
                {
                    "name": "list_collections",
                    "scopes": list(MCP_TOOL_SCOPES["list_collections"]),
                    "description": "Discover the knowledge bases this credential may read in its workspace, with document and chunk counters.",
                    "params": [],
                },
                {
                    "name": "list_files",
                    "scopes": list(MCP_TOOL_SCOPES["list_files"]),
                    "description": "List a knowledge base's documents newest-first, returning the external_id / lineage_id / version identifiers used by tree, diff and search tools.",
                    "params": ["collection", "include_deleted?", "limit?", "offset?"],
                },
                {
                    "name": "upsert_document",
                    "scopes": list(MCP_TOOL_SCOPES["upsert_document"]),
                    "description": "Incrementally ingest or update a document (BLAKE3 exact diff, SPLIT/MERGE DAG, optional future valid_from staging & LSM async embed).",
                    "params": [
                        "collection",
                        "external_id",
                        "content?",
                        "file_path?",
                        "title?",
                        "valid_from?",
                        "async_embed?",
                    ],
                },
                {
                    "name": "delete_document",
                    "scopes": list(MCP_TOOL_SCOPES["delete_document"]),
                    "description": "Soft-archive (zero-ghost immediately, time-travel preserved) or hard-purge a document and dereference CAS blobs.",
                    "params": ["collection", "external_id", "hard_delete?"],
                },
                {
                    "name": "search_latest",
                    "scopes": list(MCP_TOOL_SCOPES["search_latest"]),
                    "description": "3-way modality-stratified search against CURRENT active chunks (0% stale/future contamination) with RRF/PoTAS fusion & Anti-Black-Hole TOC soft scoping.",
                    "params": [
                        "collection",
                        "query",
                        "image_path?",
                        "top_k?",
                        "mode?",
                        "fusion_mode?",
                        "tree_boost?",
                    ],
                },
                {
                    "name": "routed_search",
                    "scopes": list(MCP_TOOL_SCOPES["routed_search"]),
                    "description": "Route between hybrid retrieval, section drilldown, and blended evidence.",
                    "params": [
                        "collection", "query", "top_k?", "route_mode?", "lineage_id?",
                        "external_id?", "lineage_ids?", "section_path?", "at_time?", "at_tx_time?",
                        "temporal_mode?", "latency_mode?", "fusion_mode?", "tree_boost_enabled?",
                        "historical_tree_boost?", "version_a?", "version_b?", "max_drilldown_sections?",
                        "max_section_chunks?", "intent_routing?", "outline_rerank?",
                    ],
                },
                {
                    "name": "web_fetch",
                    "scopes": list(MCP_TOOL_SCOPES["web_fetch"]),
                    "description": "Read the text of a public HTTP(S) URL using the configured fetch provider.",
                    "params": ["url"],
                },
                {
                    "name": "time_travel_search",
                    "scopes": list(MCP_TOOL_SCOPES["time_travel_search"]),
                    "description": "True bi-temporal query: reconstruct knowledge valid at `at_time` (business valid time), optionally `as_known_at` (system audit tx time).",
                    "params": ["collection", "query", "at_time", "as_known_at?", "top_k?", "historical_tree_boost?"],
                },
                {
                    "name": "compare_versions",
                    "scopes": list(MCP_TOOL_SCOPES["compare_versions"]),
                    "description": "Zero-vector Merkle TOC Tree Diff (with RENAME detection) + Evolution DAG (MODIFIED/SPLIT/MERGE) comparison.",
                    "params": ["collection", "external_id", "version_a?", "version_b?"],
                },
                {
                    "name": "browse_doc_tree",
                    "scopes": list(MCP_TOOL_SCOPES["browse_doc_tree"]),
                    "description": "PageIndex-style hierarchical TOC navigation by version or by the same at_time / as_known_at snapshot used in time_travel_search.",
                    "params": ["collection", "external_id", "version?", "section_path?", "at_time?", "as_known_at?"],
                },
            ],
        }

    @router.post(
        "/api/v1/system/mcp-install/{harness}",
        dependencies=[Depends(access.require_platform_admin)],
    )
    async def install_mcp_to_harness(harness: str) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Host MCP harness installation")
        paths = _resolve_harness_config_paths()
        if harness not in paths:
            raise HTTPException(status_code=400, detail=f"Unsupported harness: {harness}")

        target_path = paths[harness]
        project_root = str(Path.cwd().resolve())
        entry = {
            "command": "uv",
            "args": ["--directory", project_root, "run", "deltarag-mcp"],
            "env": {"DELTARAG_API_KEY": "${DELTARAG_API_KEY}"},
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

    return router
