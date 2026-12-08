from __future__ import annotations

from fastapi.testclient import TestClient
from test_usage_api_interop import _make_service

from deltarag.interfaces.api import create_app


def _register(client: TestClient, name: str) -> tuple[dict, dict[str, str]]:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": f"{name}@example.test", "username": name, "password": "password123"},
    )
    assert response.is_success, response.text
    account = response.json()
    return account["user"], {"Authorization": f"Bearer {account['token']}"}


def test_signup_creates_private_workspace_and_bounds_api_keys_by_account_role(tmp_path):
    with TestClient(create_app(_make_service(tmp_path))) as client:
        platform, admin = _register(client, "Platform")
        first, first_auth = _register(client, "Alice")
        second, second_auth = _register(client, "Carol")
        assert platform["home_tenant_id"] == "default"
        assert first["role"] == "member" and first["effective_role"] == "admin"
        home = first["home_tenant_id"]
        assert first["tenant_ids"] == [home] and first["tenant_roles"] == {home: "admin"}
        assert len({"default", home, second["home_tenant_id"]}) == 3
        workspace = client.get("/api/v1/tenants", headers=first_auth).json()
        assert [(entry["tenant_id"], entry["owner_user_id"]) for entry in workspace] == [
            (home, first["user_id"]),
        ]
        assert {entry["tenant_id"] for entry in client.get("/api/v1/tenants", headers=admin).json()} == {
            "default", home, second["home_tenant_id"],
        }
        assert client.post(
            "/api/v1/auth/switch-tenant", headers=second_auth, json={"tenant_id": home},
        ).status_code == 403
        collection = client.get("/api/v1/collections", headers=first_auth).json()[0]["name"]

        endpoint = f"/api/v1/workspaces/{home}/api-keys"
        catalog = {item["scope"] for item in client.get(f"{endpoint}/scopes", headers=first_auth).json()}
        assert {"docs:read", "ingest:write"} <= catalog and "docs:purge" not in catalog
        refused = client.post(endpoint, headers=first_auth, json={"name": "Max", "scopes": ["docs:purge"]})
        assert refused.status_code == 403
        assert client.get(endpoint, headers=second_auth).status_code == 403
        key = client.post(endpoint, headers=first_auth, json={
            "name": "Manual", "scopes": ["docs:read", "ingest:write"],
        }).json()
        credential = {"Authorization": f"Bearer {key['plaintext']}"}
        request = {"collection": collection, "external_id": "source.md", "content": "# Test permissions"}
        assert client.post("/api/v1/tools/ingest-text", headers=credential, json=request).is_success

        demoted = client.patch(f"/api/v1/admin/users/{first['user_id']}", headers=admin, json={"role": "viewer"})
        assert demoted.json()["tenant_roles"][home] == "admin"
        assert client.post("/api/v1/tools/ingest-text", headers=credential, json=request).status_code == 403
        reduced = {item["scope"] for item in client.get(f"{endpoint}/scopes", headers=first_auth).json()}
        assert "docs:read" in reduced and "ingest:write" not in reduced


def test_deleting_an_owned_workspace_does_not_add_the_owner_to_default(tmp_path):
    with TestClient(create_app(_make_service(tmp_path))) as client:
        _platform, admin = _register(client, "Platform")
        owner, auth = _register(client, "Alice")
        home = owner["home_tenant_id"]
        assert client.delete(f"/api/v1/tenants/{home}", headers=admin).is_success
        current = client.get("/api/v1/auth/status", headers=auth).json()["current_user"]
        replacement = current["home_tenant_id"]
        assert replacement not in {"default", home}
        assert current["tenant_ids"] == [replacement]
        assert current["effective_role"] == "admin"


async def test_oauth_creates_workspace_once(tmp_path):
    service = _make_service(tmp_path)
    await service.start()
    try:
        await service.rbac.register(email="admin@example.test", username="Platform", password="password123")
        args = {
            "provider": "github", "subject": "fixture-42", "email": "authed@example.test", "username": "Auth",
        }
        first, _ = await service.rbac.complete_oauth(**args, terms_version="2026-12-06")
        second, _ = await service.rbac.complete_oauth(**args)
        assert first["home_tenant_id"] == second["home_tenant_id"] != "default"
        assert first["effective_role"] == "admin"
    finally:
        await service.stop()
