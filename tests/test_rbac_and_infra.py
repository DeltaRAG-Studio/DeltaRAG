from __future__ import annotations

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

        # 7. Infrastructure status endpoint works
        infra = client.get("/api/v1/system/infrastructure").json()
        assert len(infra) == 4
