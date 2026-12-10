from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import IDENTITY_CONFIG_KEY, read_state, render_verification_email, sign_state
from deltarag.im_channels import public_channel, upsert_channel
from deltarag.interfaces.api import create_app
from deltarag.interfaces.routers import identity as identity_router
from deltarag.webauthn import cose_es256, verify_assertion


def _service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "identity.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    return DeltaRAGService(cfg)


@pytest.fixture
def smtp_client(tmp_path, monkeypatch):
    svc = _service(tmp_path)
    send_email = AsyncMock()
    monkeypatch.setattr(identity_router, "send_email", send_email)
    with TestClient(create_app(svc)) as client:
        admin = client.post("/api/v1/auth/register", json={
            "email": "admin@example.test",
            "username": "Mail Admin",
            "password": "fixture-password",
        })
        assert admin.status_code == 200, admin.text
        yield client, svc, send_email


def test_smtp_test_uses_unsaved_draft_without_persisting(smtp_client) -> None:
    client, svc, send_email = smtp_client
    before = client.portal.call(svc.storage.get_setting, IDENTITY_CONFIG_KEY)
    response = client.post("/api/v1/identity/smtp/test", json={
        "smtp": {
            "enabled": False,
            "host": " smtp.example.test ",
            "from_address": "sender@example.test",
            "port": 465,
            "security": "ssl",
        }
    })
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "to": "admin@example.test"}
    send_email.assert_awaited_once()
    smtp = send_email.await_args.args[0]["smtp"]
    assert smtp["enabled"] is True
    assert smtp["host"] == "smtp.example.test"
    assert smtp["from_address"] == "sender@example.test"
    assert smtp["port"] == 465
    assert smtp["security"] == "ssl"
    message = send_email.await_args.kwargs
    assert message["subject"] == "DeltaRAG SMTP test"
    assert "http://testserver/login" in message["html"]
    assert "SMTP delivery works" in message["html"]
    assert "Open DeltaRAG Studio" in message["text"]
    assert client.portal.call(svc.storage.get_setting, IDENTITY_CONFIG_KEY) == before


@pytest.mark.parametrize(("draft_patch", "expected_password"), [
    (None, "saved-password"),
    ({}, "saved-password"),
    ({"clear_password": True}, ""),
])
def test_smtp_test_respects_saved_password(smtp_client, draft_patch, expected_password) -> None:
    client, svc, send_email = smtp_client
    response = client.put("/api/v1/identity/config", json={"smtp": {
        "enabled": True,
        "host": "saved.example.test",
        "from_address": "saved@example.test",
        "username": "smtp-user",
        "password": "saved-password",
    }})
    assert response.status_code == 200, response.text
    before = client.portal.call(svc.storage.get_setting, IDENTITY_CONFIG_KEY)
    payload = {"to": "other@example.test"}
    if draft_patch is not None:
        payload["smtp"] = {
            "host": "draft.example.test",
            "from_address": "draft@example.test",
            **draft_patch,
        }
    response = client.post("/api/v1/identity/smtp/test", json=payload)
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "to": "other@example.test"}
    send_email.assert_awaited_once()
    smtp = send_email.await_args.args[0]["smtp"]
    assert smtp["password"] == expected_password
    assert smtp["username"] == "smtp-user"
    assert smtp["host"] == ("saved.example.test" if draft_patch is None else "draft.example.test")
    assert client.portal.call(svc.storage.get_setting, IDENTITY_CONFIG_KEY) == before


@pytest.mark.parametrize("draft", [
    {"from_address": "sender@example.test"},
    {"host": "smtp.example.test"},
    {"host": "  ", "from_address": "sender@example.test"},
    {"host": "smtp.example.test", "from_address": None},
])
def test_smtp_test_requires_draft_host_and_sender(smtp_client, draft) -> None:
    client, _, send_email = smtp_client
    response = client.post("/api/v1/identity/smtp/test", json={"smtp": draft})
    assert response.status_code == 400
    assert response.json() == {"detail": "Enter SMTP host and sender address to test."}
    send_email.assert_not_awaited()


