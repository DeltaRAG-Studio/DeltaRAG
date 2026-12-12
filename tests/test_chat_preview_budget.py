import asyncio
import io

import httpx
import pytest
import test_storage_contract
from fastapi import HTTPException, UploadFile
from test_mcp_multimodal_http import fixture_png

from deltarag.interfaces import chat_attachments as attachments
from deltarag.interfaces.api import create_app

service = test_storage_contract.service


async def _conversation(service, cid, tenant="default"):
    await service.storage.create_conversation(
        conversation_id=cid, title=cid, collection_name="default", tenant_id=tenant,
    )


async def _upload(service, cid, *colors, tenant="default"):
    files = [UploadFile(io.BytesIO(fixture_png(color)), filename="image.png") for color in colors]
    result = await attachments.prepare_chat_attachments(
        service, files, conversation_id=cid, tenant_id=tenant, user_id="",
        collection_name="default", save_to_kb=False,
    )
    return result.metadata[0]["preview_uri"].lstrip("/")


async def _delete(service, cid):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)), base_url="http://test",
    ) as client:
        response = await client.delete(f"/api/v1/chat/conversations/{cid}")
        assert response.status_code == 200


async def test_batch_quota_dedup_and_release(service, monkeypatch):
    monkeypatch.setattr(attachments, "MAX_TENANT_PREVIEWS", 1, raising=False)
    await _conversation(service, "one")
    await _conversation(service, "two")
    with pytest.raises(HTTPException) as error:
        await _upload(service, "one", "red", "blue")
    assert error.value.status_code == 413 and service.cas.stats()[0] == 0
    uri = await _upload(service, "one", "red", "red")
    assert await _upload(service, "one", "red") == uri
    with pytest.raises(HTTPException):
        await _upload(service, "two", "blue")
    await _delete(service, "one")
    assert not await service.storage.list_blob_acls(uri)
    assert service.cas.read_bytes(uri) is None
    await _upload(service, "two", "blue")


@pytest.mark.parametrize("editor", [True, False])
async def test_delete_reclaims_last_reference_only(service, editor):
    for cid in ("one", "two"):
        await _conversation(service, cid)
        uri = await _upload(service, cid, "red")
    await _delete(service, "one")
    assert service.cas.read_bytes(uri)
    if editor:
        await service.storage.add_blob_acl(
            blob_uri=uri, resource_kind="editor_image", resource_id="other", tenant_id="default",
        )
    await _delete(service, "two")
    assert bool(service.cas.read_bytes(uri)) is editor


async def test_concurrent_workspace_quota_and_independent_tenant(service, monkeypatch):
    monkeypatch.setattr(attachments, "MAX_TENANT_PREVIEWS", 1, raising=False)
    await _conversation(service, "one")
    await _conversation(service, "two")
    results = await asyncio.gather(
        _upload(service, "one", "red"), _upload(service, "two", "blue"), return_exceptions=True,
    )
    assert sum(isinstance(r, HTTPException) and r.status_code == 413 for r in results) == 1
    assert service.cas.stats()[0] == 1
    await _conversation(service, "three", "other")
    await _upload(service, "three", "green", tenant="other")


async def test_failed_write_does_not_charge_quota(service, monkeypatch):
    await _conversation(service, "one")
    original = service.cas.put_bytes

    def fail(data, ext):
        original(data, ext)
        raise OSError("test failure")

    monkeypatch.setattr(service.cas, "put_bytes", fail)
    with pytest.raises(OSError):
        await _upload(service, "one", "red")
    assert service.cas.stats()[0] == 0
