from __future__ import annotations

from pathlib import Path

import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.pricing import (
    SUPPORTED_CURRENCIES,
    CatalogPriceIndex,
)
from deltarag.engine.service import DeltaRAGService
from deltarag.model_catalog import (
    _builtin_entries,
    _normalise_models_dev,
    _normalise_openrouter,
)
from deltarag.storage.base import compute_collection_reuse_stats


def _make_service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "test.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 128
    cfg.models.reranker.provider = "mock"
    return DeltaRAGService(cfg)


@pytest.mark.asyncio
async def test_collection_avg_reuse_survives_more_than_15_commits_and_v1_cache(
    tmp_path: Path,
) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        # 1. Empty collection -> None
        empty_col = await svc.ensure_collection("empty_kb", description="no commits yet")
        assert empty_col.avg_reuse_ratio is None
        assert empty_col.total_commits == 0
        assert empty_col.reuse_scope == "none"

        # 2. Collection with an early v2 incremental commit buried under 18 newer v1 commits
        await svc.ensure_collection("deep_kb")
        await svc.upsert_text(
            collection_name="deep_kb",
            external_id="doc-inc",
            title="Incremental Doc",
            text_content="# Intro\n\nStable paragraph A.\n\n# Body\n\nStable paragraph B.\n",
        )
        r2 = await svc.upsert_text(
            collection_name="deep_kb",
            external_id="doc-inc",
            title="Incremental Doc",
            text_content="# Intro\n\nStable paragraph A.\n\n# Body\n\nStable paragraph B.\n\n# Added\n\nBrand new section C.\n",
        )
        assert r2.version == 2
        assert r2.summary.reuse_ratio > 0

        for idx in range(18):
            await svc.upsert_text(
                collection_name="deep_kb",
                external_id=f"doc-v1-{idx}",
                title=f"Fresh Doc {idx}",
                text_content=f"# Fresh {idx}\n\nUnique content number {idx} for testing truncation.\n",
            )

        col = await svc.get_collection("deep_kb")
        assert col is not None
        assert col.total_commits == 20
        assert col.incremental_commits == 1
        assert col.reuse_scope == "incremental"
        assert col.avg_reuse_ratio is not None
        assert col.avg_reuse_ratio == pytest.approx(r2.summary.reuse_ratio, abs=1e-3)

        # 3. Collection with only v1 commits that reused cached vectors (cross-doc cache reuse)
        await svc.ensure_collection("cache_kb")
        shared_text = "# Shared\n\nIdentical cached paragraph across two distinct v1 documents.\n"
        await svc.upsert_text(
            collection_name="cache_kb",
            external_id="cached-v1-a",
            title="Cached V1 A",
            text_content=shared_text,
        )
        await svc.upsert_text(
            collection_name="cache_kb",
            external_id="cached-v1-b",
            title="Cached V1 B",
            text_content=shared_text,
        )
        cache_refreshed = await svc.get_collection("cache_kb")
        assert cache_refreshed is not None
        assert cache_refreshed.incremental_commits == 0
        assert cache_refreshed.total_commits == 2
        assert cache_refreshed.avg_reuse_ratio is not None
        # Verify helper handles v1 cache-only rows directly as well
        ratio, inc, total, scope = compute_collection_reuse_stats(
            [(1, '{"reuse_ratio": 0.9}'), (1, {"reuse_ratio": 0.7})]
        )
        assert (ratio, inc, total, scope) == (0.8, 0, 2, "cache")
    finally:
        await svc.stop()


def test_catalog_pricing_normalisers_and_resolution() -> None:
    md_entries = _normalise_models_dev(
        {
            "openai": {
                "name": "OpenAI",
                "api": "https://api.openai.com/v1",
                "models": {
                    "gpt-4o": {
                        "id": "gpt-4o",
                        "name": "GPT-4o",
                        "cost": {"input": 2.5, "output": 10.0},
                        "limit": {"context": 128000, "output": 16384},
                    }
                },
            }
        }
    )
    assert len(md_entries) == 1
    assert md_entries[0].input_price_per_m == 2.5
    assert md_entries[0].output_price_per_m == 10.0

    or_entries = _normalise_openrouter(
        {
            "data": [
                {
                    "id": "anthropic/claude-sonnet-4",
                    "name": "Claude Sonnet 4",
                    "pricing": {"prompt": "0.000003", "completion": "0.000015"},
                    "context_length": 200000,
                }
            ]
        }
    )
    assert len(or_entries) == 1
    assert or_entries[0].input_price_per_m == 3.0
    assert or_entries[0].output_price_per_m == 15.0

    idx = CatalogPriceIndex([*_builtin_entries(), *md_entries, *or_entries])

    q_openai = idx.resolve("openai_compat", "gpt-4o")
    assert q_openai.priced is True
    assert q_openai.source == "models.dev"
    assert q_openai.input_per_m == 2.5
    assert q_openai.output_per_m == 10.0

    q_dash = idx.resolve("dashscope", "qwen3-vl-embedding")
    assert q_dash.priced is True
    assert q_dash.input_per_m == pytest.approx(0.07)

    q_local = idx.resolve("vllm", "Qwen/Qwen3-Embedding-8B")
    assert q_local.priced is True
    assert q_local.source == "local_free"
    assert q_local.input_per_m == 0.0
    assert q_local.output_per_m == 0.0

    q_unknown = idx.resolve("openai_compat", "my-private-unlisted-model-x9")
    assert q_unknown.priced is False
    assert q_unknown.source == "unpriced"


