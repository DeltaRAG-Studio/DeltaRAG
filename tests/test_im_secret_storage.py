import json

import httpx
import pytest
import test_storage_contract
from test_usage_api_interop import _register_admin

from deltarag import im_channels
from deltarag.engine.config_export import platform_config_snapshot
from deltarag.interfaces.api import create_app
from deltarag.security import SecretBox

service = test_storage_contract.service
PATH = "/api/v1/im/channels"


@pytest.mark.parametrize(("platform", "fields"), [
    ("telegram", ["bot_token", "secret_token"]),
    ("feishu", ["app_secret", "verification_token", "encrypt_key"]),
    ("qq", ["client_secret"]),
])
async def test_channel_secrets_are_sealed_and_reusable(service, platform, fields):
    secrets = {key: f"fixture-{key}-value" for key in fields}
    request = {"platform": platform, "credentials": {"app_id": "example", **secrets}}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)), base_url="http://test",
    ) as client:
        await _register_admin(client)
        response = await client.post(PATH, json=request)
        assert response.status_code == 200 and response.json()["credentials_configured"]
        channel_id = response.json()["channel_id"]
        before = (await im_channels.load_channels(service.storage))[0]
        assert (await client.put(f"{PATH}/{channel_id}", json={
            "platform": platform, "credentials": {key: "" for key in fields},
        })).status_code == 200
        stored = (await im_channels.load_channels(service.storage))[0]
        assert stored["bot_identity"] == before["bot_identity"]
        assert stored["credentials"] == before["credentials"]
        snapshot = await platform_config_snapshot(service, await service.rbac.get_status())
        public = response.text + (await client.get(PATH)).text + json.dumps(snapshot)
        for key, value in secrets.items():
            sealed = stored["credentials"][key]
            assert sealed.startswith("enc:v1:") and service.secret_box.decrypt(sealed) == value
            assert value not in json.dumps(stored) and sealed not in public and value not in public
        if platform == "telegram":
            callback = f"/api/v1/im/callback/{channel_id}"
            headers = {"X-Telegram-Bot-Api-Secret-Token": secrets["secret_token"]}
            assert (await client.post(callback, json={}, headers=headers)).json() == {"ok": True}
            assert (await client.post(callback, json={})).status_code == 403
            assert (await client.post(PATH, json=request)).status_code == 400
            request["credentials"]["bot_token"] = "enc:v1:not-a-ciphertext"
            assert (await client.put(f"{PATH}/{channel_id}", json=request)).status_code == 400


async def test_migration_and_rotation_are_atomic(service, tmp_path):
    old = service.secret_box
    storage = service.storage
    wechat = old.encrypt("wechat-test")
    await storage.put_setting(im_channels.IM_STATE_KEY, {"channels": [
        {"platform": "qq", "credentials": {"client_secret": "old-test"}},
        {"platform": "wechat", "credentials": {"bot_token": wechat}},
    ]})
    await im_channels.rekey_channels(storage, old)
    saved = await storage.get_setting(im_channels.IM_STATE_KEY)
    assert "old-test" not in str(saved) and wechat in str(saved)
    await im_channels.rekey_channels(storage, old)
    assert saved == await storage.get_setting(im_channels.IM_STATE_KEY)
    new = SecretBox(tmp_path / "second.key", env_var="TEST_SECOND_MASTER")
    with pytest.raises(ValueError):
        await im_channels.rekey_channels(storage, new, previous=new)
    assert saved == await storage.get_setting(im_channels.IM_STATE_KEY)
    await im_channels.rekey_channels(storage, new, previous=old)
    qq, wx = await im_channels.load_channels(storage)
    assert new.decrypt(qq["credentials"]["client_secret"]) == "old-test"
    assert new.decrypt(wx["credentials"]["bot_token"]) == "wechat-test"
