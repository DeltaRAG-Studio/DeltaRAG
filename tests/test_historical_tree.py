"""Historical navigation and retrieval use the same visible document facts."""

import json
import os
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces import mcp_server
from deltarag.interfaces.api import create_app


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
async def test_historical_tree_matches_search_across_a_retroactive_revision(tmp_path, backend):
    cfg = DeltaRAGConfig()
    cfg.storage.backend = backend
    cfg.storage.sqlite_path = str(tmp_path / "tree.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    if backend == "postgres":
        dsn = os.getenv("DELTARAG_HISTORICAL_TREE_TEST_DSN")
        if not dsn:
            pytest.skip("Requires an isolated PostgreSQL test database")
        cfg.storage.postgres_dsn = dsn

    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        origin = datetime.now(UTC) - timedelta(days=90)
        earlier = await svc.upsert_text(
            collection_name="history-tree",
            external_id="policy.md",
            text_content="# Original\n\nPolicy baseline. 参见第 2 节。\n\n## 第 2 节\n\nOriginal appendix.",
            valid_from=origin,
        )
        later = await svc.upsert_text(
            collection_name="history-tree",
            external_id="policy.md",
            text_content="# Revised\n\nPolicy revision. 参见第 3 节。\n\n## 第 3 节\n\nRevised appendix.",
            valid_from=origin + timedelta(days=30),
            valid_to=origin + timedelta(days=60),
        )
        for day, tx, expected, heading in [
            (45, earlier.committed_at, 1, "Original"),
            (45, later.committed_at, 2, "Revised"),
            (60, later.committed_at, 1, "Original"),
            (45, None, 2, "Revised"),
        ]:
            kwargs = {"at_time": origin + timedelta(days=day), "at_tx_time": tx}
            tree = await svc.browse_doc_tree(
                collection_name="history-tree", lineage_id=earlier.lineage_id, **kwargs
            )
            result = await svc.search(
                collection_name="history-tree",
                query="policy",
                temporal_mode="point_in_time",
                latency_mode="fast",
                historical_tree_boost=False,
                top_k=20,
                **kwargs,
            )
            boosted = await svc.search(
                collection_name="history-tree",
                query="policy",
                temporal_mode="point_in_time",
                latency_mode="fast",
                historical_tree_boost=True,
                top_k=20,
                **kwargs,
            )
            assert boosted.historical_tree_boost and not result.historical_tree_boost
            assert all(hit.tree_prior_score is None for hit in result.hits)
            assert any(hit.tree_prior_score is not None for hit in boosted.hits)
            assert {hit.chunk.chunk_id for hit in boosted.hits} == {
                hit.chunk.chunk_id for hit in result.hits
            }
            assert tree["version"] == expected
            assert tree["toc_tree"][0]["title"] == heading
            ids = {chunk["chunk_id"] for chunk in tree["chunks"]}
            assert result.hits and all(hit.chunk.chunk_id in ids for hit in result.hits)
            assert all(chunk["version"] == expected for chunk in tree["chunks"])
            assert tree["cross_refs"]
            for hit in result.hits:
                assert tree["cross_refs"].get(hit.chunk.chunk_id, []) == [
                    edge.model_dump(mode="json") for edge in hit.cross_refs
                ]
        if backend == "sqlite":
            path = f"/api/v1/collections/history-tree/lineages/{earlier.lineage_id}/tree"
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(svc)), base_url="http://localhost"
            ) as client:
                params = {
                    "at_time": (origin + timedelta(days=45)).isoformat(),
                    "at_tx_time": earlier.committed_at.isoformat(),
                }
                response = await client.get(path, params=params)
                search = await client.post(
                    "/api/v1/collections/history-tree/search",
                    json={
                        **params,
                        "query": "policy",
                        "temporal_mode": "point_in_time",
                        "latency_mode": "fast",
                        "historical_tree_boost": True,
                    },
                )
                assert search.status_code == 200
                assert any(hit["tree_prior_score"] is not None for hit in search.json()["hits"])
                assert response.status_code == 200
                assert response.json()["version"] == 1
                assert (await client.get(path, params={**params, "version": 2})).status_code == 422
                assert (
                    await client.get(path.replace("history-tree", "default"), params=params)
                ).status_code == 404

            with patch.object(mcp_server, "_get_service", AsyncMock(return_value=svc)):
                result = await mcp_server.browse_doc_tree(
                    external_id="policy.md",
                    collection="history-tree",
                    at_time=origin + timedelta(days=45),
                    as_known_at=earlier.committed_at,
                )
            assert json.loads(result)["version"] == 1

        with pytest.raises(KeyError, match="No visible document"):
            await svc.browse_doc_tree(
                collection_name="history-tree",
                lineage_id=earlier.lineage_id,
                at_time=origin - timedelta(seconds=1),
            )
    finally:
        await svc.stop()
