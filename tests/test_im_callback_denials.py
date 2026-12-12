"""Provider callbacks must preserve a denial after the channel was bound."""

from unittest.mock import AsyncMock

import httpx
import pytest
import test_storage_contract

from deltarag.interfaces import im_access
from deltarag.interfaces.api import create_app
from deltarag.interfaces.routers import im

service = test_storage_contract.service


@pytest.mark.parametrize("platform", ["telegram", "feishu"])
async def test_verified_callback_still_checks_current_collection_access(service, monkeypatch, platform):
    owner, _ = await service.rbac.register(
        username="Owner", email="owner@example.test", password="testpassword",
    )
    member, token = await service.rbac.register(
        username="Member", email="member@example.test", password="testpassword",
    )
    await service.rbac.update_user(member["user_id"], tenant_id="default")
    await service.rbac.switch_tenant(token, "default")
    await service.ensure_collection("default", created_by=owner["user_id"])
    answer, send, reply = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(im_access, "answer_with_collection", answer)
    monkeypatch.setattr(im, "telegram_send", send)
    monkeypatch.setattr(im, "feishu_reply", reply)
    monkeypatch.setattr(im, "feishu_token", AsyncMock(return_value="test"))
    if platform == "telegram":
        credentials = {"bot_token": "test-bot", "secret_token": "test-callback"}
        headers = {"X-Telegram-Bot-Api-Secret-Token": "test-callback"}
        verified = {}
        event = {"message": {"chat": {"id": 42}, "text": "Question"}}
    else:
        credentials = {"app_id": "test-app", "app_secret": "example", "verification_token": "test-callback"}
        headers = {}
        verified = {"header": {"token": "test-callback"}}
        event = {"event": {"message": {
            "message_id": "example", "message_type": "text", "content": {"text": "Question"},
        }}}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)), base_url="http://test",
    ) as client:
        created = await client.post("/api/v1/im/channels", headers={"Authorization": f"Bearer {token}"}, json={
            "platform": platform, "collection_name": "default", "credentials": credentials,
        })
        assert created.status_code == 200, created.text
        callback = f"/api/v1/im/callback/{created.json()['channel_id']}"
        assert (await client.post(callback, json=event)).status_code == 403
        accepted = await client.post(callback, headers=headers, json=verified)
        assert accepted.status_code == 200 and accepted.json() == {"ok": True}
        await service.rbac.set_collection_access(
            name="default", tenant_id="default", mode="custom", grants={owner["user_id"]: "write"},
        )
        rejected = await client.post(callback, headers=headers, json={**verified, **event})
        assert rejected.status_code == 403
        assert rejected.json()["detail"] == "Channel knowledge base is unavailable."
        answer.assert_not_awaited()
        send.assert_not_awaited()
        reply.assert_not_awaited()
