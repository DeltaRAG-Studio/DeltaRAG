"""Budgeted two-hop retrieval: kernel cross-refs, snapshot lock, and Hotpot metrics."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from benchmarks.run_multihop_hotpotqa import (
    SupportFact,
    answer_em_f1,
    compare_retrievers,
    load_hotpot_examples,
    score_support,
)
from deltarag.config import DeltaRAGConfig
from deltarag.engine.multihop import BudgetedTwoHopRetriever, HopBudget
from deltarag.engine.retrieval import chunk_in_snapshot
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord, SearchHit, SearchResponse


def _cfg(tmp_path: Path) -> DeltaRAGConfig:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "hop.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.storage.default_embedding_dim = 1024
    cfg.models.embedding.provider = "mock"
    cfg.models.embedding.dimensions = 1024
    cfg.models.reranker.provider = "none"
    return cfg


def _chunk(chunk_id: str, text: str, title: str, *, valid_from: datetime | None = None) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        collection_id="c",
        lineage_id="doc-a",
        anchor_id=f"anchor-{chunk_id}",
        version=1,
        modality="text",
        exact_hash=f"hash-{chunk_id}",
        text_content=text,
        valid_from=valid_from or datetime(2024, 6, 1, tzinfo=UTC),
        doc_title=title,
        external_id="doc-a",
    )


def _hit(chunk: ChunkRecord, score: float = 0.8) -> SearchHit:
    return SearchHit(
        chunk=chunk,
        rrf_score=score,
        final_score=score,
        context_envelope=chunk.text_content,
    )


def _response(kwargs: dict, hits: list[SearchHit]) -> SearchResponse:
    frozen = kwargs["frozen_now"]
    return SearchResponse(
        collection=kwargs["collection_name"],
        query=kwargs["query"],
        temporal_mode=kwargs["temporal_mode"],
        latency_mode=kwargs["latency_mode"],
        snapshot_valid_time=kwargs["at_time"] or frozen,
        snapshot_tx_time=kwargs["at_tx_time"] if kwargs["temporal_mode"] == "point_in_time" else frozen,
        hits=hits,
    )


def test_chunk_in_snapshot_rejects_future_valid_and_tx():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    current = _chunk("c1", "current", "Doc")
    current.tx_from = datetime(2025, 1, 1, tzinfo=UTC)
    assert chunk_in_snapshot(current, valid_time=now, tx_time=now)
    future_valid = current.model_copy(update={"valid_from": now + timedelta(days=1)})
    future_tx = current.model_copy(update={"tx_from": now + timedelta(seconds=1)})
    assert not chunk_in_snapshot(future_valid, valid_time=now, tx_time=now)
    assert not chunk_in_snapshot(future_tx, valid_time=now, tx_time=now)


@pytest.mark.parametrize("mode", ["on_demand", "rewrite"])
async def test_text_followup_runs_once_and_uses_only_first_wave_evidence(mode):
    question = "What city was the collaborator of Ada Lovelace born in?"
    first = _hit(_chunk("ada", "Ada Lovelace worked with Charles Babbage.", "Ada Lovelace"))
    second = _hit(_chunk("charles", "Charles Babbage was born in London.", "Charles Babbage"))
    calls: list[dict] = []

    async def search(**kwargs):
        calls.append(kwargs)
        return _response(kwargs, [first] if len(calls) == 1 else [second])

    result = await BudgetedTwoHopRetriever(search).retrieve(
        collections=["policies"], query=question, lineage_ids=["doc-a"],
        budget=HopBudget(max_bridges=2, followup_mode=mode),
    )
    assert len(calls) == result.stats.retrieval_calls == 2
    assert result.stats.llm_calls == 0
    assert result.bridges == ["Charles Babbage"]
    assert result.hits[1].expanded_from_chunk_id == first.chunk.chunk_id
    assert calls[0]["frozen_now"] == calls[1]["frozen_now"]
    assert calls[0]["lineage_ids"] == calls[1]["lineage_ids"] == ["doc-a"]
    followup = calls[1]["query"]
    assert "Charles Babbage" in followup
    assert (question in followup) == (mode == "on_demand")


async def test_text_followup_skips_when_two_queried_titles_are_already_present():
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        return _response(kwargs, [
            _hit(_chunk("1", "Ada Lovelace lived in London.", "Ada Lovelace")),
            _hit(_chunk("2", "Grace Hopper lived in New York.", "Grace Hopper")),
        ])

    result = await BudgetedTwoHopRetriever(search).retrieve(
        collections=["policies"], query="Were Ada Lovelace and Grace Hopper born in the same city?",
        budget=HopBudget(followup_mode="on_demand"),
    )
    assert result.stats.retrieval_calls == len(calls) == 1


async def test_orchestrator_locks_snapshot_and_budget():
    frozen = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    at_time = datetime(2024, 6, 2, tzinfo=UTC)
    at_tx = datetime(2026, 4, 1, tzinfo=UTC)
    calls: list[dict] = []
    ada = _hit(_chunk("hop1", "Ada Lovelace met Charles Babbage in London.", "Ada Lovelace"))
    machine = _hit(_chunk("hop2", "The Analytical Engine remained unfinished.", "Analytical Engine"), 0.4)

    async def fake_search(**kwargs):
        calls.append(kwargs)
        if "Ada Lovelace" in kwargs["query"] and kwargs["query"] != "Which machine did the countess design":
            hits = [machine]
        else:
            hits = [ada]
        return _response(kwargs, hits)

    retriever = BudgetedTwoHopRetriever(fake_search, latency_mode="fast", rerank_enabled=False)
    result = await retriever.retrieve(
        collections=["policies"],
        query="Which machine did the countess design",
        lineage_ids=["doc-a"],
        temporal_mode="point_in_time",
        at_time=at_time,
        at_tx_time=at_tx,
        budget=HopBudget(hop1_top_k=3, hop2_top_k=3, max_bridges=1, total_top_k=4),
        frozen_now=frozen,
    )
    assert len(calls) == 2
    for call in calls:
        assert call["collection_name"] == "policies"
        assert call["lineage_ids"] == ["doc-a"]
        assert call["temporal_mode"] == "point_in_time"
        assert call["at_time"] == at_time
        assert call["at_tx_time"] == at_tx
        assert call["frozen_now"] == frozen
        assert call["structural_hop"] is False
    assert result.stats.retrieval_calls == 2
    assert result.stats.embed_calls == 2
    assert result.stats.rerank_calls == 0
    assert result.stats.llm_calls == 0
    assert result.snapshot.frozen_now == frozen
    hop2 = [hit for hit in result.hits if hit.hop_index == 2]
    assert hop2
    assert hop2[0].expanded_from_chunk_id == "hop1"
    assert "Analytical Engine" in hop2[0].chunk.text_content

    class _Rewriter:
        async def rewrite(self, question: str, clues: list[str]) -> str:
            return f"bridge:{clues[0]}"

    calls.clear()
    rewritten = BudgetedTwoHopRetriever(
        fake_search, latency_mode="accurate", rerank_enabled=True, rewriter=_Rewriter()
    )
    second = await rewritten.retrieve(
        collections=["policies"],
        query="Which machine did the countess design",
        lineage_ids=["doc-a"],
        temporal_mode="point_in_time",
        at_time=at_time,
        at_tx_time=at_tx,
        budget=HopBudget(max_bridges=1),
        frozen_now=frozen,
    )
    assert second.stats.llm_calls == 1
    assert second.stats.rerank_calls == 2
    assert calls[1]["query"] == "bridge:Ada Lovelace"
    assert calls[1]["frozen_now"] == calls[0]["frozen_now"]


def test_saturated_first_hop_keeps_one_unique_second_hop():
    from deltarag.engine.multihop import _merge_hops

    a = _hit(_chunk("first", "Anchor", "First"))
    b = _hit(_chunk("second", "Other", "Second"))
    c = _hit(_chunk("bridge", "New evidence", "Bridge"), 0.2)
    assert [h.chunk.chunk_id for h in _merge_hops([a, b], [a, c], 2)] == ["first", "bridge"]
    assert [h.chunk.chunk_id for h in _merge_hops([a, b], [a], 2)] == ["first", "second"]


async def test_structural_hop_respects_scope_time_and_budget(tmp_path: Path):
    svc = DeltaRAGService(_cfg(tmp_path))
    await svc.start()
    valid = datetime(2024, 6, 1, tzinfo=UTC)
    source = """# Policy

