from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deltarag.auth import hash_password, verify_password
from deltarag.config import DeltaRAGConfig
from deltarag.engine.chat_engine import suggested_models_for_config
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.storage.adapters import (
    InMemoryEventBus,
    QdrantVectorAdapter,
    RustFSBlobStore,
    inspect_infrastructure_readiness,
)


def _make_service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "rbac.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    return DeltaRAGService(cfg)


def test_scrypt_password_hashing() -> None:
    hashed = hash_password("DeltaRAG-2026!")
    assert hashed.startswith("scrypt$")
    assert verify_password("DeltaRAG-2026!", hashed) is True
    assert verify_password("wrong-password", hashed) is False


def test_configured_only_chat_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    svc = _make_service(tmp_path)
    # Unconfigured OpenAI-compat without key returns NO models
    svc.cfg.models.llm.provider = "openai_compat"
    svc.cfg.models.llm.api_key = None
    assert suggested_models_for_config(svc) == []

    # Configured single model returns ONLY that model (plus default_model if distinct)
    svc.cfg.models.llm.api_key = "sk-test-key"
    svc.cfg.models.llm.model = "qwen3.5-plus"
    svc.cfg.models.llm.default_model = "qwen3.5-flash"
    models = suggested_models_for_config(svc)
    assert [m["id"] for m in models] == ["qwen3.5-plus", "qwen3.5-flash"]


def test_enterprise_infrastructure_adapters_and_sigv4() -> None:
    cfg = DeltaRAGConfig()
    items = inspect_infrastructure_readiness(cfg.storage)
    ids = [i["id"] for i in items]
    assert ids == ["postgresql", "rustfs", "qdrant", "redis"]
    connected = inspect_infrastructure_readiness(
        cfg.storage,
        parser_backend="mineru",
        mineru_endpoint="http://mineru-user:secret@mineru:8000/api",
        demo_enabled=True,
        demo_workspace="Live Demo",
    )
    extra = {item["id"]: item for item in connected}
    assert extra["mineru"]["active"] is True
    assert extra["mineru"]["mode"] == "Remote parser"
    assert extra["mineru"]["endpoint"] == "http://mineru:8000"
    assert extra["demo"]["mode"] == "Live Demo"
    assert "secret" not in json.dumps(connected)
    official = inspect_infrastructure_readiness(
        cfg.storage,
        parser_backend="mineru",
        mineru_endpoint="https://mineru.net/api/v4",
    )
    assert official[-1]["id"] == "mineru"
    assert official[-1]["mode"] == "Official cloud"
    assert official[-1]["endpoint"] == "https://mineru.net"

    # RustFS SigV4 signing produces deterministic valid AWS4 headers
    rustfs = RustFSBlobStore(
        endpoint_url="http://127.0.0.1:9000",
        bucket="deltarag-blobs",
        access_key="deltarag",
        secret_key="deltaragsecret",
    )
    url, headers = rustfs._sigv4_headers("PUT", "blobs/ab/test.png", b"hello-rustfs")
    assert url == "http://127.0.0.1:9000/deltarag-blobs/blobs/ab/test.png"
    assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=deltarag/")
    assert "X-Amz-Content-Sha256" in headers

    # Qdrant adapter collection naming & headers
    qdrant = QdrantVectorAdapter(url="http://127.0.0.1:6333", api_key="qkey", collection_prefix="dr_")
    assert qdrant._col("default") == "dr_default"
    assert qdrant._headers()["api-key"] == "qkey"


@pytest.mark.asyncio
async def test_inmemory_event_bus_background_replay() -> None:
    bus = InMemoryEventBus()
    bus.begin_stream("s1")
    await bus.publish_event("s1", {"type": "content", "delta": "hello "})
    await bus.publish_event("s1", {"type": "content", "delta": "world"})
    await bus.finish_stream("s1")

    replayed = [ev async for ev in bus.subscribe("s1")]
    assert len(replayed) == 2
    assert "".join(e["delta"] for e in replayed) == "hello world"
    assert await bus.is_active("s1") is False


