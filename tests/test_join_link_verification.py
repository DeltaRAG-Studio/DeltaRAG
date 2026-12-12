"""An open workspace link is not proof of mailbox ownership."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import test_storage_contract

from deltarag.interfaces.api import create_app

service = test_storage_contract.service
SIGNUP = {
    "email": "guest@example.test", "username": "Guest", "password": "testpassword",
    "accept_terms": True, "terms_version": "2026-12-06",
}


async def _invitations(service):
    rbac = service.rbac
    owner, _ = await rbac.register(
        username="Owner", email="owner@example.test", password="testpassword", email_verified=False,
    )
    assert owner["email_verified"]
    other = await rbac.create_tenant(name="Other team")
    invite = await rbac.create_workspace_invite(
        actor=owner, tenant_id=other["tenant_id"], email=SIGNUP["email"], role="admin",
    )
    link = await rbac.create_join_link(
        actor=owner, tenant_id="default", role="viewer", expires_in_days=1, max_uses=1,
    )
    return owner, link, invite


@pytest.mark.parametrize("route", ["register", "login-or-register", "session"])
async def test_join_respects_verification_and_preserves_invitation(service, monkeypatch, route):
    owner, link, invite = await _invitations(service)
    sent = []

    async def identity(_storage):
        return {"smtp": {"enabled": True, "require_verification": True}}

    async def capture(_config, *, to, text, **kwargs):
        assert to == SIGNUP["email"]
        link = next(line for line in text.splitlines() if "/login?verify=" in line)
        sent.append(parse_qs(urlsplit(link).query)["verify"][0])

    monkeypatch.setattr("deltarag.identity.load_identity", identity)
    monkeypatch.setattr("deltarag.interfaces.routers.identity.load_identity", identity)
    monkeypatch.setattr("deltarag.interfaces.routers.identity.send_email", capture)
    transport = httpx.ASGITransport(app=create_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        result = await client.post(f"/api/v1/auth/{route}", json={**SIGNUP, "join_token": link["token"]})
        assert result.status_code == 200
        body = result.json()
        assert not body["user"]["email_verified"]
        assert body["verification_required"] and not body["token"] and not client.cookies
        assert len(sent) == 1
        assert (await client.get("/api/v1/people")).status_code == 401
        assert (await client.post("/api/v1/auth/login", json=SIGNUP)).status_code == 403

        verified = await client.post("/api/v1/auth/verify-email", json={"token": sent[0]})
        assert verified.status_code == 200 and verified.json()["user"]["email_verified"]
        user = verified.json()["user"]
        assert user["tenant_roles"]["default"] == "viewer"
        assert invite["tenant_id"] not in user["tenant_ids"]
        links = await service.rbac.list_join_links(actor=owner, tenant_id="default")
        assert links[0]["use_count"] == 1
        incoming = (await client.get("/api/v1/people")).json()["incoming"]
        assert [row["invite_id"] for row in incoming] == [invite["invite_id"]]
        accepted = await client.post(f"/api/v1/people/invitations/{invite['invite_id']}/accept")
        assert accepted.status_code == 200
        assert accepted.json()["tenant_id"] == invite["tenant_id"]
        current = (await client.get("/api/v1/auth/status")).json()["current_user"]
        assert current["tenant_roles"][invite["tenant_id"]] == "admin"
        assert not (await client.get("/api/v1/people")).json()["incoming"]


@pytest.mark.parametrize("with_link", [True, False])
async def test_optional_verification_allows_login_but_not_email_invites(service, with_link):
    _, link, invite = await _invitations(service)
    transport = httpx.ASGITransport(app=create_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        signup = {**SIGNUP, "join_token": link["token"] if with_link else ""}
        created = await client.post("/api/v1/auth/register", json=signup)
        assert created.status_code == 200 and created.json()["token"]
        client.cookies.clear()
        logged_in = await client.post("/api/v1/auth/login", json=SIGNUP)
        assert logged_in.status_code == 200
        user = logged_in.json()["user"]
        assert not user["email_verified"]
        assert ("default" in user["tenant_ids"]) is with_link
        assert (await client.get("/api/v1/people")).json()["incoming"] == []
        path = f"/api/v1/people/invitations/{invite['invite_id']}"
        assert (await client.post(f"{path}/accept")).status_code == 403
        declined = await client.post(f"{path}/decline", json={"invite_id": invite["invite_id"]})
        assert declined.status_code == 403
        pending = await service.rbac.list_workspace_invites(invite["tenant_id"])
        assert pending[0]["status"] == "pending"
        current = (await client.get("/api/v1/auth/status")).json()["current_user"]
        assert invite["tenant_id"] not in current["tenant_ids"]


async def test_invite_operations_use_current_stored_verification(service):
    _, _, invite = await _invitations(service)
    user, token = await service.rbac.register(
        email=SIGNUP["email"], username="Guest", password=SIGNUP["password"], email_verified=False,
    )
    assert not token
    stale = {**user, "email_verified": True}
    directory = await service.rbac.workspace_directory(actor=stale, tenant_id=user["tenant_id"])
    assert directory["incoming"] == []
    for accept in (False, True):
        with pytest.raises(PermissionError):
            await service.rbac.respond_invite(actor=stale, invite_id=invite["invite_id"], accept=accept)


async def test_invite_operations_use_stored_email_not_session_snapshot(service):
    _, _, invite = await _invitations(service)
    verified, _ = await service.rbac.register(
        email="different@example.test", username="Different", password=SIGNUP["password"],
        email_verified=True,
    )
    stale = {**verified, "email": SIGNUP["email"]}
    directory = await service.rbac.workspace_directory(actor=stale, tenant_id=verified["tenant_id"])
    assert directory["incoming"] == []
    with pytest.raises(PermissionError):
        await service.rbac.respond_invite(actor=stale, invite_id=invite["invite_id"], accept=True)


async def test_addressed_invitation_still_grants_only_its_workspace(service):
    owner, link, invite = await _invitations(service)
    user, token = await service.rbac.register(
        email=SIGNUP["email"], username="Guest", password=SIGNUP["password"],
        email_verified=False, invite_token=invite["token"], join_token=link["token"],
    )
    assert token and user["email_verified"]
    assert user["tenant_roles"][invite["tenant_id"]] == "admin"
    assert "default" not in user["tenant_ids"]
    links = await service.rbac.list_join_links(actor=owner, tenant_id="default")
    assert links[0]["use_count"] == 0
