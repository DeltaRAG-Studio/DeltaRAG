"""Bind a WeChat account and exercise channel isolation and long-poll replies."""

import asyncio
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from test_usage_api_interop import _make_service

from deltarag import wechat_ilink
from deltarag.im_channels import load_channels
from deltarag.interfaces.api import create_app


def _account(client: TestClient, name: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/register", json={
        "email": f"{name}@example.test", "username": name, "password": "local-test-password",
    })
    assert response.is_success, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_wechat_qr_verification_ownership_and_reply(tmp_path, monkeypatch):
    service = _make_service(tmp_path)
    sent = threading.Event()
    delivered = []
    statuses = iter([
        {"status": "scaned_but_redirect", "redirect_host": "i.example.weixin.qq.com"},
        {"status": "confirmed_but_need_verifycode"},
        {"status": "confirmed", "bot_token": "provider-test-secret", "ilink_bot_id": "bot@im.bot",
         "ilink_user_id": "owner@im.wechat", "baseurl": "https://i.example.weixin.qq.com"},
    ])
    checks = []

    async def issue():
        return "server-only-qr-token", "data:image/png;base64,cWltYWdl"

    async def poll(origin, identifier, code):
        checks.append((origin, identifier, code))
        return next(statuses)

    async def bot(_client, credentials, operation, body, **kwargs):
        assert credentials["bot_token"] == "provider-test-secret"
        if operation == "getupdates" and not delivered:
            message = {"message_type": 1, "message_id": 10, "context_token": "conversation-trace",
                       "item_list": [{"type": 1, "text_item": {"text": "Orchid checkpoint"}}]}
            return {"ret": 0, "get_updates_buf": "next", "msgs": [
                {**message, "from_user_id": "outsider@im.wechat"}, {**message, "from_user_id": "owner@im.wechat"},
            ]}
        if operation == "sendmessage":
            delivered.append(body["msg"])
            sent.set()
            return {"ret": 0}
        if operation == "getconfig":
            return {"ret": 0}
        await asyncio.sleep(0.05)
        return {"ret": 0, "msgs": [], "get_updates_buf": "next"}

    monkeypatch.setattr(wechat_ilink, "new_qr", issue)
    monkeypatch.setattr(wechat_ilink, "qr_status", poll)
    monkeypatch.setattr(wechat_ilink, "bot_post", bot)
    with TestClient(create_app(service)) as client:
        owner = _account(client, "owner")
        outsider = _account(client, "outsider")
        assert client.post("/api/v1/collections/default/documents/upsert-text", headers=owner, json={
            "external_id": "manual.md", "content": "# Orchid checkpoint\n\nOperator approval is required.",
        }).is_success
        assert client.post("/api/v1/im/wechat/link", headers=outsider, json={"collection_name": "default"}).status_code == 403
        start = client.post("/api/v1/im/wechat/link", headers=owner, json={"name": "WeChat", "collection_name": "default"})
        assert start.is_success, start.text
        assert "server-only-qr-token" not in start.text
        path = f"/api/v1/im/wechat/link/{start.json()['link_id']}/status"
        assert client.post(path, headers=outsider, json={}).status_code == 404
        assert client.post(path, headers=owner, json={}).json()["status"] == "scanned"
        assert client.post(path, headers=owner, json={}).json()["status"] == "verification_required"
        assert client.post(path, headers=owner, json={}).json()["status"] == "verification_required"
        bound = client.post(path, headers=owner, json={"verify_code": "1234"})
        assert bound.is_success and bound.json()["status"] == "connected", bound.text
        view = bound.json()["channel"]
        assert view["callback_url"] == "" and view["credentials_configured"]
        assert "provider-test-secret" not in (bound.text + client.get("/api/v1/im/channels", headers=owner).text)
        assert checks == [(wechat_ilink.BASE_URL, "server-only-qr-token", ""),
                          ("https://i.example.weixin.qq.com", "server-only-qr-token", ""),
                          ("https://i.example.weixin.qq.com", "server-only-qr-token", "1234")]
        stored = client.portal.call(load_channels, service.storage)
        assert stored[0]["credentials"]["bot_token"].startswith("enc:v1:")
        assert sent.wait(8)
        assert len(delivered) == 1 and delivered[0]["to_user_id"] == "owner@im.wechat"
        assert "Operator approval" in str(delivered[0]["item_list"])
        assert client.post(f"/api/v1/im/channels/{view['channel_id']}/test", headers=owner).is_success


async def test_wechat_transport_restricts_redirect_host():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"ret": 0}))) as client:
        with pytest.raises(wechat_ilink.WechatError):
            await wechat_ilink.bot_post(client, {"baseurl": "https://untrusted.example", "bot_token": "private"}, "getupdates", {})