def test_passkey_assertion_verifies_es256() -> None:
    private = ec.generate_private_key(ec.SECP256R1())
    numbers = private.public_key().public_numbers()
    cose = cose_es256(numbers.x.to_bytes(32, "big"), numbers.y.to_bytes(32, "big"))
    authenticator_data = b"\x11" * 32 + bytes([0x05]) + (3).to_bytes(4, "big")
    client_data = b'{"type":"webauthn.get","challenge":"abc","origin":"http://localhost"}'
    signature = private.sign(
        authenticator_data + hashlib.sha256(client_data).digest(),
        ec.ECDSA(hashes.SHA256()),
    )
    verify_assertion(
        cose_key=cose,
        authenticator_data=authenticator_data,
        client_data_json=client_data,
        signature=signature,
    )


def test_oauth_state_and_english_verification_email() -> None:
    token = sign_state("secret", {"provider": "github", "exp": 9_999_999_999})
    assert read_state("secret", token)["provider"] == "github"
    subject, _text, html = render_verification_email(
        username="Ada",
        verify_url="https://deltarag.example/login?verify=abc",
    )
    assert subject.startswith("Confirm your email")
    assert "Verify email" in html
    assert "https://deltarag.example/login?verify=abc" in html


def test_im_channel_keeps_secrets_off_the_summary() -> None:
    channels: list[dict] = []
    record = upsert_channel(
        channels,
        owner_user_id="usr_1",
        channel_id=None,
        platform="telegram",
        name="Desk",
        mode="webhook",
        enabled=True,
        collection_name="default",
        locale="en",
        credentials={"bot_token": "123:secret", "secret_token": "verify-secret"},
    )
    view = public_channel(record, base_url="https://deltarag.example")
    assert view["credentials_configured"] is True
    assert "secret" not in str(view)
    assert view["callback_url"].endswith(f"/api/v1/im/callback/{record['channel_id']}")


def test_workspace_invite_and_collection_acl(tmp_path: Path) -> None:
    app = create_app(_service(tmp_path))
    with TestClient(app) as client:
        admin = client.post(
            "/api/v1/auth/register",
            json={
                "email": "admin@deltarag.dev",
                "username": "Ada Admin",
                "password": "password123",
            },
        )
        assert admin.status_code == 200
        token = admin.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        invited = client.post(
            "/api/v1/tenants/default/invitations",
            json={"email": "new@deltarag.dev", "role": "viewer"},
            headers=headers,
        )
        assert invited.status_code == 200, invited.text
        assert invited.json()["status"] == "invited"
        joined = client.post(
            "/api/v1/auth/register",
            json={
                "email": "new@deltarag.dev",
                "username": "New Viewer",
                "password": "password123",
                "invite_token": invited.json()["token"],
            },
        )
        assert joined.status_code == 200, joined.text
        assert joined.json()["user"]["role"] == "viewer"
        assert "default" in joined.json()["user"]["tenant_ids"]

        member = client.post(
            "/api/v1/admin/users",
            json={
                "email": "member@deltarag.dev",
                "username": "Mia Member",
                "password": "password123",
                "role": "member",
                "tenant_ids": ["default"],
            },
            headers=headers,
        )
        assert member.status_code == 200, member.text
        member_id = member.json()["user_id"]
        saved = client.put(
            "/api/v1/collections/default/access",
            json={"mode": "custom", "grants": {member_id: "read"}},
            headers=headers,
        )
        assert saved.status_code == 200, saved.text

        login = client.post(
            "/api/v1/auth/login",
            json={"email": "member@deltarag.dev", "password": "password123"},
        )
        assert login.status_code == 200
        member_headers = {"Authorization": f"Bearer {login.json()['token']}"}
        denied = client.post(
            "/api/v1/collections/default/documents/upsert-text",
            json={"external_id": "note", "title": "Note", "content": "hello"},
            headers=member_headers,
        )
        assert denied.status_code == 403
        listing = client.get("/api/v1/collections", headers=member_headers)
        assert listing.status_code == 200
        default = next(col for col in listing.json() if col["name"] == "default")
        assert default["my_access"] == "read"
        assert any(item["user_id"] == member_id for item in default["contributors"]) is False


