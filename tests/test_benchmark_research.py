"""Recorded LivingDocBench and QASPER evidence stays out of live benchmark runs."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from deltarag.engine.benchmark import BenchmarkRunner
from deltarag.engine.benchmark_research import (
    EvidenceMismatch,
    ReleaseUnavailable,
    catalog,
    download_verified_report,
    is_recorded_study,
    replay,
)
from deltarag.interfaces.routers.benchmark import BenchmarkRequest

ROOT = Path(__file__).resolve().parents[1]


def _study(study_id: str) -> dict:
    return next(item for item in catalog()["studies"] if item["id"] == study_id)


def test_catalog_keeps_scorecard_candidates_and_qasper_distinct() -> None:
    studies = {item["id"]: item for item in catalog()["studies"]}
    assert studies["livingdocbench-v1-offline"]["gold"] is True
    assert studies["livingdocbench-v1-offline"]["semantics"] == "historical_frozen"
    metrics = {item["label"]: item["value"] for item in studies["livingdocbench-v1-offline"]["metrics"]}
    assert metrics["Stage-0 assertions"] == "306/306"
    assert metrics["Pairs / pages"] == "5 / 441"

    acquired = studies["livingdocbench-acquired-candidates"]
    assert acquired["gold"] is False and acquired["semantics"] == "candidate"
    assert acquired["comparison"] == "not_comparable"
    assert {item["label"]: item["value"] for item in acquired["metrics"]}["Pairs / pages"] == "4 / 2551"
    rows = replay(acquired["id"])["rows"]
    assert len(rows) == 4 and {row["gold"] for row in rows} == {"false"}
    assert {row["unchanged"] for row in rows} == {"0", "1", "20"}

    parser = {item["label"]: item["value"] for item in studies["qasper-parser-stages"]["metrics"]}
    assert parser["PyMuPDF top 5"] == "3/36" and parser["Docling top 5"] == "9/36"
    assert parser["Embedder"] == "mock-hash-384"
    assert "16.67 pp" in parser["Top-5 paired difference"]

    minilm = {item["label"]: item["value"] for item in studies["qasper-minilm-budget"]["metrics"]}
    assert minilm["Top 5"] == "12/36 vs 18/36"
    assert minilm["Local P50"] == "370.4 ms vs 578.3 ms"
    assert len(replay("qasper-minilm-budget")["rows"]) == 36

    mock = {item["label"]: item["value"] for item in studies["qasper-mock-budget"]["metrics"]}
    assert mock["Window hit"] == "6/36 vs 20/36"
    assert mock["Unreranked top 5"] == "3/36 vs 3/36"
    assert mock["Adopt budget 20"] == "false"
    assert all(item["runnable"] is False for item in studies.values())


def test_recorded_studies_cannot_launch() -> None:
    assert is_recorded_study("qasper-mock-budget") is True
    assert is_recorded_study("deltarag_core") is False
    with pytest.raises(ValidationError, match="cannot be launched"):
        BenchmarkRequest(dataset="livingdocbench-acquired-candidates")
    BenchmarkRequest(dataset="deltarag_core", fusion_mode="potas")
    runner = BenchmarkRunner(object())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="cannot be launched"):
        asyncio.run(runner.start(dataset="qasper-parser-stages"))


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_release_download_checks_pin_and_digest() -> None:
    report = next(item for item in _study("qasper-mock-budget")["reports"] if item["id"] == "mock-window")
    body = (ROOT / "benchmarks/evidence/qasper-holdout-candidate-budget-2026-12-08/result.json").read_bytes()
    release = report["release_url"]

    def ok(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "raw.githubusercontent.com"
        assert str(request.url) == release
        assert "/v0.2.9/benchmarks/evidence/" in request.url.path
        return httpx.Response(200, content=body)

    async def run_ok() -> None:
        async with _client(ok) as client:
            downloaded, asset = await download_verified_report("qasper-mock-budget", "mock-window", client=client)
        assert downloaded == body and asset == report["asset"]

    asyncio.run(run_ok())

    def redirected(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://example.com/report.json"})

    async def run_redirected() -> None:
        async with _client(redirected) as client:
            with pytest.raises(ReleaseUnavailable, match="Pinned GitHub"):
                await download_verified_report("qasper-mock-budget", "mock-window", client=client)

    asyncio.run(run_redirected())

    def missing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"missing")

    async def run_missing() -> None:
        with pytest.raises(ReleaseUnavailable):
            await download_verified_report("qasper-mock-budget", "mock-window", client=_client(missing))

    asyncio.run(run_missing())

    def tampered(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b'{"gold": true}')

    async def run_tampered() -> None:
        with pytest.raises(EvidenceMismatch, match="do not match"):
            await download_verified_report("qasper-mock-budget", "mock-window", client=_client(tampered))

    asyncio.run(run_tampered())
