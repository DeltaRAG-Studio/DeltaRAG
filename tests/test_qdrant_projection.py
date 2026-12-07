from __future__ import annotations

import json
from unittest.mock import AsyncMock

import httpx
import pytest

from deltarag.config import StorageConfig
from deltarag.storage.postgres_vectors import vector_literal
from deltarag.storage.qdrant_projection import QdrantProjection


async def test_sync_projects_a_zero_padded_postgres_vector_at_collection_width(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    collection_id = "00000000-0000-4000-8000-000000000001"
    chunk_id = "00000000-0000-4000-8000-000000000002"
    vector = [0.25] + [0.0] * 382 + [0.75]
    padded = vector_literal(vector)
    assert len(json.loads(padded)) == 1024

    generation = AsyncMock()
    generation.fetchone.return_value = {"generation": 7}
    versions = AsyncMock()
    versions.fetchall.return_value = [{"point_id": chunk_id, "row_version": "12"}]
    batch = AsyncMock()
    batch.fetchall.return_value = [{
        "point_id": chunk_id,
        "modality": "text",
        "embedding": padded,
        "valid_from": 1700000000,
        "valid_to": None,
    }]
    conn = AsyncMock()
    conn.execute.side_effect = [generation, versions, batch, generation]

    projection = QdrantProjection(StorageConfig(qdrant_url="http://qdrant.test:6333"))
    name = projection.name(collection_id, 384)
    collection_path = f"/collections/deltarag_{name}"
    points = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == collection_path:
            if request.method == "GET":
                return httpx.Response(404)
            assert request.method == "PUT"
            assert json.loads(request.content)["vectors"] == {"size": 384, "distance": "Cosine"}
        elif request.url.path == f"{collection_path}/points/scroll":
            assert request.method == "POST"
            return httpx.Response(200, json={"result": {"points": []}})
        else:
            assert request.method == "PUT" and request.url.path == f"{collection_path}/points"
            points.extend(json.loads(request.content)["points"])
        return httpx.Response(200, json={"result": True})

    original_client = httpx.AsyncClient
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(
        "deltarag.storage.adapters.httpx.AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )

    assert await projection.sync(conn, collection_id, 384) == 7
    _, select, fetch = conn.execute.await_args_list
    sql, params = select.args
    assert "JOIN collections" in sql and "c.embedding_dim = %s" in sql
    assert "a.embedding IS NOT NULL" in sql and "vector_dims" not in sql
    assert params == (collection_id, 384)
    assert fetch.args[1] == ([chunk_id],)
    assert points == [{
        "id": chunk_id,
        "vector": vector,
        "payload": {"modality": "text", "valid_from": 1700000000.0, "valid_to": 253402300799.0},
    }]

    assert await projection.sync(conn, collection_id, 384) == 7
    assert conn.execute.await_count == 4
    assert len(points) == 1