def test_custom_oauth_keeps_secret_and_builds_authorize_url() -> None:
    from deltarag.identity import (
        apply_identity_update,
        authorize_url,
        default_identity_config,
        public_identity,
        public_providers,
    )

    current = apply_identity_update(
        default_identity_config(),
        {
            "oauth": {
                "custom": [
                    {
                        "name": "Acme",
                        "enabled": True,
                        "client_id": "cid",
                        "client_secret": "sec",
                        "authorize_url": "https://id.example/authorize",
                        "token_url": "https://id.example/token",
                        "userinfo_url": "https://id.example/userinfo",
                        "issuer": "https://id.example",
                        "jwks_url": "https://id.example/keys",
                    }
                ]
            }
        },
    )
    provider_id = current["oauth"]["custom"][0]["id"]
    again = apply_identity_update(
        current,
        {
            "oauth": {
                "custom": [
                    {
                        "id": provider_id,
                        "name": "Acme",
                        "enabled": True,
                        "client_id": "cid",
                        "authorize_url": "https://id.example/authorize",
                        "token_url": "https://id.example/token",
                        "userinfo_url": "https://id.example/userinfo",
                        "issuer": "https://id.example",
                        "jwks_url": "https://id.example/keys",
                    }
                ]
            }
        },
    )
    assert again["oauth"]["custom"][0]["client_secret"] == "sec"
    url = authorize_url(
        provider=provider_id,
        client_id="cid",
        redirect_uri="https://app.example/callback",
        state="state",
        authorize_endpoint="https://id.example/authorize",
        scopes="openid email",
    )
    assert url.startswith("https://id.example/authorize?")
    assert "response_type=code" in url
    public = public_identity(again, base_url="https://app.example")
    assert public["oauth"]["custom"][0]["has_secret"] is True
    assert "client_secret" not in public["oauth"]["custom"][0]
    assert public_providers(again)["password_reset"] is False
    assert public_providers(again)["custom"][0]["name"] == "Acme"


def test_pending_invite_and_password_code(tmp_path: Path) -> None:
    async def run() -> None:
        svc = _service(tmp_path)
        await svc.start()
        try:
            admin, _token = await svc.rbac.register(
                email="admin@deltarag.dev",
                username="Ada",
                password="password123",
            )
            guest, _guest_token = await svc.rbac.register(
                email="guest@deltarag.dev",
                username="Bea",
                password="password123",
                tenant_name="Other",
            )
            invite = await svc.rbac.create_workspace_invite(
                actor=admin,
                tenant_id="default",
                email="guest@deltarag.dev",
                role="member",
            )
            assert invite["existing_user"] is True
            assert invite["status"] == "invited"
            directory = await svc.rbac.workspace_directory(
                actor=guest, tenant_id=guest["tenant_id"]
            )
            assert directory["incoming"][0]["workspace"]
            declined = await svc.rbac.respond_invite(
                actor=guest,
                invite_id=invite["invite_id"],
                accept=False,
                reason="Not now",
            )
            assert declined["status"] == "declined"
            second = await svc.rbac.create_workspace_invite(
                actor=admin,
                tenant_id="default",
                email="guest@deltarag.dev",
                role="viewer",
            )
            accepted = await svc.rbac.respond_invite(
                actor=guest, invite_id=second["invite_id"], accept=True
            )
            assert accepted["status"] == "accepted"
            _user, code = await svc.rbac.request_password_code("Bea")
            try:
                await svc.rbac.request_password_code("guest@deltarag.dev")
            except PermissionError as exc:
                assert "seconds" in str(exc)
            else:
                raise AssertionError("cooldown should block a second code")
            public, token = await svc.rbac.consume_password_code(
                account="guest@deltarag.dev",
                code=code,
                new_password="password456",
            )
            assert public["email"] == "guest@deltarag.dev"
            resolved = await svc.rbac.resolve_session(token)
            assert resolved and resolved["user_id"] == public["user_id"]
        finally:
            await svc.stop()

    asyncio.run(run())


