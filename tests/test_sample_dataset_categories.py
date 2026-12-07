import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine import public_samples
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from tests.sample_pack_http import isolate_cache, release_bytes

BUILTINS = {"dynamic_sla_policy", "dynamic_architecture_rfc"}
BUNDLED_STATIC = {"beir_scifact", "beir_nfcorpus", "beir_fiqa", "hotpotqa_distractor"}
DYNAMIC_IDS = {"nist_fips203", *BUILTINS}
STATIC_IDS = {
    *BUNDLED_STATIC,
    "vidore_tatdqa",
    "ultradomain_agriculture",
    "ultradomain_cs",
    "ultradomain_legal",
    "ultradomain_mix",
}


def _client(tmp_path: Path) -> TestClient:
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(tmp_path / "sample-datasets.db")
    config.storage.cas_dir = str(tmp_path / "blobs")
    return TestClient(create_app(DeltaRAGService(config)))


def _import(client: TestClient, dataset: str, collection: str = "default") -> list[dict[str, Any]]:
    response = client.post(
        f"/api/v1/collections/{collection}/seed-demo", params={"dataset": dataset}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_sample_category_metadata_is_available_without_local_assets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_datasets = tmp_path / "datasets"
    empty_datasets.mkdir()
    calls: list[str] = []
    isolate_cache(monkeypatch, tmp_path / "cache", release_bytes(calls))
    monkeypatch.setattr(public_samples, "DATASETS_DIR", empty_datasets)
    listed = public_samples.list_sample_datasets()
    assert calls == []
    ready = {row["id"]: row for row in listed if row["unavailable_reason"] is None}
    assert ready.keys() == BUNDLED_STATIC | BUILTINS
    assert all(row["docs_count"] > 0 for row in ready.values())
    for row in listed:
        if row["id"] in BUILTINS:
            assert row["included"] and not row["remote"] and not row["downloadable"]
        elif row["id"] in BUNDLED_STATIC:
            assert not row["included"] and row["remote"] and row["downloadable"]
            assert row["cases"] == []
        else:
            assert row["unavailable_reason"] == "missing"
            assert row["setup"]
            assert not row["downloadable"] and not row["included"]

    with _client(tmp_path) as client:
        response = client.get("/api/v1/collections/sample-datasets")
        assert response.status_code == 200
        rows = response.json()
        assert rows == listed == client.get("/api/v1/system/sample-datasets").json()
        for group, datasets in (("static", BUNDLED_STATIC), ("dynamic", BUILTINS)):
            receipts = _import(client, group)
            assert len(receipts) == sum(ready[name]["commits_count"] for name in datasets)
    assert {row["id"] for row in rows if row["category"] == "static"} == STATIC_IDS
    assert {row["id"] for row in rows if row["category"] == "dynamic"} == DYNAMIC_IDS
    for row in rows:
        dataset = row["id"]
        if dataset in BUILTINS:
            assert row["unavailable_reason"] is None
            assert row["docs_count"] == 2
            assert row["commits_count"] == 6
            assert 2 <= len(row["cases"]) <= 3
            assert any("at_time" in case for case in row["cases"])
        elif dataset not in BUNDLED_STATIC:
            assert row["unavailable_reason"] == "missing"


@pytest.mark.parametrize("local_pack", [
    {"documents": [{"asset": "missing.pdf"}]},
    {"corpus_jsonl": "missing.jsonl"},
])
def test_broken_local_pack_stays_remote_until_import_downloads_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    local_pack: dict[str, Any],
) -> None:
    studio = tmp_path / "studio"
    studio.mkdir()
    calls: list[str] = []
    isolate_cache(monkeypatch, tmp_path / "cache", release_bytes(calls))
    (studio / "beir_scifact.json").write_text(json.dumps(local_pack), encoding="utf-8")
    monkeypatch.setattr(public_samples, "DATASETS_DIR", tmp_path)
    row = next(row for row in public_samples.list_sample_datasets() if row["id"] == "beir_scifact")
    assert calls == []
    assert row["downloadable"] and row["remote"] and not row["included"]
    assert row["unavailable_reason"] is None
    with _client(tmp_path) as client:
        assert len(_import(client, "beir_scifact")) == row["docs_count"] > 0
    assert calls and all(url.startswith("https://raw.githubusercontent.com/") for url in calls)


