"""Distributed challenge quotas must hold across app instances."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import test_storage_contract

from deltarag.identity import WEBAUTHN_CHALLENGE_KEY
from deltarag.interfaces.api import create_app
from deltarag.interfaces.routers import identity

service = test_storage_contract.service
LOGIN = "/api/v1/auth/passkeys/login/options"


def _client(service, peer):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service), client=(peer, 1234)),
        base_url="https://example.test",
    )


async def test_atomic_source_budget_and_consumption(service, monkeypatch):
    monkeypatch.setattr(identity, "_CHALLENGES_PER_SOURCE", 2, raising=False)
    async with _client(service, "2001:db8::1") as first, _client(service, "2001:db8::2") as second:
        result = await first.post(LOGIN)
        assert result.status_code == 200
        challenge = result.json()["challenge"]
        responses = await asyncio.gather(first.post(LOGIN), second.post(LOGIN))
        assert sorted(response.status_code for response in responses) == [200, 429]
        assert await identity._update_challenge(service, challenge)
        assert not await identity._update_challenge(service, challenge)
        assert (await second.post(LOGIN)).status_code == 200


async def test_bucket_capacity_expiration_and_isolation(service, monkeypatch):
    monkeypatch.setattr(identity, "_CHALLENGES_PER_BUCKET", 1, raising=False)
    async with _client(service, "192.0.2.1") as client:
        issued = await client.post(LOGIN)
        assert issued.status_code == 200
        challenge = issued.json()["challenge"]
        key = f"{WEBAUTHN_CHALLENGE_KEY}:{challenge[0]}"
        state, _ = await service.storage.get_setting(key)
        assert "192.0.2.1" not in str(state)
        assert (await client.post(LOGIN)).status_code == 429
        async with _client(service, "192.0.2.2") as other:
            assert (await other.post(LOGIN)).status_code == 200
        state[challenge]["expires_at"] = datetime.now(UTC).isoformat()
        await service.storage.put_setting(key, state)
        assert (await client.post(LOGIN)).status_code == 200
        assert not await identity._update_challenge(service, challenge)


@pytest.mark.parametrize("kind", ["login", "register"])
async def test_inflight_legacy_challenge_consumed_once(service, kind):
    challenge = "a" * 43
    payload = {"kind": kind, "expires_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat()}
    await service.storage.put_setting(WEBAUTHN_CHALLENGE_KEY, {challenge: payload})
    assert await identity._update_challenge(service, challenge) == payload
    assert await identity._update_challenge(service, challenge) is None