def test_multitenant_rbac_openwebui_weknora_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    svc = _make_service(tmp_path)
    app = create_app(svc)

    with TestClient(app) as client:
        # 0. Initially uninitialized
        st0 = client.get("/api/v1/auth/status").json()
        assert st0["initialized"] is False

        # 1. First user automatically becomes Admin of default workspace
        r1 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "admin@deltarag.dev",
                "username": "Alice Admin",
                "password": "password123",
                "tenant_name": "Acme Core",
            },
        )
        assert r1.status_code == 200
        admin_data = r1.json()
        assert admin_data["user"]["role"] == "admin"
        admin_token = admin_data["token"]

        # 2. Admin creates a second tenant workspace
        tn = client.post(
            "/api/v1/tenants",
            json={"name": "Research Lab", "plan": "enterprise"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert tn.status_code == 200
        lab_id = tn.json()["tenant_id"]

        # 3. Second user registers -> gets default 'member' role
        r2 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "bob@deltarag.dev",
                "username": "Bob Member",
                "password": "password123",
            },
        )
        assert r2.status_code == 200
        bob = r2.json()["user"]
        bob_token = r2.json()["token"]
        assert bob["role"] == "member"

        # 4. Member CANNOT access admin user management or switch into unauthorized tenant
        client.cookies.clear()
        assert (
            client.get(
                "/api/v1/admin/users",
                headers={"Authorization": f"Bearer {bob_token}"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/switch-tenant",
                json={"tenant_id": lab_id},
                headers={"Authorization": f"Bearer {bob_token}"},
            ).status_code
            == 403
        )

        # 5. Admin lists users & changes Bob's role to viewer and assigns tenant
        users = client.get(
            "/api/v1/admin/users",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).json()
        assert len(users) == 2

        upd = client.patch(
            f"/api/v1/admin/users/{bob['user_id']}",
            json={"role": "viewer", "tenant_id": lab_id},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert upd.status_code == 200
        assert upd.json()["role"] == "viewer"

        # 6. Admin cannot demote the last admin
        bad_demote = client.patch(
            f"/api/v1/admin/users/{admin_data['user']['user_id']}",
            json={"role": "member"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert bad_demote.status_code == 400
        assert "platform administrator" in bad_demote.json()["detail"]

        # 7. Infrastructure status endpoint works
        infra = client.get("/api/v1/system/infrastructure", headers={"Authorization": f"Bearer {admin_token}"}).json()
        assert len(infra) == 4

        # 8. Admin updates login/registration security policy
        pol = client.patch(
            "/api/v1/admin/policy",
            json={
                "min_password_length": 10,
                "session_ttl_hours": 72,
                "allowed_email_domains": ["acme.io"],
                "allow_workspace_creation": False,
            },
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert pol.status_code == 200
        assert pol.json()["min_password_length"] == 10
        assert pol.json()["allowed_email_domains"] == ["acme.io"]

        # Domain restriction blocks non-matching email (403 Forbidden)
        blocked_domain = client.post(
            "/api/v1/auth/register",
            json={
                "email": "charlie@other.com",
                "username": "Charlie",
                "password": "longpassword123",
            },
        )
        assert blocked_domain.status_code == 403

        # Password min length blocks password shorter than dynamic policy (10 chars)
        short_pw = client.post(
            "/api/v1/auth/register",
            json={
                "email": "charlie@acme.io",
                "username": "Charlie",
                "password": "eightchr",
            },
        )
        assert short_pw.status_code == 400

        # Valid registration succeeds & login with remember_me=False works
        ok_reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "charlie@acme.io",
                "username": "Charlie",
                "password": "longpassword123",
                "tenant_name": "ShouldBeIgnored",
            },
        )
        assert ok_reg.status_code == 200
        account = ok_reg.json()["user"]
        assert account["tenant_ids"] == [account["home_tenant_id"]]
        assert account["tenant_id"] != admin_data["user"]["tenant_id"]
        assert account["effective_role"] == "admin"

        login_short = client.post(
            "/api/v1/auth/login",
            json={
                "email": "charlie@acme.io",
                "password": "longpassword123",
                "remember_me": False,
            },
        )
        assert login_short.status_code == 200

        # 9. Workspace data isolation: collections, documents & conversations are isolated per tenant
        client.cookies.clear()
        admin_h = {"Authorization": f"Bearer {admin_token}"}
        # Switch admin back to default workspace
        assert (
            client.post(
                "/api/v1/auth/switch-tenant",
                json={"tenant_id": "default"},
                headers=admin_h,
            ).status_code
            == 200
        )
        default_cols = client.get("/api/v1/collections", headers=admin_h).json()
        assert any(c["name"] == "default" for c in default_cols)
        default_conv = client.post(
            "/api/v1/chat/conversations",
            json={"collection_name": "default", "title": "Default Secret Chat"},
            headers=admin_h,
        ).json()
        assert default_conv["title"] == "Default Secret Chat"

        # Switch admin to Research Lab workspace -> default collections & conversations MUST NOT leak
        assert (
            client.post(
                "/api/v1/auth/switch-tenant",
                json={"tenant_id": lab_id},
                headers=admin_h,
            ).status_code
            == 200
        )
        lab_cols = client.get("/api/v1/collections", headers=admin_h).json()
        assert len(lab_cols) >= 1
        assert all(c["name"] != "default" for c in lab_cols)

        lab_convs = client.get("/api/v1/chat/conversations", headers=admin_h).json()
        assert all(c["conversation_id"] != default_conv["conversation_id"] for c in lab_convs)

        # Direct cross-tenant access to default collection / conversation is forbidden (403)
        assert (
            client.get("/api/v1/collections/default/documents", headers=admin_h).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/chat/conversations/{default_conv['conversation_id']}/messages",
                headers=admin_h,
            ).status_code
            == 403
        )

        # 10. Tenant PATCH & DELETE work cleanly (200 OK), and default tenant cannot be deleted (400)
        renamed = client.patch(
            f"/api/v1/tenants/{lab_id}",
            json={"name": "Research Lab Renamed", "plan": "team"},
            headers=admin_h,
        )
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Research Lab Renamed"

        assert client.delete("/api/v1/tenants/default", headers=admin_h).status_code == 400
        deleted = client.delete(f"/api/v1/tenants/{lab_id}", headers=admin_h)
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] == lab_id

        # 11. Admin direct member creation, per-workspace role override, settings RBAC & user deletion
        ws2 = client.post(
            "/api/v1/tenants",
            json={"name": "Product Team", "plan": "team"},
            headers=admin_h,
        ).json()
        ws2_id = ws2["tenant_id"]

        created_user = client.post(
            "/api/v1/admin/users",
            json={
                "email": "diana@acme.io",
                "username": "Diana",
                "password": "longpassword123",
                "role": "member",
                "tenant_ids": ["default", ws2_id],
                "tenant_roles": {ws2_id: "viewer"},
            },
            headers=admin_h,
        )
        assert created_user.status_code == 200
        diana = created_user.json()
        assert diana["tenant_roles"] == {ws2_id: "viewer", diana["home_tenant_id"]: "admin"}

        # Login as Diana
        diana_login = client.post(
            "/api/v1/auth/login",
            json={"email": "diana@acme.io", "password": "longpassword123"},
        ).json()
        diana_h = {"Authorization": f"Bearer {diana_login['token']}"}

        # Non-admin Diana is blocked from system settings (403)
        assert client.get("/api/v1/system/settings", headers=diana_h).status_code == 403

        # Switch Diana to Product Team where her per-workspace role override is 'viewer'
        assert (
            client.post(
                "/api/v1/auth/switch-tenant",
                json={"tenant_id": ws2_id},
                headers=diana_h,
            ).status_code
            == 200
        )
        ws2_cols = client.get("/api/v1/collections", headers=diana_h).json()
        assert len(ws2_cols) >= 1
        # Viewer in Product Team CANNOT write documents (403)
        assert (
            client.post(
                f"/api/v1/collections/{ws2_cols[0]['name']}/documents/upsert-text",
                json={"external_id": "blocked.md", "content": "# Blocked"},
                headers=diana_h,
            ).status_code
            == 403
        )

        # Admin deletes Diana (200 OK), and cannot delete self (400)
        assert (
            client.delete(
                f"/api/v1/admin/users/{admin_data['user']['user_id']}", headers=admin_h
            ).status_code
            == 400
        )
        assert (
            client.delete(f"/api/v1/admin/users/{diana['user_id']}", headers=admin_h).status_code
            == 200
        )

        # 12. User profile update, avatar upload, and password change
        prof = client.patch(
            "/api/v1/auth/profile",
            json={
                "username": "Alice Lead",
                "title": "RAG Architect",
                "bio": "Building DeltaRAG",
                "avatar_color": "#1d4ed8",
            },
            headers=admin_h,
        )
        assert prof.status_code == 200
        assert prof.json()["user"]["username"] == "Alice Lead"
        assert prof.json()["user"]["bio"] == "Building DeltaRAG"
        assert prof.json()["user"]["title"] == "RAG Architect"

        # Minimal valid 1x1 PNG upload as avatar
        png_1x1 = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x00"
            b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        av = client.post(
            "/api/v1/auth/profile/avatar",
            files={"file": ("avatar.png", png_1x1, "image/png")},
            headers=admin_h,
        )
        assert av.status_code == 200
        assert av.json()["avatar_url"].startswith("/blobs/")

        # Change password: wrong current password -> 400, right password -> 200
        bad_cpw = client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "wrongpassword", "new_password": "newstrongpassword1"},
            headers=admin_h,
        )
        assert bad_cpw.status_code == 400
        ok_cpw = client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "password123", "new_password": "newstrongpassword1"},
            headers=admin_h,
        )
        assert ok_cpw.status_code == 200


