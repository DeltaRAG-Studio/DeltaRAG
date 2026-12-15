"""End-to-end tests for Online Demo Mode (DELTARAG_DEMO_MODE=true)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig, DemoConfig, StorageConfig, load_config
from deltarag.engine.demo_mode import DEMO_SHOWCASE_CONV_ID
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def _make_demo_config(tmp_path: Path, *, rate_limit_rpm: int = 60, seed_50p: bool = True) -> DeltaRAGConfig:
    return DeltaRAGConfig(
        storage=StorageConfig(
            backend="sqlite",
            sqlite_path=str(tmp_path / "demo.db"),
            cas_dir=str(tmp_path / "blobs"),
        ),
        demo=DemoConfig(
            enabled=True,
            rate_limit_rpm=rate_limit_rpm,
            seed_50page_pdf=seed_50p,
            seed_public_samples=False,
            seed_benchmark=True,
        ),
    )


def test_demo_mode_forces_zero_cost_config_even_with_env_keys(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DELTARAG_DEMO_MODE", "true")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-should-be-ignored")
    monkeypatch.setenv("DELTARAG_EMBED_PROVIDER", "dashscope")
    monkeypatch.setenv("DELTARAG_RERANK_PROVIDER", "dashscope")
    monkeypatch.setenv("DELTARAG_SQLITE_PATH", str(tmp_path / "env_demo.db"))
    monkeypatch.setenv("DELTARAG_CAS_DIR", str(tmp_path / "env_blobs"))

    cfg = load_config(config_path=tmp_path / "missing.yaml")
    assert cfg.demo.enabled is True
    assert cfg.models.embedding.provider == "mock"
    assert cfg.models.reranker.provider == "mock"
    assert cfg.models.llm.provider == "none"
    assert cfg.models.web_search.provider == "none"
    assert cfg.models.web_fetch.provider == "none"
    assert cfg.models.web_fetch.available() is False
    assert cfg.server.mcp_stdio_enabled is False
    assert cfg.server.allow_local_provider_urls is False
    assert cfg.auth.allow_open_signup is False


def test_demo_visitor_cannot_create_a_workspace(tmp_path: Path) -> None:
    cfg = _make_demo_config(tmp_path, seed_50p=False)
    cfg.demo.seed_benchmark = False
    cfg.demo.seed_public_samples = False
    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/demo-login")
        assert login.status_code == 200, login.text
        created = client.post(
            "/api/v1/tenants",
            headers={"Authorization": f"Bearer {login.json()['token']}"},
            json={"name": "Visitor lab"},
        )
        assert created.status_code == 403


def test_demo_login_disabled_when_demo_mode_off(tmp_path: Path) -> None:
    cfg = DeltaRAGConfig(
        storage=StorageConfig(
            backend="sqlite",
            sqlite_path=str(tmp_path / "normal.db"),
            cas_dir=str(tmp_path / "blobs"),
        ),
    )
    app = create_app(DeltaRAGService(cfg))
    with TestClient(app) as client:
        status = client.get("/api/v1/auth/status").json()
        assert status["demo_mode"] is False
        assert status["demo"]["enabled"] is False
        resp = client.post("/api/v1/auth/demo-login")
        assert resp.status_code == 404


def test_demo_and_production_share_entrypoint_with_isolated_sessions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = _make_demo_config(tmp_path, seed_50p=False)
    cfg.demo.seed_benchmark = False
    cfg.server.host = "0.0.0.0"
    cfg.server.cookie_secure = False
    config_path = tmp_path / "coexistence.yaml"
    config_path.write_text(cfg.model_dump_json(), encoding="utf-8")
    monkeypatch.setenv("DELTARAG_CONFIG", str(config_path))
    monkeypatch.setenv("DELTARAG_DEMO_MODE", "true")
    monkeypatch.setenv("DELTARAG_BOOTSTRAP_TOKEN", "production-bootstrap")
    app = create_app()

    with TestClient(app) as client:
        status = client.get("/api/v1/auth/status").json()
        assert status["demo"]["enabled"] is True
        assert status["demo_mode"] is False
        assert status["initialized"] is False
        assert client.get("/api/v1/auth/providers").json()["passkey"] is True

        credentials = {"email": "owner@example.com", "password": "production-password"}
        new_user = {**credentials, "username": "Owner"}
        assert client.post("/api/v1/auth/register", json=new_user).status_code == 401
        registered = client.post(
            "/api/v1/auth/register", json=new_user,
            headers={"X-DeltaRAG-Bootstrap-Token": "production-bootstrap"},
        )
        assert registered.status_code == 200, registered.text
        production_headers = {"Authorization": f"Bearer {registered.json()['token']}"}
        assert client.post("/api/v1/collections", json={"name": "production-only"}).status_code == 200

        demo_login = client.post("/api/v1/auth/demo-login")
        assert demo_login.status_code == 200, demo_login.text
        demo_token = demo_login.json()["token"]
        status = client.get("/api/v1/auth/status").json()
        assert status["demo_mode"] is True
        assert status["current_user"]["role"] == "viewer"
        assert client.get("/api/v1/auth/providers").json()["passkey"] is False
        collections = client.get("/api/v1/collections").json()
        assert "finance-reports" in {item["name"] for item in collections}
        assert "production-only" not in {item["name"] for item in collections}
        assert client.post("/api/v1/collections", json={"name": "demo-write"}).status_code == 403
        assert client.post("/api/v1/auth/register", json=new_user).status_code == 403

        collections = client.get("/api/v1/collections", headers=production_headers).json()
        assert "production-only" in {item["name"] for item in collections}
        assert "finance-reports" not in {item["name"] for item in collections}

        assert client.post("/api/v1/auth/logout").status_code == 200
        client.cookies.set("deltarag_session", demo_token)
        status = client.get("/api/v1/auth/status").json()
        assert status["initialized"] is True
        assert status["demo_mode"] is False
        assert status["current_user"] is None
        assert client.get("/api/v1/collections").status_code == 401
        assert client.post("/api/v1/auth/login", json=credentials).status_code == 200
        status = client.get("/api/v1/auth/status").json()
        assert status["demo_mode"] is False
        assert status["current_user"]["role"] == "admin"
        assert client.post("/api/v1/auth/logout").status_code == 200
        signup = client.post(
            "/api/v1/auth/register",
            json={"email": "member@example.com", "username": "Member", "password": "signup-password"},
        )
        assert signup.status_code == 200, signup.text
        assert signup.json()["user"]["role"] == "member"


def test_demo_bootstrap_seeding_and_viewer_experience(tmp_path: Path) -> None:
    cfg = _make_demo_config(tmp_path, seed_50p=True)
    app = create_app(DeltaRAGService(cfg))

    with TestClient(app) as client:
        # 1. Health & auth status reflect online demo mode cleanly
        health = client.get("/api/v1/system/health")
        assert health.status_code == 200
        assert health.json()["demo_mode"] is True

        status = client.get("/api/v1/auth/status").json()
        assert status["initialized"] is True
        assert status["demo_mode"] is False
        assert status["allow_open_signup"] is False
        assert status["current_user"] is None

        providers = client.get("/api/v1/auth/providers").json()
        assert providers["passkey"] is False
        assert providers["github"] is False

        # 2. One-click demo login issues viewer session cookie
        login_resp = client.post("/api/v1/auth/demo-login")
        assert login_resp.status_code == 200
        body = login_resp.json()
        assert body["demo_mode"] is True
        assert body["user"]["role"] == "viewer"
        assert body["user"]["email"] == "demo@deltarag.local"

        # 3. Multi-version seeded collections exist (default, finance-reports, operations-50p-pdf)
        cols = client.get("/api/v1/collections").json()
        col_names = {c["name"] for c in cols}
        assert {"default", "finance-reports", "operations-50p-pdf"} <= col_names

        # 50-page PDF has 5 versions with Stage-0 page-skip on v2 and staged future chunks on v5
        ops_docs = client.get("/api/v1/collections/operations-50p-pdf/documents").json()
        assert len(ops_docs) == 1
        assert ops_docs[0]["current_version"] == 5
        ops_col = next(c for c in cols if c["name"] == "operations-50p-pdf")
        assert ops_col["staged_chunks"] > 0

        ops_commits = client.get("/api/v1/collections/operations-50p-pdf/commits").json()
        v2_commit = next(c for c in ops_commits if c["version"] == 2)
        assert v2_commit["diff_summary"]["pages_total"] == 50
        assert v2_commit["diff_summary"]["pages_skipped"] >= 45

        # Finance collection has scheduled future guidance isolated in chunks_staged
        fin_col = next(c for c in cols if c["name"] == "finance-reports")
        assert fin_col["staged_chunks"] > 0

        # Latest search works cleanly and does not leak future staged content
        search_resp = client.post(
            "/api/v1/collections/operations-50p-pdf/search",
            json={"query": "ORCHIDLIMIT", "top_k": 5},
        )
        assert search_resp.status_code == 200
        hits = search_resp.json()["hits"]
        assert any("ORCHIDLIMIT 60 days" in h["chunk"]["text_content"] for h in hits)
        assert not any("MAGENTAFUTURE" in h["chunk"]["text_content"] for h in hits)

        # Historical time-travel search works cleanly with human-friendly spaced dates (e.g. 50 days ago = v1)
        past_ts = (datetime.now(UTC) - timedelta(days=50)).isoformat()
        tt_resp = client.post(
            "/api/v1/collections/operations-50p-pdf/search",
            json={
                "query": "ORCHIDLIMIT",
                "temporal_mode": "point_in_time",
                "at_time": past_ts,
                "top_k": 5,
            },
        )
        assert tt_resp.status_code == 200
        tt_hits = tt_resp.json()["hits"]
        assert any("ORCHIDLIMIT 30 days" in h["chunk"]["text_content"] for h in tt_hits)
        assert not any("ORCHIDLIMIT 60 days" in h["chunk"]["text_content"] for h in tt_hits)

        # Seeded visual chart blobs are readable by Demo Visitor (200 image/png)
        default_search = client.post(
            "/api/v1/collections/default/search",
            json={"query": "Q3 Multimodal Ingestion Latency", "top_k": 5},
        )
        assert default_search.status_code == 200
        visual_uri = next(
            (h["chunk"]["blob_uri"] for h in default_search.json()["hits"] if h["chunk"].get("blob_uri")),
            None,
        )
        assert visual_uri is not None
        blob_resp = client.get(f"/{visual_uri.lstrip('/')}")
        assert blob_resp.status_code == 200
        assert blob_resp.headers["content-type"].startswith("image/")

        # MCP config sanitizes host paths and disables local harness installation in demo mode
        mcp_cfg = client.get("/api/v1/system/mcp-config").json()
        assert "<path-to-DeltaRAG>" in mcp_cfg["stdio"]["mcpServers"]["deltarag"]["args"]
        assert all(h["can_local_install"] is False for h in mcp_cfg["harnesses"])

        # 4. Pre-seeded showcase conversation is readable and fully immutable
        convs = client.get("/api/v1/chat/conversations").json()
        assert any(c["conversation_id"] == DEMO_SHOWCASE_CONV_ID for c in convs)
        msgs = client.get(f"/api/v1/chat/conversations/{DEMO_SHOWCASE_CONV_ID}/messages").json()
        assert len(msgs) >= 2
        assert client.delete(f"/api/v1/chat/conversations/{DEMO_SHOWCASE_CONV_ID}").status_code == 403
        assert (
            client.patch(
                f"/api/v1/chat/conversations/{DEMO_SHOWCASE_CONV_ID}",
                json={"title": "Vandalized"},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/api/v1/chat/conversations/{DEMO_SHOWCASE_CONV_ID}/messages/{msgs[0]['message_id']}"
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/chat/conversations/{DEMO_SHOWCASE_CONV_ID}/regenerate-title"
            ).status_code
            == 403
        )

        # Visitor can create a new chat and receive zero-LLM demo retrieval results
        new_conv = client.post(
            "/api/v1/chat/conversations",
            json={"collection_name": "default", "title": "Visitor Test"},
        )
        assert new_conv.status_code == 200
        cid = new_conv.json()["conversation_id"]

        stream_resp = client.post(
            f"/api/v1/chat/conversations/{cid}/stream",
            data={"message": "Starter pricing", "collection_name": "default"},
        )
        assert stream_resp.status_code == 200
        assert "search_latest" in stream_resp.text
        assert "/kb/doc/" in stream_resp.text

        # Oversized chat message & chat file uploads are rejected
        assert (
            client.post(
                f"/api/v1/chat/conversations/{cid}/stream",
                data={"message": "x" * 2500, "collection_name": "default"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/chat/conversations/{cid}/stream",
                data={"message": "hello", "collection_name": "default"},
                files={"files": ("notes.txt", b"hello", "text/plain")},
            ).status_code
            == 400
        )

        # 5. Benchmark page works for demo viewer: pre-seeded run visible + deltarag_core runnable
        ds_resp = client.get("/api/v1/benchmark/datasets")
        assert ds_resp.status_code == 200
        ds_items = {d["id"]: d for d in ds_resp.json()["datasets"]}
        assert ds_items["deltarag_core"]["available"] is True
        for ds_id, item in ds_items.items():
            if ds_id != "deltarag_core":
                assert item["available"] is False
                assert item["demo_restricted"] is True

        runs_resp = client.get("/api/v1/benchmark/runs")
        assert runs_resp.status_code == 200
        assert len(runs_resp.json()["runs"]) >= 1
        assert runs_resp.json()["runs"][0]["dataset"] == "deltarag_core"

        # Disallowed benchmark datasets are blocked with 403
        assert (
            client.post(
                "/api/v1/benchmark/runs",
                json={"dataset": "beir_scifact", "mode": "full"},
            ).status_code
            == 403
        )
        # Built-in deltarag_core benchmark can be started by viewer
        run_start = client.post(
            "/api/v1/benchmark/runs",
            json={"dataset": "deltarag_core", "mode": "full"},
        )
        assert run_start.status_code in {200, 409}


def test_demo_mode_locks_all_dangerous_and_mutation_endpoints(tmp_path: Path) -> None:
    cfg = _make_demo_config(tmp_path, seed_50p=False)
    app = create_app(DeltaRAGService(cfg))

    with TestClient(app) as client:
        # Registration disabled even before signing in
        assert (
            client.post(
                "/api/v1/auth/register",
                json={
                    "email": "attacker@example.com",
                    "username": "attacker",
                    "password": "password123",
                    "accept_terms": True,
                    "terms_version": "2026-01",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/login-or-register",
                json={
                    "email": "attacker@example.com",
                    "password": "password123",
                    "accept_terms": True,
                    "terms_version": "2026-01",
                },
            ).status_code
            == 403
        )

        # Sign in as demo viewer
        assert client.post("/api/v1/auth/demo-login").status_code == 200
        seed = client.post("/api/v1/collections/default/seed-demo", params={"dataset": "dynamic"})
        assert seed.status_code == 403
        assert "Demo dataset ingestion" in seed.json()["detail"]

        # Profile, password, avatar, IM, sharing, editor assist, web_fetch, collections/docs write all blocked
        assert client.patch("/api/v1/auth/profile", json={"username": "Vandal"}).status_code == 403
        assert (
            client.post(
                "/api/v1/auth/change-password",
                json={"current_password": "old", "new_password": "newpassword123"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/tools/web-fetch",
                json={"url": "https://example.com"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/im/channels",
                json={"platform": "telegram", "name": "bot", "credentials": {"bot_token": "x"}},
            ).status_code
            == 403
        )
        assert (
            client.put(
                f"/api/v1/chat/conversations/{DEMO_SHOWCASE_CONV_ID}/share",
                json={"scope": "public"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/editor/assist",
                json={"action": "improve", "text": "hello"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/collections",
                json={"name": "rogue-kb", "description": "no"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/collections/default/documents/upsert-text",
                json={"external_id": "x.md", "title": "x", "content": "hacked"},
            ).status_code
            == 403
        )
        # Global settings, provider keys, external MCP blocked
        assert (
            client.put(
                "/api/v1/system/settings",
                json={"embedding": {"provider": "dashscope", "model": "qwen3-vl-embedding"}},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/system/settings/test-connection",
                json={"role": "embedding", "provider": "dashscope", "model": "qwen3-vl-embedding"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/mcp/external",
                json={"name": "evil", "transport": "stdio", "command": "/bin/sh"},
            ).status_code
            == 403
        )
        git = client.get("/git/default.git/info/refs", params={"service": "git-upload-pack"})
        assert git.status_code == 403
        assert "Git remote" in git.json()["detail"]
        pushed = client.post("/git/default.git/git-receive-pack", content=b"0000")
        assert pushed.status_code == 403
        connector = client.post(
            "/api/v1/workspaces/default/connectors",
            json={"name": "Drive", "provider": "github", "enabled": True, "config": {}},
        )
        assert connector.status_code == 403
        assert "Connector configuration" in connector.json()["detail"]


def test_demo_mode_locks_settings_even_with_admin_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DELTARAG_ADMIN_TOKEN", "super-secret-admin-token")
    cfg = _make_demo_config(tmp_path, seed_50p=False)
    app = create_app(DeltaRAGService(cfg))

    with TestClient(app) as client:
        headers = {"X-DeltaRAG-Admin-Token": "super-secret-admin-token"}
        assert (
            client.put(
                "/api/v1/system/settings",
                headers=headers,
                json={
                    "embedding": {
                        "provider": "dashscope",
                        "model": "qwen3-vl-embedding",
                        "base_url": "https://dashscope.aliyuncs.com/api/v1",
                    }
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/system/settings/test-connection",
                headers=headers,
                json={"role": "embedding", "provider": "dashscope", "model": "qwen3-vl-embedding"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/mcp/external",
                headers=headers,
                json={"name": "evil", "transport": "stdio", "command": "/bin/sh"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/platform/settings/provider-keys",
                headers=headers,
                json={
                    "provider": "dashscope",
                    "base_url": "https://dashscope.aliyuncs.com/api/v1",
                    "label": "demo-key",
                    "key": "sk-test-123",
                },
            ).status_code
            == 403
        )
        assert (
            client.post("/api/v1/system/mcp-install/cursor", headers=headers).status_code == 403
        )
        assert (
            client.post("/api/v1/system/activate-staged", headers=headers).status_code == 403
        )


def test_deploy_sh_demo_mode_plan(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["sh", "scripts/deploy.sh", "--demo", "--proxy", "nginx", "--plan"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "mode=demo" in res.stdout
    assert "data=./data/demo" in res.stdout
    assert "services=app nginx" in res.stdout

    latest = subprocess.run(
        ["sh", "scripts/deploy.sh", "--full", "--latest", "--plan"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "mode=full" in latest.stdout
    assert "image=ghcr.io/deltarag-studio/deltarag:latest" in latest.stdout

    au_plan = subprocess.run(
        [
            "sh",
            "scripts/deploy.sh",
            "--demo",
            "--proxy",
            "caddy",
            "--auto-update",
            "--scheduler",
            "systemd",
            "--interval",
            "5",
            "--data-dir",
            str(tmp_path / "demo"),
            "--plan",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "action=auto-update" in au_plan.stdout
    assert "interval=5m" in au_plan.stdout
    assert "scheduler=systemd" in au_plan.stdout
    assert "--demo --proxy 'caddy'" in au_plan.stdout

    # Non-interactive --auto-update must refuse without explicit --yes consent
    no_consent = subprocess.run(
        ["sh", "scripts/deploy.sh", "--auto-update", "--data-dir", str(tmp_path / "consent")],
        cwd=repo_root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_consent.returncode == 2
    assert "--yes" in no_consent.stderr

    # Single auto-update check exits cleanly when current version matches latest release
    data_dir = tmp_path / "uptodate"
    data_dir.mkdir()
    (data_dir / ".deployment-version").write_text("v0.2.5\n", encoding="utf-8")
    release_file = tmp_path / "latest.json"
    release_file.write_text('{"tag_name": "v0.2.5"}\n', encoding="utf-8")
    up_to_date = subprocess.run(
        [
            "sh",
            "scripts/deploy.sh",
            "--lite",
            "--data-dir",
            str(data_dir),
            "--auto-update-once",
        ],
        cwd=repo_root,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "DELTARAG_RELEASE_API_URL": release_file.as_uri()},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Up to date (v0.2.5)" in up_to_date.stdout

    bad = subprocess.run(
        ["sh", "scripts/deploy.sh", "--proxy", "unknown", "--plan"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0


def test_demo_mode_rate_limit_enforced(tmp_path: Path) -> None:
    cfg = _make_demo_config(tmp_path, rate_limit_rpm=5, seed_50p=False)
    app = create_app(DeltaRAGService(cfg))

    with TestClient(app) as client:
        for _ in range(5):
            resp = client.post("/api/v1/auth/demo-login")
            assert resp.status_code == 200
        limited = client.post("/api/v1/auth/demo-login")
        assert limited.status_code == 429
        assert "Retry-After" in limited.headers


def test_demo_full_plan_keeps_enterprise_services() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["sh", "scripts/deploy.sh", "--demo-full", "--plan"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "mode=demo-full" in res.stdout
    assert "data=./data/demo-full" in res.stdout
    # The demo entry must not cost the production stack its backing services.
    for service in ("paradedb", "qdrant", "rustfs", "redis"):
        assert service in res.stdout


def test_demo_full_rejects_vllm_and_ollama() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    for flag in ("--vllm", "--ollama"):
        res = subprocess.run(
            ["sh", "scripts/deploy.sh", "--demo-full", flag, "--plan"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 2
        assert "Demo mode uses mock models" in res.stderr


def test_demo_full_compose_separates_sandbox_from_production_storage() -> None:
    """The sandbox must never share storage with the PostgreSQL production side."""
    repo_root = Path(__file__).resolve().parents[1]
    compose = (repo_root / "docker-compose.demo-full.yml").read_text(encoding="utf-8")

    assert "DELTARAG_STORAGE_BACKEND: postgres" in compose
    assert "DELTARAG_DEMO_MODE" in compose
    sandbox_dir = "/app/data/demo-sandbox"
    assert f"DELTARAG_DEMO_SANDBOX_DIR: {sandbox_dir}" in compose
    # Production CAS must stay outside the sandbox so sandbox_config() accepts it.
    assert "DELTARAG_CAS_DIR: /app/data/blobs" in compose
    assert "/app/data/demo-sandbox/blobs" not in compose


def test_sandbox_config_keeps_production_backend_on_postgres(tmp_path: Path) -> None:
    """Production stays on PostgreSQL while the sandbox falls back to SQLite."""
    from deltarag.interfaces.demo_dispatch import sandbox_config

    cfg = DeltaRAGConfig(
        storage=StorageConfig(
            backend="postgres",
            postgres_dsn="postgresql://deltarag:deltarag@paradedb:5432/deltarag",
            sqlite_path=str(tmp_path / "deltarag.db"),
            cas_dir=str(tmp_path / "blobs"),
        ),
        demo=DemoConfig(enabled=True, sandbox_dir=str(tmp_path / "demo-sandbox")),
    )

    sandbox = sandbox_config(cfg)

    assert cfg.storage.backend == "postgres"
    assert sandbox.storage.backend == "sqlite"
    assert sandbox.storage.sqlite_path == str(tmp_path / "demo-sandbox" / "deltarag.db")
    assert sandbox.storage.cas_dir == str(tmp_path / "demo-sandbox" / "blobs")
    # Production master key resolves next to the CAS dir, sandbox next to its own db.
    assert Path(cfg.storage.cas_dir).parent / ".master.key" != (
        Path(sandbox.storage.sqlite_path).parent / ".master.key"
    )


def test_demo_visitor_can_save_a_personal_chat_model(tmp_path: Path) -> None:
    cfg = _make_demo_config(tmp_path, seed_50p=False)
    cfg.demo.seed_benchmark = False
    app = create_app(DeltaRAGService(cfg))

    with TestClient(app) as client:
        assert client.post("/api/v1/auth/demo-login").status_code == 200
        created = client.post(
            "/api/v1/me/settings/models",
            json={
                "name": "Demo chat",
                "provider": "openai_compat",
                "model": "gpt-4o-mini",
                "url": "https://api.openai.com/v1",
                "secret": "sk-demo",
            },
        )
        assert created.status_code == 200, created.text
        model_id = created.json()["id"]
        listed = client.get("/api/v1/me/settings/models")
        assert listed.status_code == 200
        assert model_id in {item["id"] for item in listed.json()}
        defaults = client.put(
            "/api/v1/me/workspaces/default/settings/defaults",
            json={"chat": model_id},
        )
        assert defaults.status_code == 200, defaults.text
        assert defaults.json()["chat"] == model_id
        meta = client.get("/api/v1/chat/meta")
        assert meta.status_code == 200, meta.text
        assert meta.json()["default_model"] == model_id

        local = client.post(
            "/api/v1/me/settings/models",
            json={"name": "Local", "provider": "ollama", "model": "qwen", "url": "http://127.0.0.1:11434"},
        )
        assert local.status_code == 400
        assert client.post("/api/v1/me/settings/mcp", json={"name": "Tools", "url": "https://mcp.example.test"}).status_code == 403
        assert client.post(
            "/api/v1/platform/settings/models",
            json={"name": "Platform", "provider": "openai_compat", "model": "gpt-4o-mini", "url": "https://api.openai.com/v1"},
        ).status_code == 403
        assert client.put("/api/v1/system/settings", json={"llm": {"model": "gpt-4o-mini"}}).status_code == 403
        for index in range(27):
            extra = client.post(
                "/api/v1/me/settings/models",
                json={
                    "name": f"Extra {index}",
                    "provider": "openai_compat",
                    "model": "gpt-4o-mini",
                    "url": "https://api.openai.com/v1",
                },
            )
            assert extra.status_code == 200, extra.text
        limited = client.post(
            "/api/v1/me/settings/models",
            json={"name": "Too many", "provider": "openai_compat", "model": "gpt-4o-mini", "url": "https://api.openai.com/v1"},
        )
        assert limited.status_code == 429
