"""Conversation sharing, merged sign-in consent, and editable document content."""

from __future__ import annotations

import uuid

import httpx
import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def _make_service(tmp_path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "share.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    return DeltaRAGService(cfg)


async def _register_admin(client: httpx.AsyncClient) -> None:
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


@pytest.mark.asyncio
async def test_public_share_is_read_only_and_workspace_share_can_be_cloned(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(service=svc)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
            await _register_admin(owner)
            status = (await owner.get("/api/v1/auth/status")).json()
            assert status["current_user"]["terms_version"] == "2026-12-06"

            conv = (
                await owner.post(
                    "/api/v1/chat/conversations",
                    json={"collection_name": "default", "title": "Quarterly review"},
                )
            ).json()
            await svc.storage.append_chat_message(
                message_id=str(uuid.uuid4()),
                conversation_id=conv["conversation_id"],
                role="user",
                content="What changed in Q3?",
            )
            await svc.storage.append_chat_message(
                message_id=str(uuid.uuid4()),
                conversation_id=conv["conversation_id"],
                role="assistant",
                content="Revenue grew and churn fell.",
                model="mock-chat",
            )

            public = await owner.put(
                f"/api/v1/chat/conversations/{conv['conversation_id']}/share",
                json={"scope": "public", "tenant_ids": [], "allow_clone": True},
            )
            assert public.status_code == 200, public.text
            payload = public.json()
            assert payload["scope"] == "public"
            assert payload["allow_clone"] is False
            token = payload["token"]

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as anon:
                read = await anon.get(f"/api/v1/public/shares/{token}")
                assert read.status_code == 200, read.text
                body = read.json()
                assert body["messages"][1]["content"] == "Revenue grew and churn fell."
                assert body["can_clone"] is False
                assert body["requires_login"] is True
                cloned = await anon.post(f"/api/v1/public/shares/{token}/clone")
                assert cloned.status_code == 401
                assert (
                    await anon.get(f"/api/v1/public/shares/{token}/clone")
                ).status_code == 405

            # Workspace scope with cloning enabled.
            workspace = await owner.put(
                f"/api/v1/chat/conversations/{conv['conversation_id']}/share",
                json={"scope": "workspace", "tenant_ids": [], "allow_clone": True},
            )
            assert workspace.status_code == 200
            ws_token = workspace.json()["token"]
            assert workspace.json()["allow_clone"] is True
            shared = await owner.get(f"/api/v1/public/shares/{ws_token}")
            assert shared.status_code == 200
            assert shared.json()["can_clone"] is True

            clone = await owner.post(f"/api/v1/public/shares/{ws_token}/clone")
            assert clone.status_code == 200, clone.text
            clone_body = clone.json()
            assert clone_body["cloned_messages"] == 2
            messages = await svc.storage.list_chat_messages(
                clone_body["conversation"]["conversation_id"]
            )
            assert [m["role"] for m in messages] == ["user", "assistant"]

            assert (
                await owner.delete(f"/api/v1/chat/conversations/{conv['conversation_id']}/share")
            ).status_code == 200
            assert (await owner.get(f"/api/v1/public/shares/{ws_token}")).status_code == 404

            # "Other workspaces" needs at least one target.
            bad_scope = await owner.put(
                f"/api/v1/chat/conversations/{conv['conversation_id']}/share",
                json={"scope": "tenants", "tenant_ids": [], "allow_clone": True},
            )
            assert bad_scope.status_code == 400
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_merged_sign_in_creates_account_only_with_consent(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(service=svc)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await _register_admin(client)

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as fresh:
            refused = await fresh.post(
                "/api/v1/auth/login-or-register",
                json={"email": "new@example.com", "password": "password123"},
            )
            assert refused.status_code == 401
            assert "Accept" in refused.json()["detail"]

            created = await fresh.post(
                "/api/v1/auth/login-or-register",
                json={
                    "email": "new@example.com",
                    "password": "password123",
                    "username": "newbie",
                    "accept_terms": True,
                    "terms_version": "2026-12-06",
                },
            )
            assert created.status_code == 200, created.text
            assert created.json()["created"] is True
            assert created.json()["user"]["terms_version"] == "2026-12-06"

            again = await fresh.post(
                "/api/v1/auth/login-or-register",
                json={"email": "new@example.com", "password": "password123"},
            )
            assert again.status_code == 200
            assert again.json()["created"] is False
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_editor_content_rebuilds_markdown_and_flags_binary_formats(tmp_path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    app = create_app(service=svc)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await _register_admin(client)
            doc = "# Handbook\n\nIntro paragraph.\n\n## Recovery\n\nCheckpoint rules."
            saved = await client.post(
                "/api/v1/collections/default/documents/upsert-text",
                json={"external_id": "handbook.md", "content": doc, "source_format": "md"},
            )
            assert saved.status_code == 200, saved.text
            content = await client.get(
                "/api/v1/collections/default/documents/handbook.md/content"
            )
            assert content.status_code == 200, content.text
            body = content.json()
            assert body["editable"] is True
            assert body["version"] == 1
            assert "Intro paragraph." in body["content"]
            assert "## Recovery" in body["content"]

            binary = await client.post(
                "/api/v1/collections/default/documents/upsert-text",
                json={
                    "external_id": "scanned.pdf",
                    "content": "# Scanned\n\nText from a PDF.",
                    "source_format": "pdf",
                },
            )
            assert binary.status_code == 200
            locked = await client.get(
                "/api/v1/collections/default/documents/scanned.pdf/content"
            )
            assert locked.status_code == 200
            assert locked.json()["editable"] is False

            assistant = await client.post("/api/v1/editor/assist", json={"action": "improve", "text": "x"})
            assert assistant.status_code == 400
            assert "chat model" in assistant.json()["detail"].lower()
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_merged_signup_still_requires_email_verification(tmp_path, monkeypatch) -> None:
    svc = _make_service(tmp_path)
    sent = []

    async def load_identity(_storage):
        return {"smtp": {"enabled": True, "require_verification": True}}

    async def send_verification(_svc, _request, user):
        sent.append(user["email"])

    monkeypatch.setattr("deltarag.identity.load_identity", load_identity)
    monkeypatch.setattr("deltarag.interfaces.routers.identity.maybe_send_verification", send_verification)
    await svc.start()
    transport = httpx.ASGITransport(app=create_app(service=svc))
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
            await _register_admin(owner)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/api/v1/auth/login-or-register", json={
                "email": "verify@example.com", "username": "verify", "password": "password123",
                "accept_terms": True, "terms_version": "2026-12-06",
            })
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["verification_required"] is True
            assert data["token"] == ""
            assert response.headers.get("set-cookie") is None
            assert not data["user"]["email_verified"]
            assert sent == ["verify@example.com"]
    finally:
        await svc.stop()