@pytest.mark.asyncio
async def test_official_benchmark_sample_datasets_listed_and_seedable(tmp_path, monkeypatch):
    import json

    from deltarag.engine import public_samples
    from deltarag.engine.demo_seed import seed_demo_documents
    from tests.sample_pack_http import isolate_cache, release_bytes

    isolate_cache(monkeypatch, tmp_path / "sample-cache", release_bytes([]))
    monkeypatch.setattr(public_samples, "DATASETS_DIR", tmp_path)
    studio = tmp_path / "studio"
    studio.mkdir()
    (studio / "beir_scifact.json").write_text(
        json.dumps(
            {
                "documents": [
                    {
                        "external_id": "beir/scifact/1.md",
                        "title": "Reference",
                        "text": "A labeled passage.",
                    }
                ],
                "cases": [
                    {"query": "Which passage is labeled?", "expected_sources": ["Reference"]}
                ],
            }
        )
    )
    datasets = {row["id"]: row for row in public_samples.list_sample_datasets()}
    assert set(datasets) == {
        "beir_scifact",
        "beir_nfcorpus",
        "beir_fiqa",
        "hotpotqa_distractor",
        "vidore_tatdqa",
        "nist_fips203",
        "ultradomain_agriculture",
        "ultradomain_cs",
        "ultradomain_legal",
        "ultradomain_mix",
        "dynamic_sla_policy",
        "dynamic_architecture_rfc",
    }
    assert datasets["beir_scifact"]["unavailable_reason"] is None
    assert datasets["beir_scifact"]["commits_count"] == 1
    assert datasets["beir_scifact"]["cases"][0]["expected_sources"] == ["Reference"]
    assert datasets["vidore_tatdqa"]["unavailable_reason"] == "missing"
    ready = {name for name, row in datasets.items() if row["unavailable_reason"] is None}
    assert ready == {
        "beir_scifact", "beir_nfcorpus", "beir_fiqa", "hotpotqa_distractor",
        "dynamic_sla_policy", "dynamic_architecture_rfc",
    }

    svc = _make_service(tmp_path)
    await svc.start()
    try:
        receipts = await seed_demo_documents(svc, "bench_scifact", dataset="all")
        assert len(receipts) == sum(datasets[name]["commits_count"] for name in ready)
        assert receipts[0].external_id == "beir/scifact/1.md"
        assert receipts[0].version == 1
        with pytest.raises(ValueError, match="unavailable"):
            await seed_demo_documents(svc, "bench_scifact", dataset="vidore_tatdqa")
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_federated_multi_kb_and_selected_files_search(tmp_path: Path) -> None:
    from deltarag.engine.chat_engine import execute_mcp_tool

    svc = _make_service(tmp_path)
    await svc.start()
    try:
        r_a1 = await svc.upsert_text(
            collection_name="kb_alpha",
            external_id="alpha-pricing.md",
            title="Alpha Pricing Guide",
            text_content="# Pricing\n\nAlpha enterprise plan costs 499 USD per seat monthly.",
        )
        r_a2 = await svc.upsert_text(
            collection_name="kb_alpha",
            external_id="alpha-security.md",
            title="Alpha Security Policy",
            text_content="# Security\n\nAlpha encrypts all tokens using AES-256-GCM and KMS rotation.",
        )
        await svc.upsert_text(
            collection_name="kb_beta",
            external_id="beta-pricing.md",
            title="Beta Pricing Addendum",
            text_content="# Pricing\n\nBeta enterprise discount offers 25 percent off annual billing.",
        )

        # 1. Joint search across kb_alpha + kb_beta returns hits from both KBs
        res_multi = await execute_mcp_tool(
            svc,
            collection_name="kb_alpha",
            tool_name="search_latest",
            arguments={"query": "enterprise pricing plan discount", "top_k": 5},
            default_collections=["kb_alpha", "kb_beta"],
        )
        assert res_multi["ok"] is True
        assert set(res_multi["searched_collections"]) == {"kb_alpha", "kb_beta"}
        hit_cols = {h["collection"] for h in res_multi["hits"]}
        assert "kb_alpha" in hit_cols and "kb_beta" in hit_cols

        assert all(hit["score_kind"] for hit in res_multi["hits"])
        assert res_multi["abstained"] is False
        filtered = await execute_mcp_tool(
            svc,
            collection_name="kb_alpha",
            tool_name="search_latest",
            arguments={"query": "enterprise pricing plan discount", "min_score": 100},
        )
        assert filtered["abstained"] is True
        assert filtered["abstention_reason"] == "below_min_score"
        assert filtered["above_threshold_count"] == 0
        assert filtered["hits"] == []

        # 2. Scoped search restricted to ONLY alpha-security.md excludes alpha-pricing.md & beta-pricing.md
        res_file = await execute_mcp_tool(
            svc,
            collection_name="kb_alpha",
            tool_name="search_latest",
            arguments={"query": "Alpha pricing encryption", "top_k": 5},
            default_collections=["kb_alpha", "kb_beta"],
            default_lineage_ids=[r_a2.lineage_id],
        )
        assert res_file["ok"] is True
        assert len(res_file["hits"]) >= 1
        assert all(h["lineage_id"] == r_a2.lineage_id for h in res_file["hits"])
        assert all(h["lineage_id"] != r_a1.lineage_id for h in res_file["hits"])
    finally:
        await svc.stop()

