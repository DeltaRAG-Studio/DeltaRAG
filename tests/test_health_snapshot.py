import asyncio
from unittest.mock import AsyncMock, Mock

import httpx
import test_storage_contract
from test_usage_api_interop import _register_admin

from deltarag.engine import service as engine
from deltarag.interfaces.api import create_app

service = test_storage_contract.service
PATH = "/api/v1/system/health"


async def test_public_health_never_probes_or_walks_storage(service, monkeypatch):
    stats = Mock(return_value=(123, 456))
    ping = AsyncMock(return_value=(True, 1.0, "ready"))
    monkeypatch.setattr(service.cas, "stats", stats)
    monkeypatch.setattr(engine, "ping_embedder", ping)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)), base_url="http://test",
    ) as client:
        public = await client.get(PATH)
        assert public.status_code == 200
        assert all(not item["base_url"] for item in public.json()["providers"])
        assert (await client.get(f"{PATH}?probe=true")).status_code == 401
        ping.assert_not_awaited()
        stats.assert_not_called()
        await service._refresh_cas_stats()
        stats.side_effect = OSError("temporary failure")
        await service._refresh_cas_stats()
        for _ in range(2):
            cached = (await client.get(PATH)).json()
            assert (cached["cas_blob_count"], cached["cas_total_bytes"]) == (123, 456)
        assert stats.call_count == 2


async def test_admin_probes_coalesce(service, monkeypatch):
    ping = AsyncMock(return_value=(True, 1.0, "ready"))
    monkeypatch.setattr(engine, "ping_embedder", ping)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)), base_url="http://test",
    ) as client:
        await _register_admin(client)
        responses = await asyncio.gather(*(client.get(f"{PATH}?probe=true") for _ in range(3)))
        assert all(r.status_code == 200 for r in responses)
        ping.assert_awaited_once()
        await client.get(PATH)
        ping.assert_awaited_once()


async def test_sampler_lifetime(tmp_path):
    cfg = engine.DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "metrics.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    app = engine.DeltaRAGService(cfg)
    await app.start()
    try:
        task = app._stats_task
        assert task and not task.done()
        await app.start()
        assert app._stats_task is task
    finally:
        await app.stop()
    assert task.done() and app._stats_task is None
