"""On-demand overview packs: allowlist, hash, cache, and offline status."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine import benchmark_datasets, public_samples, sample_download
from deltarag.engine.sample_download import SampleFetchError
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from tests.sample_pack_http import isolate_cache, release_bytes

ROOT = Path(__file__).resolve().parents[1]


def test_release_allowlist_rejects_other_urls() -> None:
    url = sample_download.pack_url("beir_scifact")
    assert url == (
        f"https://raw.githubusercontent.com/DeltaRAG-Studio/DeltaRAG/{sample_download.RELEASE_TAG}/"
        "release/public-samples/beir_scifact.json"
    )
    assert sample_download.assert_allowed(url) == "beir_scifact"
    for blocked in (
        url.replace("https://", "http://"),
        url.replace("raw.githubusercontent.com", "example.com"),
        url + "?raw=1",
        "https://user:pw@raw.githubusercontent.com/DeltaRAG-Studio/DeltaRAG/v0.2.9/release/public-samples/beir_scifact.json",
        url.replace("beir_scifact.json", "../secrets.json"),
    ):
        with pytest.raises(SampleFetchError, match="allowlist"):
            sample_download.assert_allowed(blocked)


def test_fetch_checks_hash_and_replaces_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    isolate_cache(monkeypatch, tmp_path, release_bytes(calls))
    body = sample_download.fetch_pack("beir_fiqa")
    cached = tmp_path / "beir_fiqa.json"
    assert cached.read_bytes() == body
    assert sample_download.read_cached("beir_fiqa") == body
    assert list(tmp_path.glob("*.partial")) == []
    assert calls == [sample_download.pack_url("beir_fiqa")]

    def bad(_url: str) -> bytes:
        return b"not-the-pack"

    monkeypatch.setattr(sample_download, "_reader", bad)
    with pytest.raises(SampleFetchError, match="SHA-256"):
        sample_download.fetch_pack("beir_fiqa")
    assert cached.read_bytes() == body

    monkeypatch.setattr(sample_download, "_reader", lambda _url: b"x" * (sample_download.MAX_BYTES + 1))
    with pytest.raises(SampleFetchError, match="size limit"):
        sample_download.fetch_pack("hotpotqa_distractor")
    assert not (tmp_path / "hotpotqa_distractor.json").exists()


def test_import_reports_offline_and_leaves_the_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(_url: str) -> bytes:
        raise OSError("network down")

    isolate_cache(monkeypatch, tmp_path / "cache", offline)
    monkeypatch.setattr(public_samples, "DATASETS_DIR", tmp_path / "missing")
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(tmp_path / "offline.db")
    config.storage.cas_dir = str(tmp_path / "blobs")
    with TestClient(create_app(DeltaRAGService(config))) as client:
        listed = client.get("/api/v1/system/sample-datasets")
        assert listed.status_code == 200
        card = next(row for row in listed.json() if row["id"] == "beir_scifact")
        assert card["downloadable"] and card["remote"] and not card["included"]
        failed = client.post("/api/v1/collections/default/seed-demo", params={"dataset": "static"})
        assert failed.status_code == 400
        assert "download" in failed.json()["detail"].lower()
        docs = client.get("/api/v1/collections/default/documents")
        assert docs.status_code == 200
        assert docs.json() == [] or docs.json().get("documents") in ([], None)
    assert list((tmp_path / "cache").glob("*.json")) == []
    assert not (tmp_path / "offline.db").read_bytes().count(b"beir/scifact")


def test_cached_pack_imports_without_calling_the_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    isolate_cache(monkeypatch, tmp_path / "cache", release_bytes(calls))
    sample_download.fetch_pack("hotpotqa_distractor")
    calls.clear()

    def explode(_url: str) -> bytes:
        raise AssertionError("network")

    monkeypatch.setattr(sample_download, "_reader", explode)
    monkeypatch.setattr(public_samples, "DATASETS_DIR", tmp_path / "missing")
    row = next(row for row in public_samples.list_sample_datasets() if row["id"] == "hotpotqa_distractor")
    assert row["included"] and row["remote"] and not row["downloadable"]
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(tmp_path / "cached.db")
    config.storage.cas_dir = str(tmp_path / "blobs")
    with TestClient(create_app(DeltaRAGService(config))) as client:
        imported = client.post(
            "/api/v1/collections/default/seed-demo", params={"dataset": "hotpotqa_distractor"}
        )
        assert imported.status_code == 200, imported.text
        assert len(imported.json()) == row["docs_count"] == 30


def test_missing_beir_keeps_official_archive_and_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = (ROOT / "benchmarks" / "download_benchmarks.py").read_text(encoding="utf-8")
    for name in ("scifact", "nfcorpus", "fiqa"):
        assert f"https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/{name}.zip" in script
    monkeypatch.setattr(benchmark_datasets, "BENCH_DATASETS_DIR", tmp_path)
    rows = {row["id"]: row for row in benchmark_datasets.list_datasets()}
    assert rows["deltarag_core"]["available"] is True
    assert "hand-written" in rows["deltarag_core"]["description"]
    scifact = rows["beir_scifact"]
    assert scifact["available"] is False
    assert "scifact.zip" in scifact["description"]
    assert "benchmarks/datasets/scifact" in scifact["description"]
    assert "not a substitute" in scifact["description"]
    with pytest.raises(ValueError, match="scifact.zip"):
        benchmark_datasets.load_dataset("beir_scifact", "full")


def test_release_packs_are_source_data_not_package_files() -> None:
    packaged = ROOT / "src" / "deltarag" / "engine" / "bundled_samples"
    assert not packaged.exists()
    names = {path.name for path in (ROOT / "release" / "public-samples").glob("*.json")}
    assert names == {"beir_scifact.json", "beir_nfcorpus.json", "beir_fiqa.json", "hotpotqa_distractor.json"}
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'packages = ["src/deltarag"]' in text
    assert "/release/public-samples/**" in text and "/benchmarks/evidence/**" in text
