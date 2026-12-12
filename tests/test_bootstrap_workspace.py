import httpx
import pytest
import test_storage_contract
from fastapi import HTTPException, Request
from test_usage_api_interop import _register_admin

from deltarag.interfaces.api import create_app
from deltarag.interfaces.deps import RequestAccess

service = test_storage_contract.service


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "127.0.0.1", "::1"])
async def test_workspace_reads_follow_listener_and_bootstrap(service, monkeypatch, host):
    service.cfg.server.host = host
    monkeypatch.setenv("DELTARAG_BOOTSTRAP_TOKEN", "test-bootstrap")
    await service.storage.create_collection("existing", "mock", "initial", 384, "Existing data")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)), base_url="https://example.test",
    ) as client:
        assert (await client.get("/api/v1/auth/status")).status_code == 200
        response = await client.get("/api/v1/collections")
        if host in {"127.0.0.1", "::1"}:
            assert response.status_code == 200 and "existing" in response.text
            return
        assert response.status_code == 401 and "existing" not in response.text
        assert (await client.get("/api/v1/collections/existing/documents")).status_code == 401
        assert (await client.post("/api/v1/collections", json={"name": "new"})).status_code == 401
        client.headers["X-DeltaRAG-Bootstrap-Token"] = "test-bootstrap"
        await _register_admin(client)
        assert (await client.get("/api/v1/collections")).status_code == 200
        client.cookies.clear()
        assert (await client.get("/api/v1/collections")).status_code == 401


async def test_network_context_requires_identity_even_without_permission(service):
    service.cfg.server.host = "0.0.0.0"
    request = Request({"type": "http", "headers": []})
    with pytest.raises(HTTPException) as error:
        await RequestAccess(service).resolve_tenant_context(request)
    assert error.value.status_code == 401


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
async def test_blob_reads_follow_listener_before_bootstrap(service, host):
    service.cfg.server.host = host
    uri, _, _ = service.cas.put_bytes(b"fixture", ext="jpg")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)), base_url="http://test",
    ) as client:
        response = await client.get("/" + uri)
        assert response.status_code == (200 if host == "127.0.0.1" else 401)