@pytest.mark.asyncio
async def test_usage_summary_computes_costs_and_fx_rates(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        # 1M prompt + 500k output on deepseek-chat ($0.27/M in, $1.10/M out) -> $0.27 + $0.55 = $0.82
        await svc.usage.record(
            source="chat",
            provider="deepseek",
            model="deepseek-chat",
            tenant_id="default",
            user_id="u1",
            prompt_tokens=1_000_000,
            output_tokens=500_000,
            estimated=False,
        )
        # 1M prompt on dashscope qwen3-vl-embedding ($0.07/M in) -> $0.07
        await svc.usage.record(
            source="ingest.embed",
            provider="dashscope",
            model="qwen3-vl-embedding",
            tenant_id="default",
            user_id="",
            prompt_tokens=1_000_000,
            output_tokens=0,
            estimated=True,
        )
        # Local mock -> $0.00
        await svc.usage.record(
            source="search.rerank",
            provider="mock",
            model="mock-reranker",
            tenant_id="default",
            user_id="u1",
            prompt_tokens=200_000,
            output_tokens=0,
            estimated=True,
        )
        # Unknown model -> unpriced
        await svc.usage.record(
            source="editor",
            provider="openai_compat",
            model="custom-unlisted-xyz",
            tenant_id="default",
            user_id="u1",
            prompt_tokens=100_000,
            output_tokens=50_000,
            estimated=True,
        )

        summary = await svc.usage_summary("default", days=30)
        assert summary["totals"]["cost_usd"] == pytest.approx(0.89, abs=1e-5)
        assert summary["totals"]["input_cost_usd"] == pytest.approx(0.34, abs=1e-5)
        assert summary["totals"]["output_cost_usd"] == pytest.approx(0.55, abs=1e-5)
        assert summary["pricing"]["base_currency"] == "USD"
        assert "openai_compat/custom-unlisted-xyz" in summary["pricing"]["unpriced_models"]
        for code in SUPPORTED_CURRENCIES:
            assert summary["pricing"]["fx_rates"][code] > 0

        by_model = {row["model"]: row for row in summary["by_model"]}
        assert by_model["deepseek/deepseek-chat"]["cost_usd"] == pytest.approx(0.82, abs=1e-5)
        assert by_model["deepseek/deepseek-chat"]["priced"] is True
        assert by_model["mock/mock-reranker"]["cost_usd"] == 0.0
        assert by_model["mock/mock-reranker"]["price_source"] == "local_free"
        assert by_model["openai_compat/custom-unlisted-xyz"]["priced"] is False

        by_source = {row["source"]: row for row in summary["by_source"]}
        assert by_source["chat"]["cost_usd"] == pytest.approx(0.82, abs=1e-5)
        assert by_source["ingest.embed"]["cost_usd"] == pytest.approx(0.07, abs=1e-5)

        assert len(summary["by_day"]) == 1
        assert summary["by_day"][0]["cost_usd"] == pytest.approx(0.89, abs=1e-5)
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_benchmark_live_pipeline_telemetry_and_subscriber(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        runner = svc.benchmark_runner()
        started = await runner.start(
            dataset="deltarag_core",
            mode="full",
            top_k=10,
            tenant_id="default",
            user_id="",
            latency_mode="accurate",
        )
        run_id = started["run_id"]
        sub = runner.subscribe(run_id, "default", "")
        assert sub is not None
        _, queue = sub

        seen_events: list[str] = []
        try:
            while True:
                msg = await queue.get()
                seen_events.append(msg["type"])
                if msg["type"] in {"completed", "failed"}:
                    final_run = msg["data"]
                    break
        finally:
            runner.unsubscribe(run_id, queue)

        assert "completed" in seen_events
        assert "query_completed" in seen_events
        assert final_run["status"] == "completed"
        live = final_run["live"]
        assert live["stage"] == "completed"
        assert live["indexing"]["chunks_total"] > 0
        assert len(live["events"]) > 0

        res = final_run["result"]
        assert res["indexing_summary"]["chunks_total"] > 0
        assert len(res["per_query"]) > 0
        first = res["per_query"][0]
        assert "timings" in first
        assert "embed_ms" in first["timings"]
        assert "recall_ms" in first["timings"]
        assert first["fused_candidates"] >= 0
        if first["hits"]:
            assert "rrf" in first["hits"][0]
            assert "snippet" in first["hits"][0]
    finally:
        await svc.stop()
