"""Account and workspace moderation holds."""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request
from test_usage_api_interop import _make_service

from deltarag.interfaces.api import create_app
from deltarag.interfaces.deps import RequestAccess


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _block(response: httpx.Response) -> dict:
    detail = response.json().get("detail")
    assert isinstance(detail, dict), response.text
    return detail


async def _admin(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "owner@example.com",
            "username": "owner",
            "password": "password123",
            "accept_terms": True,
            "terms_version": "2026-12-06",
        },
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


@pytest.mark.asyncio
async def test_holds_are_reversible_and_do_not_leak_admin_email(tmp_path):
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(svc)
    try:
        async with _client(app) as client, _client(app) as anon:
            admin_headers = await _admin(client)
            public = (await anon.get("/api/v1/auth/status")).json()
            assert not public.get("platform_contact_email")
            assert "owner@example.com" not in (await anon.get("/api/v1/auth/status")).text

            created = await client.post("/api/v1/tenants", json={"name": "Lab", "plan": "team"}, headers=admin_headers)
            assert created.status_code == 200, created.text
            lab = created.json()["tenant_id"]
            member = await svc.rbac.create_user_admin(
                email="member@example.com",
                username="member",
                password="password123",
                role="member",
                tenant_ids=[lab, "default"],
            )
            logged = await client.post(
                "/api/v1/auth/login",
                json={"email": "member@example.com", "password": "password123"},
            )
            assert logged.status_code == 200, logged.text
            member_headers = {"Authorization": f"Bearer {logged.json()['token']}"}

            banned = await client.post(
                f"/api/v1/auth/moderation/workspaces/{lab}",
                json={"status": "banned", "reason": "Policy review"},
                headers=admin_headers,
            )
            assert banned.status_code == 200, banned.text
            lab_view = next(item for item in (await client.get("/api/v1/tenants", headers=admin_headers)).json() if item["tenant_id"] == lab)
            assert lab_view["access_status"] == "banned"
            assert lab_view["access_reason"] == "Policy review"
            assert lab_view["member_count"] >= 1
            assert lab_view["collection_count"] >= 0

            blocked = await client.get("/api/v1/collections", headers=member_headers)
            assert blocked.status_code == 403
            detail = _block(blocked)
            assert detail["scope"] == "workspace" and detail["status"] == "banned"
            assert set(detail["recovery_tenant_ids"]) == {"default", member["home_tenant_id"]}
            assert detail["appeal_email"] == "owner@example.com"

            direct = await client.get(f"/api/v1/workspaces/{lab}/api-keys", headers=admin_headers)
            assert direct.status_code == 403 and _block(direct)["status"] == "banned"
            assert (await client.get("/api/v1/workspaces/default/api-keys", headers=admin_headers)).status_code == 200

            switched = await client.post(
                "/api/v1/auth/switch-tenant", json={"tenant_id": "default"}, headers=member_headers
            )
            assert switched.status_code == 200, switched.text
            assert (await client.get("/api/v1/collections", headers=member_headers)).status_code == 200
            refused = await client.post(
                "/api/v1/auth/switch-tenant", json={"tenant_id": lab}, headers=member_headers
            )
            assert refused.status_code == 403 and _block(refused)["status"] == "banned"

            admin = (await client.get("/api/v1/auth/status", headers=admin_headers)).json()["current_user"]
            assert (await client.post(
                f"/api/v1/auth/moderation/users/{admin['user_id']}",
                json={"status": "banned"},
                headers=admin_headers,
            )).status_code == 400
            assert (await client.post(
                f"/api/v1/auth/moderation/users/{admin['user_id']}",
                json={"status": "disabled"},
                headers=admin_headers,
            )).status_code == 400

            user_ban = await client.post(
                f"/api/v1/auth/moderation/users/{member['user_id']}",
                json={"status": "disabled", "reason": "Paused"},
                headers=admin_headers,
            )
            assert user_ban.status_code == 200, user_ban.text
            held = _block(await client.get("/api/v1/collections", headers=member_headers))
            assert held["scope"] == "user" and held["status"] == "disabled" and held["reason"] == "Paused"
            rows = (await client.get("/api/v1/admin/users", headers=admin_headers)).json()
            assert any(row["user_id"] == member["user_id"] and row["email"] == "member@example.com" for row in rows)

            wrong = await anon.post(
                "/api/v1/auth/login", json={"email": "member@example.com", "password": "nope"}
            )
            assert wrong.status_code == 401
            assert "owner@example.com" not in wrong.text
            assert "disabled" not in wrong.text.lower()

            proved = await anon.post(
                "/api/v1/auth/login", json={"email": "member@example.com", "password": "password123"}
            )
            assert proved.status_code == 200, proved.text
            proved_status = await anon.get("/api/v1/auth/status")
            assert proved_status.json()["access_block"]["appeal_email"] == "owner@example.com"
            assert proved_status.json()["current_user"]["user_id"] == member["user_id"]
            await anon.post("/api/v1/auth/logout")

            assert (await client.post(
                f"/api/v1/auth/moderation/users/{member['user_id']}",
                json={"status": "active"},
                headers=admin_headers,
            )).status_code == 200
            assert (await client.get("/api/v1/collections", headers=member_headers)).status_code == 200

            second = await client.post(
                "/api/v1/admin/users",
                json={
                    "email": "second@example.com",
                    "username": "second",
                    "password": "password123",
                    "role": "admin",
                },
                headers=admin_headers,
            )
            assert second.status_code == 200, second.text
            await client.post(
                f"/api/v1/auth/moderation/users/{member['user_id']}",
                json={"status": "banned", "reason": "Abuse"},
                headers=admin_headers,
            )
            quiet = _block(await client.get("/api/v1/collections", headers=member_headers))
            assert quiet["status"] == "banned"
            assert "appeal_email" not in quiet
            assert (await anon.get("/api/v1/auth/status")).json().get("platform_contact_email") in {None, ""}

            designated = await client.put(
                "/api/v1/auth/moderation/appeal-contact",
                json={"user_id": second.json()["user_id"]},
                headers=admin_headers,
            )
            assert designated.status_code == 200, designated.text
            assert (await anon.get("/api/v1/auth/status")).json()["platform_contact_email"] == "second@example.com"
            visible = _block(await client.get("/api/v1/collections", headers=member_headers))
            assert visible["appeal_email"] == "second@example.com"
            assert "owner@example.com" not in visible["appeal_email"]
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_keys_passkey_oauth_and_demo_use_the_same_hold(tmp_path):
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(svc)
    try:
        async with _client(app) as client:
            admin_headers = await _admin(client)
            admin = (await client.get("/api/v1/auth/status", headers=admin_headers)).json()["current_user"]
            _view, plaintext = await svc.create_api_key(
                name="ops", scopes=["search:read"], tenant_id="default", created_by=admin["user_id"]
            )
            await svc.rbac.set_workspace_access(
                actor_user_id=admin["user_id"], tenant_id="default", status="disabled", reason="Maintenance",
            )
            request = Request({
                "type": "http",
                "headers": [(b"authorization", f"Bearer {plaintext}".encode())],
            })
            with pytest.raises(HTTPException) as raised:
                await RequestAccess(svc).authorize_programmatic(request, scope="search:read")
            assert raised.value.detail["code"] == "access_blocked"
            assert raised.value.detail["status"] == "disabled"
            assert await svc.authenticate_api_key(plaintext)
            mcp = await client.get("/mcp", headers={"Authorization": f"Bearer {plaintext}"})
            assert mcp.status_code == 403
            assert mcp.json()["detail"]["status"] == "disabled"
            assert (await client.post(
                "/api/v1/auth/moderation/workspaces/default",
                json={"status": "active"},
                headers=admin_headers,
            )).status_code == 200

            member = await svc.rbac.create_user_admin(
                email="member@example.com", username="member", password="password123", role="member"
            )
            logged = await client.post(
                "/api/v1/auth/login", json={"email": "member@example.com", "password": "password123"}
            )
            token = logged.json()["token"]
            await svc.rbac.add_passkey(token, credential_id="cred-1", cose_key_b64="aa", sign_count=1, name="Key")
            await svc.rbac.set_user_access(
                actor_user_id=admin["user_id"], user_id=member["user_id"], status="banned", reason="Abuse"
            )
            _user, passkey_token = await svc.rbac.finish_passkey_login("cred-1", 2)
            assert (await svc.rbac.get_status(passkey_token))["access_block"]["status"] == "banned"
            oauth_user, oauth_token = await svc.rbac.complete_oauth(
                provider="github", subject="gh-1", email="member@example.com", username="member"
            )
            assert oauth_user["access_status"] == "banned"
            assert (await svc.rbac.get_status(oauth_token))["access_block"]["scope"] == "user"

            svc.cfg.demo.enabled = True
            await svc.rbac.ensure_demo_accounts()
            state_email = "demo@deltarag.local"
            demo_user = next(
                user for user in (await client.get("/api/v1/admin/users", headers=admin_headers)).json()
                if user["email"] == state_email
            )
            await svc.rbac.set_user_access(
                actor_user_id=admin["user_id"], user_id=demo_user["user_id"], status="disabled", reason="Demo hold"
            )
            demo = await client.post("/api/v1/auth/demo-login")
            assert demo.status_code == 403
            demo_block = _block(demo)
            assert demo_block["status"] == "disabled"
            assert demo_block["scope"] == "user"
            assert "appeal_email" not in demo_block
            assert "owner@example.com" not in demo.text
    finally:
        await svc.stop()
