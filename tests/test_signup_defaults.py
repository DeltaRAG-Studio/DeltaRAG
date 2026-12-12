"""Signup defaults apply only until the administrator persists a policy."""

from contextlib import asynccontextmanager

import pytest
import test_storage_contract

from deltarag.auth import RBAC_STATE_KEY
from deltarag.engine.service import DeltaRAGService

service = test_storage_contract.service


@asynccontextmanager
async def _restart(service, *, opened):
    cfg = service.cfg.model_copy(deep=True)
    cfg.auth.allow_open_signup = opened
    app = DeltaRAGService(cfg)
    await app.storage.init()
    try:
        yield app.rbac
    finally:
        await app.storage.close()


async def _register(rbac, name, **kwargs):
    return await rbac.register(
        username=name, email=f"{name}@example.test", password="testpassword", **kwargs,
    )


@pytest.mark.parametrize("method", ["password", "oauth"])
async def test_closed_signup_allows_bootstrap_and_invites_only(service, method):
    async with _restart(service, opened=False) as rbac:
        owner, _ = await _register(rbac, "owner")
        assert owner["role"] == "admin"
        with pytest.raises(PermissionError, match="Open signup"):
            if method == "password":
                await _register(rbac, "guest")
            else:
                await rbac.complete_oauth(
                    provider="github", subject="guest", email="guest@example.test", username="guest",
                )
        status = await rbac.get_status()
        assert not status["allow_open_signup"] and status["total_users"] == 1
        invite = await rbac.create_workspace_invite(
            actor=owner, tenant_id="default", email="guest@example.test", role="viewer",
        )
        guest, _ = await _register(rbac, "guest", invite_token=invite["token"])
        assert guest["tenant_roles"]["default"] == "viewer"


async def test_explicit_policy_survives_restart_in_both_directions(service):
    assert (await service.rbac.get_status())["allow_open_signup"]
    await _register(service.rbac, "owner")
    await service.rbac.update_policy(allow_open_signup=True)
    async with _restart(service, opened=False) as rbac:
        await _register(rbac, "guest")
        await rbac.update_policy(allow_open_signup=False)
    async with _restart(service, opened=True) as rbac:
        with pytest.raises(PermissionError, match="Open signup"):
            await _register(rbac, "another")


async def test_missing_legacy_policy_uses_config(service):
    await _register(service.rbac, "owner")
    state, _ = await service.storage.get_setting(RBAC_STATE_KEY)
    del state["allow_open_signup"]
    await service.storage.put_setting(RBAC_STATE_KEY, state)
    async with _restart(service, opened=False) as rbac:
        assert not (await rbac.get_status())["allow_open_signup"]
        with pytest.raises(PermissionError, match="Open signup"):
            await _register(rbac, "guest")
