from __future__ import annotations

import io
import sqlite3
from collections import Counter
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
import test_storage_contract
from fastapi.testclient import TestClient
from PIL import Image

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.storage.sqlite import SqliteStorage

ENDPOINT = "/api/v1/collections/default/visualize"
PASSWORD = "visualization-test-password"
contract_service = test_storage_contract.service


@pytest.fixture
def studio(tmp_path: Path):
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(tmp_path / "visualize.db")
    config.storage.cas_dir = str(tmp_path / "blobs")
    service = DeltaRAGService(config)
    with TestClient(create_app(service)) as client:
        response = client.post(
            "/api/v1/auth/register",
            json={"email": "owner@example.test", "username": "Owner", "password": PASSWORD},
        )
        assert response.is_success, response.text
        yield client, service


def _upsert(
    client: TestClient, external_id: str, content: str, valid_from: datetime | None = None
) -> dict:
    payload = {"external_id": external_id, "content": content}
    if valid_from is not None:
        payload["valid_from"] = valid_from.isoformat()
    response = client.post("/api/v1/collections/default/documents/upsert-text", json=payload)
    assert response.is_success, response.text
    return response.json()


def test_empty_collection_and_query_bounds(studio):
    client, _ = studio
    response = client.get(ENDPOINT)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["collection"] == {
        "name": "default",
        "embedding_dim": 1024,
        "embed_model": "qwen3-vl-embedding",
        "storage_backend": "sqlite",
        "active_chunks": 0,
        "staged_chunks": 0,
        "history_chunks": 0,
    }
    assert data["summary"] == {
        "total_lineages": 0,
        "active_lineages": 0,
        "archived_lineages": 0,
        "total_versions": 0,
        "total_toc_nodes": 0,
        "text_chunks": 0,
        "visual_chunks": 0,
        "avg_reuse_ratio": None,
    }
    assert data["lineages"] == data["points"] == []
    assert data["truncated"] is False
    assert client.get(ENDPOINT, params={"max_chunks": 49}).status_code == 422
    assert client.get(ENDPOINT, params={"max_chunks": 1201}).status_code == 422
    assert client.get("/api/v1/collections/missing/visualize").status_code == 404


def test_partition_sampling_retains_small_partitions_and_omits_vectors(studio):
    client, svc = studio
    now = datetime.now(UTC)
    first = _upsert(client, "policy", "# Policy\n\nLegacy policy text.", now - timedelta(days=60))
    sections = "\n\n".join(
        f"## Chapter {number}\n\nClause {number} sets a distinct example. "
        + "Current evidence. " * 16
        for number in range(66)
    )
    second = _upsert(client, "policy", f"# Policy\n\n{sections}", now - timedelta(days=30))
    third = _upsert(
        client, "policy", "# Policy\n\nScheduled replacement.", now + timedelta(days=30)
    )
    assert [row["version"] for row in (first, second, third)] == [1, 2, 3]

    storage = svc.storage
    assert isinstance(storage, SqliteStorage)
    assert client.portal is not None

    def deny_vector_reads(action, table, column, _db, _trigger):
        if action == sqlite3.SQLITE_READ and column in {
            "embedding",
            "anchor_embedding",
            "full_embedding",
        }:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    client.portal.call(storage.conn.set_authorizer, deny_vector_reads)
    try:
        response = client.get(ENDPOINT, params={"max_chunks": 50})
    finally:
        client.portal.call(storage.conn.set_authorizer, None)
    assert response.is_success, response.text
    data = response.json()
    collection, summary, points = data["collection"], data["summary"], data["points"]
    assert collection["active_chunks"] >= 66
    assert collection["staged_chunks"] == 1
    assert collection["history_chunks"] > 0
    assert data["truncated"] is True
    assert len(points) == len({point["chunk_id"] for point in points}) == 50
    sampled = Counter(point["partition"] for point in points)
    assert sampled == {"active": 24, "staged": 1, "history": 25}
    assert summary["text_chunks"] == sum(collection[f"{partition}_chunks"] for partition in sampled)
    assert summary["total_versions"] == 3
    assert summary["active_lineages"] == 1
    assert summary["archived_lineages"] == 0
    assert data["lineages"][0]["lineage_id"] == first["lineage_id"]
    assert data["lineages"][0]["active_text_chunks"] == collection["active_chunks"]
    versions = data["lineages"][0]["versions"]
    assert [version["version"] for version in versions] == [1, 2, 3]
    assert versions[0]["history_count"] >= 1
    assert versions[1]["active_count"] == collection["active_chunks"]
    assert versions[2]["staged_count"] == collection["staged_chunks"]
    assert sum(version["toc_node_count"] for version in versions) == summary["total_toc_nodes"]
    for point in points:
        assert point["lineage_id"] == first["lineage_id"]
        assert point["external_id"] == "policy"
        assert len(point["text_preview"]) <= 160
        assert type(point["reading_order"]) is int
        assert datetime.fromisoformat(point["tx_from"]).tzinfo is not None
        if point["partition"] == "active":
            assert point["section_depth"] == 2
            assert point["version"] == 2
        if point["partition"] == "staged":
            assert point["version"] == 3
            assert datetime.fromisoformat(point["valid_from"]) > now
            assert point["valid_to"] is None

    all_points = client.get(ENDPOINT).json()
    assert all_points["truncated"] is False
    assert len(all_points["points"]) == summary["text_chunks"]