## 第 1 节

ORCHID_SCOPE 的适用边界见下文。参见第 2 节。本补充条款正式修订《Side Policy》结算周期。

## 第 2 节

SECTION_TWO_TOKEN 允许例外结算。

EXTRA_SECTION_TOKEN 只在预算足够时出现。
"""
    side = """# Side Policy

SIDE_POLICY_TOKEN 是被引用的结算附表。
"""
    future_source = """# Policy

## 第 1 节

ORCHID_SCOPE 的适用边界见下文。参见第 2 节。本补充条款正式修订《Side Policy》结算周期。

## 第 2 节

FUTURE_SECTION_TOKEN 尚未生效。

EXTRA_SECTION_TOKEN 只在预算足够时出现。
"""
    try:
        first = await svc.upsert_text(
            collection_name="policies",
            external_id="docs/policy.md",
            title="Policy",
            text_content=source,
            valid_from=valid,
        )
        assert any(ref.ref_type == "internal_section" and ref.target_section_path for ref in first.cross_refs)
        assert any(ref.ref_type == "amendment" and "Side Policy" in ref.target_ref_text for ref in first.cross_refs)
        await svc.upsert_text(
            collection_name="policies",
            external_id="docs/side.md",
            title="Side Policy",
            text_content=side,
            valid_from=valid,
        )
        await svc.upsert_text(
            collection_name="policies",
            external_id="docs/future.md",
            title="Future Policy",
            text_content="# Future Policy\n\nFUTURE_LEAK_TOKEN 在冻结日之后才生效。\n",
            valid_from=datetime(2099, 1, 1, tzinfo=UTC),
        )
        staged = await svc.upsert_text(
            collection_name="policies",
            external_id="docs/policy.md",
            title="Policy",
            text_content=future_source,
            valid_from=datetime(2099, 1, 1, tzinfo=UTC),
        )
        assert staged.staged is True

        embedder = svc.retrieval.embedder
        original = embedder.embed_query
        counted = {"n": 0}

        async def _count(query):
            counted["n"] += 1
            return await original(query)

        embedder.embed_query = _count
        frozen = datetime(2027, 1, 1, tzinfo=UTC)
        scoped = await svc.search(
            collection_name="policies",
            query="ORCHID_SCOPE",
            lineage_ids=[first.lineage_id],
            latency_mode="fast",
            top_k=1,
            structural_hop=True,
            max_hop2_chunks=4,
            frozen_now=frozen,
        )
        assert counted["n"] == 1
        assert scoped.snapshot_valid_time == frozen
        assert scoped.snapshot_tx_time == frozen
        blob = "\n".join(hit.chunk.text_content for hit in scoped.hits)
        assert "SECTION_TWO_TOKEN" in blob
        assert "EXTRA_SECTION_TOKEN" in blob
        assert "FUTURE_SECTION_TOKEN" not in blob
        assert "FUTURE_LEAK_TOKEN" not in blob
        assert "SIDE_POLICY_TOKEN" not in blob
        hop2 = [hit for hit in scoped.hits if hit.hop_index == 2]
        assert len(hop2) >= 2
        assert all(hit.expanded_from_chunk_id for hit in hop2)
        assert all(hit.chunk.lineage_id == first.lineage_id for hit in scoped.hits)

        capped = await svc.search(
            collection_name="policies",
            query="ORCHID_SCOPE",
            latency_mode="fast",
            top_k=1,
            structural_hop=True,
            max_hop2_chunks=1,
            frozen_now=frozen,
        )
        assert len([hit for hit in capped.hits if hit.hop_index == 2]) == 1

        plain = await svc.search(
            collection_name="policies",
            query="ORCHID_SCOPE",
            latency_mode="fast",
            top_k=4,
            frozen_now=frozen,
        )
        assert all(hit.hop_index == 1 for hit in plain.hits)

        before = await svc.search(
            collection_name="policies",
            query="ORCHID_SCOPE SECTION_TWO_TOKEN SIDE_POLICY_TOKEN FUTURE_LEAK_TOKEN",
            temporal_mode="point_in_time",
            at_time=valid - timedelta(days=1),
            at_tx_time=datetime(2020, 1, 1, tzinfo=UTC),
            structural_hop=True,
            frozen_now=frozen,
        )
        assert before.hits == []
        assert before.snapshot_valid_time == valid - timedelta(days=1)
        assert before.snapshot_tx_time == datetime(2020, 1, 1, tzinfo=UTC)
    finally:
        await svc.stop()


def test_hotpot_support_metrics_and_loader(tmp_path: Path):
    facts = [
        SupportFact("Alpha", "alpha invented the loom"),
        SupportFact("Beta", "beta funded the work"),
    ]
    one = score_support([_hit(_chunk("a", "alpha invented the loom", "Alpha"))], facts)
    assert one.all_supporting_recall == 0.0
    assert one.sentence_recall == 0.5
    assert one.doc_recall == 0.5
    both = score_support(
        [
            _hit(_chunk("a", "alpha invented the loom", "Alpha")),
            _hit(_chunk("b", "beta funded the work", "Beta")),
        ],
        facts,
    )
    assert both.all_supporting_recall == 1.0
    assert both.sentence_recall == 1.0
    assert both.doc_recall == 1.0
    em, f1 = answer_em_f1("the loom", "loom")
    assert em == 0.0
    assert f1 > 0.0

    path = tmp_path / "hotpot.json"
    path.write_text(
        """[{
            "id": "q1",
            "question": "who funded the loom",
            "answer": "beta",
            "supporting_facts": [["Alpha", 0], ["Beta", 1]],
            "context": [
                ["Alpha", ["alpha invented the loom"]],
                ["Beta", ["distractor sentence", "beta funded the work"]]
            ]
        }]""",
        encoding="utf-8",
    )
    loaded = load_hotpot_examples(path)
    assert loaded[0].facts[1].sentence == "beta funded the work"
    assert "distractor sentence" in loaded[0].documents["Beta"]


async def test_compare_retrievers_reports_call_budget(tmp_path: Path):
    facts_doc = {
        "Alpha": "alpha invented the loom",
        "Beta": "beta funded the work",
    }
    path = tmp_path / "slice.json"
    path.write_text(
        json.dumps(
            [{
                "question": "who funded the loom",
                "answer": "beta",
                "supporting_facts": [["Alpha", 0], ["Beta", 0]],
                "context": [[title, [text]] for title, text in facts_doc.items()],
            }]
        ),
        encoding="utf-8",
    )
    example = load_hotpot_examples(path)[0]

    async def search_one(_example):
        hit = _hit(_chunk("a", facts_doc["Alpha"], "Alpha"))
        return [hit], 12.0, {"retrieval_calls": 1, "embed_calls": 1, "rerank_calls": 0, "llm_calls": 0}

    async def search_two(_example):
        hits = [
            _hit(_chunk("a", facts_doc["Alpha"], "Alpha")),
            _hit(_chunk("b", facts_doc["Beta"], "Beta"), 0.5),
        ]
        hits[1].hop_index = 2
        return hits, 20.0, {"retrieval_calls": 2, "embed_calls": 2, "rerank_calls": 0, "llm_calls": 0}

    async def answer(_question, hits):
        return hits[-1].chunk.doc_title

    single, two = await compare_retrievers([example], search_one, search_two, answer_fn=answer)
    assert single.scores.all_supporting_recall == 0.0
    assert two.scores.all_supporting_recall == 1.0
    assert single.retrieval_calls == 1
    assert two.retrieval_calls == 2
    assert two.embed_calls == 2
    assert two.llm_calls == 0
    assert single.answer_em == 0.0
    assert two.answer_em == 1.0
    assert two.answer_f1 == 1.0


async def test_frozen_latest_ignores_a_revision_committed_after_snapshot(tmp_path):
    svc = DeltaRAGService(_cfg(tmp_path))
    await svc.start()
    try:
        async def commit(content):
            return await svc.upsert_text(
                collection_name="default", external_id="audit.md", text_content=content
            )

        await commit("# Revision\n\nThe original audit limit is 219 requests. It applies to each counterparty across the reporting window.")
        frozen = datetime.now(UTC)
        await commit("# Revision\n\nThe replacement audit limit is 942 requests. This policy supersedes the earlier audit limits for each counterparty.")
        results = await svc.search(
            collection_name="default", query="audit limit", frozen_now=frozen, latency_mode="fast"
        )
        assert results.hits
        assert any("219" in hit.chunk.text_content for hit in results.hits)
        assert all("942" not in hit.chunk.text_content for hit in results.hits)
    finally:
        await svc.stop()
