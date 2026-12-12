import pytest
import test_storage_contract

from deltarag.auth import RBAC_STATE_KEY

service = test_storage_contract.service


async def _members(rbac):
    admin, token = await rbac.register(email="admin@example.test", username="Admin", password="testpassword")
    member, session = await rbac.register(email="user@example.test", username="User", password="testpassword")
    return admin, token, member, session


@pytest.mark.parametrize("legacy", [True, False])
async def test_last_membership_isolates_displaced_account(service, legacy):
    rbac = service.rbac
    _, admin_session, member, session = await _members(rbac)
    removed = member["home_tenant_id"]
    if legacy:
        state, _ = await service.storage.get_setting(RBAC_STATE_KEY)
        state["users"][1].pop("home_tenant_id")
        state["users"][1].pop("tenant_ids")
        await service.storage.put_setting(RBAC_STATE_KEY, state)
    await rbac.delete_tenant(removed)
    if legacy:
        assert await rbac.resolve_session(session) is None
        _, session = await rbac.login(email=member["email"], password="testpassword")
    current = await rbac.resolve_session(session)
    assert current["tenant_id"] not in {"default", removed}
    assert current["tenant_ids"] == [current["home_tenant_id"]]
    assert removed not in current["tenant_roles"]
    assert (await rbac.resolve_session(admin_session))["tenant_id"] == "default"


async def test_team_removal_revokes_team_session_and_links_only(service):
    rbac = service.rbac
    admin, admin_session, member, home_session = await _members(rbac)
    team = await rbac.create_tenant(name="Team")
    link = await rbac.create_join_link(
        actor=admin, tenant_id=team["tenant_id"], role="viewer", expires_in_days=1, max_uses=3,
    )
    await rbac.redeem_join_link(actor=member, token=link["token"])
    _, team_session = await rbac.login(email=member["email"], password="testpassword")
    await rbac.switch_tenant(team_session, team["tenant_id"])
    await rbac.delete_tenant(team["tenant_id"])
    assert await rbac.resolve_session(team_session) is None
    assert (await rbac.resolve_session(home_session))["tenant_ids"] == [member["home_tenant_id"]]
    assert await rbac.resolve_session(admin_session)
    with pytest.raises(ValueError):
        await rbac.preview_join_link_token(link["token"])
