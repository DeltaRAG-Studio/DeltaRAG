from urllib.parse import quote

import httpx
import test_storage_contract

from deltarag.interfaces.api import create_app

service = test_storage_contract.service
PATH = "/api/v1/collections"


async def _user(service, name):
    return await service.rbac.register(
        email=f"{name}@example.test", username=name, password="testpassword",
    )


def _client(service, token):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)), base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    )


async def test_member_names_independent_of_other_workspace(service):
    _, admin = await _user(service, "owner")
    member, token = await _user(service, "member")
    async with _client(service, admin) as owner, _client(service, token) as client:
        for name in ("manual", "report"):
            foreign = await owner.post(PATH, json={"name": name, "description": "not shared"})
            assert foreign.status_code == 200 and foreign.json()["name"] == name
        created = await client.post(PATH, json={"name": "manual"})
        assert created.status_code == 200 and "not shared" not in created.text
        key = created.json()["name"]
        assert key != "manual" and created.json()["tenant_id"] == member["home_tenant_id"]
        repeated = await client.post(PATH, json={"name": "manual"})
        assert repeated.json()["collection_id"] == created.json()["collection_id"]
        assert (await client.get(f"{PATH}/{key}/documents")).status_code == 200
        renamed = await client.patch(f"{PATH}/{key}", json={"name": "report"})
        assert renamed.status_code == 200
        new_key = renamed.json()["name"]
        assert new_key != "report" and renamed.json()["collection_id"] == created.json()["collection_id"]
        saved = await client.patch(f"{PATH}/{new_key}", json={"name": new_key, "description": "local"})
        assert saved.json()["name"] == new_key
        assert (await service.get_collection("report")).description == "not shared"


async def test_free_names_are_also_scoped_and_do_not_truncate_to_same_key(service):
    await _user(service, "owner")
    _, token = await _user(service, "member")
    async with _client(service, token) as client:
        keys = set()
        for final in ("一", "二"):
            requested = "文" * 63 + final
            result = await client.post(PATH, json={"name": requested})
            assert result.status_code == 200
            key = result.json()["name"]
            assert key != requested and len(key) <= 64
            assert (await client.get(f"{PATH}/{quote(key, safe='')}/documents")).status_code == 200
            keys.add(key)
        assert len(keys) == 2


async def test_existing_legacy_and_local_admin_names_stay_stable(service):
    _, token = await _user(service, "owner")
    async with _client(service, token) as client:
        created = await client.post(PATH, json={"name": "legacy"})
        assert created.json()["name"] == "legacy"
        patch = await client.patch(f"{PATH}/legacy", json={"description": "updated"})
        assert patch.json()["name"] == "legacy"


async def test_repeated_create_cannot_return_restricted_collection(service):
    owner, admin = await _user(service, "owner")
    member, token = await _user(service, "member")
    await service.rbac.update_user(member["user_id"], tenant_id="default")
    await service.rbac.switch_tenant(token, "default")
    async with _client(service, admin) as first, _client(service, token) as second:
        made = await first.post(PATH, json={"name": "restricted", "description": "private description"})
        assert made.status_code == 200
        await service.rbac.set_collection_access(
            name="restricted", tenant_id="default", mode="custom", grants={owner["user_id"]: "write"},
        )
        response = await second.post(PATH, json={"name": "restricted"})
        assert response.status_code == 403
        assert "private description" not in response.text


async def test_member_original_path_and_returned_key_share_documents_and_rename(service):
    _, admin = await _user(service, "owner")
    _, token = await _user(service, "member")
    async with _client(service, admin) as owner, _client(service, token) as client:
        await owner.post(PATH, json={"name": "manual"})
        created = (await client.post(PATH, json={"name": "manual"})).json()
        key = created["name"]
        assert key != "manual"
        saved = await client.post(
            f"{PATH}/manual/documents/upsert-text",
            json={"external_id": "local.md", "content": "Member note"},
        )
        assert saved.status_code == 200, saved.text
        assert (await owner.get(f"{PATH}/manual/documents")).json() == []
        for name in ("manual", key):
            docs = await client.get(f"{PATH}/{name}/documents")
            assert docs.status_code == 200 and len(docs.json()) == 1
        renamed = await client.patch(f"{PATH}/manual", json={"name": "report"})
        assert renamed.status_code == 200
        new_key = renamed.json()["name"]
        assert new_key != "report"
        for name in ("report", new_key):
            docs = await client.get(f"{PATH}/{name}/documents")
            assert docs.status_code == 200 and len(docs.json()) == 1
        assert (await client.get(f"{PATH}/manual/documents")).status_code in (403, 404)
        again = await client.patch(f"{PATH}/report", json={"name": "report", "description": "again"})
        assert again.json()["name"] == new_key


async def test_alias_does_not_bypass_restricted_collection_access(service):
    await _user(service, "owner")
    member, token = await _user(service, "member")
    other, other_token = await _user(service, "other")
    tid = member["home_tenant_id"]
    await service.rbac.update_user(other["user_id"], tenant_id=tid)
    await service.rbac.switch_tenant(other_token, tid)
    async with _client(service, token) as first, _client(service, other_token) as second:
        made = await first.post(PATH, json={"name": "private"})
        key = made.json()["name"]
        await service.rbac.set_collection_access(
            name=key, tenant_id=tid, mode="custom", grants={member["user_id"]: "write"},
        )
        for name in ("private", key):
            assert (await second.get(f"{PATH}/{name}/documents")).status_code == 403
