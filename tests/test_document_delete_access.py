"""Session deletion policy and data retention across both storage backends."""

from __future__ import annotations

import httpx
import pytest
import test_storage_contract
from test_usage_api_interop import _register_admin

from deltarag.interfaces.api import create_app

service = test_storage_contract.service


@pytest.mark.parametrize("role", ["member", "viewer"])
async def test_archive_grant_does_not_allow_purge(service, role):
    storage = service.storage
    receipt = (await service.seed_demo("default"))[-1]
    lineage = receipt.lineage_id
    uri = next(event.blob_uri for event in receipt.events if event.blob_uri)
    url = f"/api/v1/collections/default/documents/{receipt.external_id}"
    transport = httpx.ASGITransport(app=create_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _register_admin(client)
        user, token = await service.rbac.register(
            email="writer@example.com", username="writer", password="testpassword",
        )
        uid = user["user_id"]
        await service.rbac.update_user(uid, role=role, tenant_ids=["default"])
        await service.rbac.switch_tenant(token, "default")
        if role == "viewer":
            await service.rbac.set_collection_access(
                name="default", tenant_id="default", mode="custom", grants={uid: "write"},
            )
        headers = {"Authorization": f"Bearer {token}"}
        versions = await storage.list_versions(lineage)
        assert len(versions) == 2
        payload = service.cas.read_bytes(uri)
        assert payload
        blob_acls = await storage.list_blob_acls(uri)
        assert blob_acls

        for archived in (False, True):
            before = await storage.get_lineage(lineage)
            assert before.is_deleted is archived
            facts = await storage.get_live_facts_for_lineage(lineage)
            denied = await client.delete(url, headers=headers, params={"hard_delete": True})
            assert denied.status_code == 403
            assert await storage.get_lineage(lineage) == before
            assert await storage.get_live_facts_for_lineage(lineage) == facts
            assert await storage.list_versions(lineage) == versions
            assert service.cas.read_bytes(uri) == payload
            assert await storage.list_blob_acls(uri) == blob_acls
            if not archived:
                result = await client.delete(url, headers=headers)
                assert result.status_code == 200 and not result.json()["hard_delete"]

        # A workspace administrator (not a platform admin) can purge the archive.
        await service.rbac.update_user(uid, tenant_roles={"default": "admin"})
        result = await client.delete(url, headers=headers, params={"hard_delete": True})
        assert result.status_code == 200 and result.json()["hard_delete"]
        assert await storage.get_lineage(lineage) is None
        assert not await storage.list_versions(lineage)


async def test_purge_stays_in_active_workspace(service):
    await service.ensure_collection("default")
    receipt = await service.upsert_text(
        collection_name="default", external_id="policy", text_content="Revision to retain",
    )
    transport = httpx.ASGITransport(app=create_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _register_admin(client)
        # New members administer their personal workspace, not the default workspace.
        _, token = await service.rbac.register(
            email="other@example.com", username="other", password="testpassword",
        )
        result = await client.delete(
            "/api/v1/collections/default/documents/policy",
            headers={"Authorization": f"Bearer {token}"}, params={"hard_delete": True},
        )
        assert result.status_code == 403
        assert await service.storage.get_version(receipt.lineage_id, 1) is not None


async def test_tool_delete_key_cannot_purge_even_for_admin(service):
    receipt = await service.upsert_text(
        collection_name="default", external_id="policy", text_content="Retain this revision",
    )
    transport = httpx.ASGITransport(app=create_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _register_admin(client)
        created = await client.post(
            "/api/v1/api-keys", json={"name": "Archive only", "scopes": ["docs:delete"]},
        )
        assert created.status_code == 200
        headers = {"Authorization": f"Bearer {created.json()['plaintext']}"}
        url = "/api/v1/tools/documents"
        doc = {"collection": "default", "external_id": receipt.external_id}
        denied = await client.delete(url, headers=headers, params={**doc, "hard_delete": True})
        assert denied.status_code == 403
        archived = await client.delete(url, headers=headers, params=doc)
        assert archived.status_code == 200 and not archived.json()["hard_delete"]
        assert await service.storage.get_version(receipt.lineage_id, 1) is not None