def test_visual_points_and_archived_lineage(studio):
    client, _ = studio
    png = io.BytesIO()
    Image.new("RGB", (64, 32), (80, 100, 120)).save(png, "PNG")
    image = client.post(
        "/api/v1/editor/default/images",
        files={"file": ("diagram.png", png.getvalue(), "image/png")},
    )
    assert image.is_success, image.text
    _upsert(
        client,
        "diagram.md",
        f"# Drawings\n\n## Architecture / Overview\n\n![Diagram]({image.json()['url']})",
    )
    _upsert(client, "archive.md", "# Retired document\n\nKeep for audit.")
    assert client.delete("/api/v1/collections/default/documents/archive.md").is_success
    data = client.get(ENDPOINT).json()
    assert data["summary"]["active_lineages"] == 1
    assert data["summary"]["archived_lineages"] == 1
    assert data["summary"]["visual_chunks"] == 1
    assert data["lineages"][0]["is_deleted"] is True
    assert data["lineages"][1]["active_visual_chunks"] == 1
    visual = next(point for point in data["points"] if point["modality"] == "visual_region")
    assert visual["partition"] == "active"
    assert visual["section_depth"] == 3
    assert visual["page_num"] == 1


def test_visualization_enforces_workspace_and_collection_grants(studio):
    client, svc = studio
    assert client.portal is not None
    tenant = client.post("/api/v1/tenants", json={"name": "Private workspace"})
    assert tenant.is_success, tenant.text
    other_id = tenant.json()["tenant_id"]
    client.portal.call(partial(svc.ensure_collection, "private-data", tenant_id=other_id))
    other = "/api/v1/collections/private-data/visualize"
    assert client.get(other).status_code == 403
    assert client.post("/api/v1/auth/switch-tenant", json={"tenant_id": other_id}).is_success
    assert client.get(other).is_success
    assert client.get(ENDPOINT).status_code == 403
    assert client.post("/api/v1/auth/switch-tenant", json={"tenant_id": "default"}).is_success

    member = {
        "email": "reader@example.test",
        "username": "Reader",
        "password": PASSWORD,
        "role": "member",
    }
    created = client.post("/api/v1/admin/users", json=member)
    assert created.is_success, created.text
    login = client.post("/api/v1/auth/login", json=member)
    assert login.is_success, login.text
    member_auth = {"Authorization": f"Bearer {login.json()['token']}"}
    assert client.get(other, headers=member_auth).status_code == 403
    assert client.get(ENDPOINT, headers=member_auth).is_success

    admin = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.test", "password": PASSWORD}
    )
    assert admin.is_success, admin.text
    access = "/api/v1/collections/default/access"
    locked = client.put(access, json={"mode": "custom", "grants": {}})
    assert locked.is_success, locked.text
    assert client.get(ENDPOINT, headers=member_auth).status_code == 403
    member_id = login.json()["user"]["user_id"]
    granted = client.put(access, json={"mode": "custom", "grants": {member_id: "read"}})
    assert granted.is_success, granted.text
    assert client.get(ENDPOINT, headers=member_auth).is_success


async def test_visualization_storage_contract(contract_service):
    storage = contract_service.storage
    now = datetime.now(UTC)
    revisions = (
        (now - timedelta(days=60), "Initially use red labels."),
        (now - timedelta(days=30), "Currently use blue labels."),
        (now + timedelta(days=30), "Next month use green labels."),
    )
    for valid_from, text in revisions:
        await contract_service.upsert_text(
            collection_name="visualization-contract",
            external_id="rules",
            text_content=f"# Operations\n\n## Labels\n\n{text}",
            valid_from=valid_from,
        )

    collection = await storage.get_collection("visualization-contract")
    assert collection is not None
    assert await storage.visualize_collection(collection.name, "other-workspace", 400) is None
    result = await storage.visualize_collection(collection.name, "default", 400)
    assert result is not None
    assert result.collection.storage_backend == storage.backend_name
    assert result.collection.embedding_dim == collection.embedding_dim
    assert result.summary.total_versions == 3
    assert result.summary.total_toc_nodes >= 6
    assert result.summary.avg_reuse_ratio == collection.avg_reuse_ratio
    assert {point.partition for point in result.points} == {"active", "staged", "history"}
    assert {point.section_depth for point in result.points} == {2}
    assert all(point.reading_order == 0 for point in result.points if point.partition != "history")
    assert result.lineages[0].created_at == result.lineages[0].versions[0].committed_at
    assert not result.truncated