def test_public_profile_search_and_join_link(tmp_path: Path) -> None:
    async def run() -> None:
        svc = _service(tmp_path)
        await svc.start()
        try:
            admin, _admin_token = await svc.rbac.register(
                email="admin@deltarag.dev",
                username="Ada",
                password="password123",
            )
            guest, guest_token = await svc.rbac.register(
                email="guest@deltarag.dev",
                username="Bea",
                password="password123",
                tenant_name="Other",
            )
            hidden = await svc.rbac.search_public_profiles(actor=guest, query="Bea")
            assert hidden == []
            hidden_email = await svc.rbac.search_public_profiles(
                actor=guest, query="guest@deltarag.dev"
            )
            assert hidden_email == []
            await svc.rbac.update_profile(guest_token, profile_visibility="public", title="Editor", bio="Notes")
            found = await svc.rbac.search_public_profiles(actor=admin, query="bea")
            assert len(found) == 1
            assert found[0]["email"] == "guest@deltarag.dev"
            assert "tenant_ids" not in found[0]
            assert found[0]["bio"] == "Notes"
            invited = await svc.rbac.create_workspace_invite(
                actor=admin, tenant_id="default", email="", username="Bea", role="member"
            )
            assert invited["email"] == "guest@deltarag.dev"
            await svc.rbac.update_profile(guest_token, profile_visibility="private")
            try:
                await svc.rbac.create_workspace_invite(
                    actor=admin, tenant_id="default", username="Bea", role="viewer"
                )
            except ValueError as exc:
                assert "public" in str(exc).lower()
            else:
                raise AssertionError("private usernames must not be invitable")
            try:
                await svc.rbac.create_join_link(
                    actor=admin, tenant_id="default", role="admin", expires_in_days=7, max_uses=1
                )
            except ValueError:
                pass
            else:
                raise AssertionError("open links must not grant admin")
            link = await svc.rbac.create_join_link(
                actor=admin, tenant_id="default", role="viewer", expires_in_days=3, max_uses=1
            )
            try:
                await svc.rbac.list_join_links(actor=guest, tenant_id="default")
            except PermissionError:
                pass
            else:
                raise AssertionError("members must not list invite links")
            await svc.rbac.redeem_join_link(actor=guest, token=link["token"])
            guest = await svc.rbac.resolve_session(guest_token)
            assert guest and "default" in guest["tenant_ids"]
            try:
                await svc.rbac.register(
                    email="late@deltarag.dev",
                    username="Late",
                    password="password123",
                    join_token=link["token"],
                )
            except ValueError as exc:
                assert "used up" in str(exc)
            else:
                raise AssertionError("a spent link must not register another user")
            directory = await svc.rbac.workspace_directory(actor=guest, tenant_id="default")
            admin_card = next(row for row in directory["members"] if row["user_id"] == admin["user_id"])
            assert admin_card["email"] == ""
            own = next(row for row in directory["members"] if row["user_id"] == guest["user_id"])
            assert own["email"] == "guest@deltarag.dev"
        finally:
            await svc.stop()

    asyncio.run(run())


def test_verification_cooldown_people_toggle_and_oauth_signup(tmp_path: Path) -> None:
    async def run() -> None:
        svc = _service(tmp_path)
        await svc.start()
        try:
            user, token = await svc.rbac.register(
                email="ada@deltarag.dev",
                username="Ada",
                password="password123",
            )
            assert user["people_enabled"] is True
            hidden = await svc.rbac.update_profile(token, people_enabled=False)
            assert hidden["people_enabled"] is False
            shown = await svc.rbac.update_profile(token, people_enabled=True)
            assert shown["people_enabled"] is True
            def require_verification(state, commit) -> None:
                state["users"][0]["email_verified"] = False
                commit()

            await svc.rbac._mutate(require_verification)
            assert await svc.rbac.issue_email_verification(user["user_id"])
            try:
                await svc.rbac.resend_verification(user["email"])
            except PermissionError as exc:
                assert "seconds" in str(exc)
            else:
                raise AssertionError("verification resend should wait 60 seconds")
            created, session = await svc.rbac.complete_oauth(
                provider="github",
                subject="gh-new",
                email="new@deltarag.dev",
                username="New",
            )
            assert created["email"] == "new@deltarag.dev"
            assert created["people_enabled"] is True
            assert session
            await svc.rbac.update_policy(allow_open_signup=False)
            try:
                await svc.rbac.complete_oauth(
                    provider="google",
                    subject="gg-closed",
                    email="closed@deltarag.dev",
                    username="Closed",
                )
            except PermissionError as exc:
                assert "Open signup" in str(exc)
            else:
                raise AssertionError("oauth signup must follow the open-signup setting")
        finally:
            await svc.stop()

    asyncio.run(run())