def test_static_and_dynamic_imports_are_disjoint_and_keep_revision_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = tmp_path / "studio"
    studio.mkdir()
    (studio / "beir_scifact.json").write_text(
        '{"documents": [{"external_id": "fixture/scifact.md", "title": "Fixture", '
        '"text": "Static benchmark text."}], "cases": []}',
        encoding="utf-8",
    )
    def fail_closed(url: str) -> bytes:
        raise AssertionError(url)

    isolate_cache(monkeypatch, tmp_path / "cache", fail_closed)
    monkeypatch.setattr(public_samples, "DATASETS_DIR", tmp_path)
    with _client(tmp_path) as client:
        created = client.post("/api/v1/collections", json={"name": "static-samples"})
        assert created.status_code == 200, created.text
        static = _import(client, "beir_scifact", "static-samples")
        assert [(row["external_id"], row["version"]) for row in static] == [
            ("fixture/scifact.md", 1)
        ]
        dynamic = _import(client, "dynamic")
        by_external_id = defaultdict(list)
        for row in dynamic:
            by_external_id[row["external_id"]].append(row)
        assert len(dynamic) == 12
        assert len(by_external_id) == 4
        assert [[row["version"] for row in revisions] for revisions in by_external_id.values()] == [
            [1, 2, 3]
        ] * 4
        assert all(
            any(row["summary"]["reuse_ratio"] > 0 for row in revisions[1:])
            for revisions in by_external_id.values()
        )

        collections = {row["name"]: row for row in client.get("/api/v1/collections").json()}
        assert collections["default"]["staged_chunks"] > 0
        assert collections["default"]["history_chunks"] > 0
        assert len([row for row in dynamic if row["staged"]]) == 1
        sla = by_external_id["samples/sla-policy/enterprise-sla.md"]
        assert sla[2]["staged"] is True
        assert datetime.fromisoformat(sla[2]["valid_from"]) > datetime.now(UTC)
        rfc = by_external_id["samples/architecture-rfc/distributed-architecture.md"]
        assert "Task queue" in str(rfc[0]["toc_tree"])
        assert "Region failover" in str(rfc[2]["toc_tree"])

        path = "/api/v1/collections/default/search"
        query = "Northstar monthly availability commitment"
        for at_time, version, expected in [
            ("2024-03-15T00:00:00Z", 1, "99.5%"),
            (None, 2, "99.9%"),
            (sla[2]["valid_from"], 3, "99.95%"),
        ]:
            body = {"query": query, "top_k": 30}
            if at_time:
                body.update(at_time=at_time, temporal_mode="point_in_time")
            response = client.post(path, json=body)
            assert response.status_code == 200, response.text
            commitments = [
                hit["chunk"]
                for hit in response.json()["hits"]
                if hit["chunk"]["external_id"] == sla[0]["external_id"]
                and "monthly availability commitment is" in hit["chunk"]["text_content"]
            ]
            assert {chunk["version"] for chunk in commitments} == {version}
            assert any(expected in chunk["text_content"] for chunk in commitments)


def test_individual_sample_import_requires_docs_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(public_samples, "DATASETS_DIR", tmp_path / "missing")
    with _client(tmp_path) as client:
        owner = {"email": "owner@example.test", "username": "Owner", "password": "fixture-secret"}
        assert client.post("/api/v1/auth/register", json=owner).status_code == 200
        individual = _import(client, "dynamic_architecture_rfc")
        assert len(individual) == 6
        assert all(row["external_id"].startswith("samples/architecture-rfc/") for row in individual)

        viewer = {
            "email": "viewer@example.test",
            "username": "Viewer",
            "password": "fixture-secret",
        }
        assert (
            client.post("/api/v1/admin/users", json={**viewer, "role": "viewer"}).status_code == 200
        )
        assert client.post("/api/v1/auth/login", json=viewer).status_code == 200
        assert client.get("/api/v1/collections/default/documents").status_code == 200
        seed = client.post(
            "/api/v1/collections/default/seed-demo", params={"dataset": "dynamic_sla_policy"}
        )
        assert seed.status_code == 403
