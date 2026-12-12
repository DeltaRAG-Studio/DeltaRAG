"""Connector authorization, secret handling, and tenant visibility."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.connectors.http import open_client
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app

SECRET = "super-secret-token-value"
SHA = "a" * 40


def _config(tmp_path: Path) -> DeltaRAGConfig:
    return DeltaRAGConfig.model_validate(
        {
            "storage": {
                "backend": "sqlite",
                "sqlite_path": str(tmp_path / "connectors.db"),
                "cas_dir": str(tmp_path / "blobs"),
            },
            "models": {"embedding": {"provider": "mock"}, "reranker": {"provider": "none"}},
        }
    )


def _register(client: TestClient, name: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{name}@example.test",
            "username": name,
            "password": "local-test-password",
        },
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _github(token: str | None = SECRET) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Docs",
        "provider": "github",
        "config": {"owner": "acme", "repo": "handbook", "ref": SHA, "docs_path": "docs"},
    }
    if token is not None:
        body["credentials"] = {"token": token}
    return body


def test_connector_authz_secrets_and_import_visibility(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DELTARAG_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    cfg = _config(tmp_path)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path.endswith("/contents/docs/guide.md"):
            return httpx.Response(
                200,
                json={
                    "type": "file",
                    "name": "guide.md",
                    "path": "docs/guide.md",
                    "sha": "b" * 40,
                    "encoding": "base64",
                    "content": "aGVsbG8=",
                },
            )
        if request.url.path.endswith("/contents/docs"):
            return httpx.Response(
                200,
                json=[
                    {"type": "file", "name": "guide.md", "path": "docs/guide.md", "sha": "b" * 40},
                    {"type": "file", "name": "main.py", "path": "docs/main.py", "sha": "c" * 40},
                    {"type": "symlink", "name": "link.md", "path": "docs/link.md", "sha": "d" * 40},
                ],
            )
        return httpx.Response(500, content=SECRET.encode())

    open_client.transport = httpx.MockTransport(handler)
    try:
        with TestClient(create_app(DeltaRAGService(cfg))) as client:
            platform = "/api/v1/platform/connectors"
            assert client.post(platform, json=_github()).status_code == 401
            assert client.get("/api/v1/connectors/providers").status_code == 401
            admin = _register(client, "owner")
            member = _register(client, "member")
            member_id = client.get("/api/v1/auth/status", headers=member).json()["current_user"]["user_id"]
            joined = client.patch(f"/api/v1/admin/users/{member_id}", headers=admin, json={"tenant_ids": ["default"]})
            assert joined.status_code == 200, joined.text
            switched = client.post("/api/v1/auth/switch-tenant", headers=member, json={"tenant_id": "default"})
            assert switched.status_code == 200, switched.text
            catalog = client.get("/api/v1/connectors/providers", headers=member)
            assert catalog.status_code == 200
            assert {row["id"] for row in catalog.json()["providers"]} >= {
                "github",
                "google_drive",
                "microsoft_graph",
                "notion",
                "feishu",
                "confluence",
            }
            assert "enqueue_file_ingest" in catalog.json()["import_method"]["enqueue"]
            assert client.post(platform, json=_github(), headers=member).status_code == 403
            leaked = client.post(
                platform,
                headers=admin,
                json={
                    "name": "Bad",
                    "provider": "github",
                    "credentials": {"token": SECRET},
                    "config": {
                        "owner": "acme",
                        "repo": "handbook",
                        "ref": "main",
                        "url": "http://169.254.169.254/",
                    },
                },
            )
            assert leaked.status_code == 400
            assert SECRET not in leaked.text and "169.254" not in leaked.text
            created = client.post(platform, json=_github(), headers=admin)
            assert created.status_code == 200, created.text
            assert SECRET not in created.text and created.json()["has_credentials"] is True
            connector_id = created.json()["id"]
            workspace = "/api/v1/workspaces/default/connectors"
            assert client.post(workspace, json=_github(), headers=member).status_code == 403
            assert (
                client.get(
                    "/api/v1/workspaces/missing-tenant/connectors", headers=admin
                ).status_code
                == 403
            )
            other = client.post("/api/v1/tenants", headers=admin, json={"name": "Other"})
            assert other.status_code == 200, other.text
            foreign = f"/api/v1/workspaces/{other.json()['tenant_id']}/connectors"
            assert client.get(foreign, headers=member).status_code == 403
            personal = "/api/v1/me/workspaces/default/connectors"
            owned = client.post(personal, json=_github(), headers=member)
            assert owned.status_code == 200, owned.text
            assert owned.json()["shared_publish_allowed"] is False
            ack = client.post(
                personal, headers=member, json={**_github(), "admin_publish_ack": True}
            )
            assert (
                ack.status_code == 400 and "acknowledgement" in ack.text and SECRET not in ack.text
            )
            visible = client.get("/api/v1/workspaces/default/connectors/importable", headers=member)
            assert visible.status_code == 200
            ids = {row["id"] for row in visible.json()}
            assert owned.json()["id"] in ids and connector_id not in ids
            admin_visible = client.get(
                "/api/v1/workspaces/default/connectors/importable", headers=admin
            )
            assert connector_id in {row["id"] for row in admin_visible.json()}
            assert owned.json()["id"] not in {row["id"] for row in admin_visible.json()}
            made = client.post("/api/v1/collections", headers=member, json={"name": "shared-kb"})
            assert made.status_code == 200, made.text
            for collection in ("shared-kb", made.json()["name"]):
                blocked = client.post(
                    f"{personal}/{owned.json()['id']}/download",
                    headers=member,
                    json={"item_id": "docs/guide.md", "collection": collection},
                )
                assert blocked.status_code == 403 and "acknowledgement" in blocked.text
            assert not calls
            listed = client.post(f"{platform}/{connector_id}/browse", headers=admin, json={})
            assert listed.status_code == 200, listed.text
            assert [row["name"] for row in listed.json()["items"]] == ["guide.md"]
            before = len(calls)
            bad_cursor = client.post(
                f"{platform}/{connector_id}/browse",
                headers=admin,
                json={"cursor": "https://evil.example/a"},
            )
            assert bad_cursor.status_code == 400 and "evil.example" not in bad_cursor.text
            assert len(calls) == before
            saved = client.post(
                f"{platform}/{connector_id}/download",
                headers=admin,
                json={"item_id": "docs/guide.md"},
            )
            assert saved.status_code == 200 and saved.json()["text"] == "hello"
            assert SECRET not in saved.text and saved.json()["external_id"].startswith(
                "connector:platform:"
            )
            failed = client.post(
                f"{platform}/{connector_id}/download",
                headers=admin,
                json={"item_id": "docs/missing.md"},
            )
            assert failed.status_code == 404 and SECRET not in failed.text
    finally:
        open_client.transport = None
    blob = "\n".join(
        row[0]
        for row in sqlite3.connect(cfg.storage.sqlite_path).execute(
            "select value_json from system_settings"
        )
    )
    assert SECRET not in blob and "enc:v1:" in blob
