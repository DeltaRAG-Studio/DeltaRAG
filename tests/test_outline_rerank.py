from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from test_usage_api_interop import _make_service, _register_admin

from deltarag.engine import outline_rerank
from deltarag.engine.hasher import compute_text_exact_hash
from deltarag.interfaces.api import create_app
from deltarag.models import ParsedUnit, TocNode
from deltarag.parsers.base import ParseResult


@pytest.mark.asyncio
async def test_outline_rerank_keeps_pages_and_versions_owned_by_index(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    now = datetime.now(UTC)
    await svc.start()

    async def publish(title, body, page, valid_from):
        return await svc.upsert_parsed(
            collection_name="default", external_id="guide.pdf", title="Guide", valid_from=valid_from,
            parsed=ParseResult(
                units=[ParsedUnit(
                    modality="text", section_path=title, page_num=page,
                    text_content=body, exact_hash=compute_text_exact_hash(body),
                )],
                toc_tree=[TocNode(
                    node_id=title, title=title, section_path=title, level=1,
                    page_num=page, node_hash=title, chunk_count=1,
                )],
                source_format="pdf", pages_total=page,
            ),
        )

    try:
        first = await publish("Visible section", "Orchid policy at this snapshot.", 4, now - timedelta(days=1))
        await publish("Future section", "Future orchid policy.", 8, now + timedelta(days=1))
        model = AsyncMock(return_value='{"nodes":[{"node_id":"1","page_num":999}]}')
        monkeypatch.setattr(outline_rerank, "_select_nodes", model)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(svc)), base_url="http://test",
        ) as client:
            await _register_admin(client)
            endpoint = "/api/v1/collections/default/retrieve"
            body = {
                "query": "Orchid policy", "lineage_id": first.lineage_id, "route_mode": "corpus_hybrid",
                "at_time": now.isoformat(), "at_tx_time": first.committed_at.isoformat(),
                "temporal_mode": "point_in_time",
            }
            baseline = await client.post(endpoint, json=body)
            assert baseline.status_code == 200 and baseline.json()["outline_rerank"] is None
            model.assert_not_awaited()

            body["outline_rerank"] = True
            response = await client.post(endpoint, json=body)
            assert response.status_code == 200, response.text
            ranked = response.json()["outline_rerank"]
            assert ranked["status"] == "ok"
            assert [(c["page_num"], c["version"]) for c in ranked["citations"]] == [(4, first.version)]
            assert json.loads(model.await_args.args[2])["nodes"] == [
                {"node_id": "1", "title": "Visible section", "page_span": [4, 4]},
            ]
            assert response.json()["search"]["hits"] == baseline.json()["search"]["hits"]

            model.return_value = '{"nodes":[{"node_id":"unknown"}]}'
            refused = (await client.post(endpoint, json=body)).json()
            assert refused["outline_rerank"] == {"status": "failed", "citations": []}
            assert refused["search"]["hits"]
            monkeypatch.setattr(outline_rerank, "MAX_INPUT_BYTES", 1)
            model.reset_mock()
            budget = (await client.post(endpoint, json=body)).json()
            assert budget["outline_rerank"]["status"] == "budget_exceeded"
            model.assert_not_awaited()
    finally:
        await svc.stop()
