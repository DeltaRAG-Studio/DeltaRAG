from datetime import UTC, datetime
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from test_routed_retrieval import seed
from test_usage_api_interop import _make_service, _register_admin

from deltarag.config import LabConfig
from deltarag.interfaces.api import create_app
from deltarag.models import SearchHealth, SystemSettingsUpdateRequest
from deltarag.parsers.page_cost import page_decision
from deltarag.storage.index_maintenance import decision


@pytest_asyncio.fixture
async def svc(tmp_path):
    service = _make_service(tmp_path)
    await service.start()
    try:
        yield service
    finally:
        await service.stop()


async def enable(svc, **flags):
    await svc.update_settings(SystemSettingsUpdateRequest(lab=LabConfig(**flags)))


@pytest.mark.asyncio
async def test_scoped_federation_and_ambiguity(svc, monkeypatch):
    await enable(
        svc,
        exact_identifier_retrieval=True,
        exact_query_bypass=True,
        adaptive_reranking=True,
        search_model_cache=True,
        snapshot_citation_binding=True,
    )
    one = await svc.upsert_text(
        collection_name="default",
        external_id="doc.md",
        text_content="# AB-1\n\nfirst record",
        source_format="md",
    )
    await svc.upsert_text(
        collection_name="other",
        external_id="doc.md",
        text_content="# AB-1\n\nsecond record",
        source_format="md",
    )
    embed = AsyncMock(wraps=svc.embedder.embed_query)
    monkeypatch.setattr(svc.embedder, "embed_query", embed)
    health = SearchHealth()
    query = {
        "query": "AB-1",
        "top_k": 1,
        "collection_names": ["default", "other"],
        "health": health,
    }
    pairs, _, _ = await svc.search_multi(**query, lineage_ids=[one.lineage_id])
    assert pairs[0][1].chunk.text_content == "first record"
    assert health.result_status == "ok"
    embed.assert_not_awaited()
    for _ in range(2):
        pairs, _, _ = await svc.search_multi(**query, lineage_ids=["doc.md"])
        assert pairs
    assert embed.await_count == 1


@pytest.mark.asyncio
async def test_intent_from_chat_and_json(svc, monkeypatch):
    doc = await seed(svc)
    await enable(svc, intent_routing_default=True, adaptive_outline_rerank=True)
    from deltarag.engine import outline_rerank

    model = AsyncMock(wraps=outline_rerank.rerank_outline)
    monkeypatch.setattr(outline_rerank, "rerank_outline", model)
    pairs, _, _ = await svc.search_multi(
        collection_names=["default"], lineage_ids=["guide.md"], query="Show me Section 2."
    )
    assert pairs[0][1].chunk.section_path.endswith("2 Keys")
    model.assert_not_awaited()
    await svc.search_multi(
        collection_names=["default"],
        lineage_ids=["guide.md"],
        query="How often does Section 2 require key rotation?",
    )
    model.assert_awaited_once()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(svc)), base_url="http://test"
    ) as client:
        await _register_admin(client)
        req = {
            "query": "Show me Section 2.",
            "intent_routing": True,
            "merge_evidence": True,
            "lineage_id": doc.lineage_id,
        }
        result = await client.post("/api/v1/collections/default/retrieve", json=req)
        assert result.status_code == 200, result.text
        assert result.json()["search"]["hits"][0]["chunk"]["section_path"].endswith("2 Keys")
        for options, expected in [({}, "potas"), ({"fusion_mode": "rrf"}, "rrf")]:
            resp = await client.post(
                "/api/v1/collections/default/search", json={"query": "orchid", **options}
            )
            assert resp.json()["fusion_mode"] == expected
        assert (await client.get("/api/v1/system/index-maintenance")).json()[
            "action"
        ] == "unsupported"


@pytest.mark.asyncio
async def test_definitions_follow_historical_clocks(svc):
    await enable(svc, term_dependencies=True)

    async def write(days):
        return await svc.upsert_text(
            collection_name="default",
            external_id="terms.md",
            source_format="md",
            text_content=f"# Definitions\n\nWorking Day (WD) means {days}.\n\n# Payment\n\nInvoices due within five WD.",
        )

    first = await write("Monday to Friday")
    clock = datetime.now(UTC)
    second = await write("Monday to Saturday")
    assert second.summary.term_refresh.get("WD")
    assert (
        await svc.storage.get_version(first.lineage_id, 2)
    ).diff_summary.term_refresh == second.summary.term_refresh
    for opts, day in [
        ({}, "Saturday"),
        ({"temporal_mode": "point_in_time", "at_time": clock, "at_tx_time": clock}, "Friday"),
    ]:
        hits, _, _ = await svc.search_multi(collection_names=["default"], query="Invoices", **opts)
        invoice = next(h for _, h in hits if "Invoices" in h.chunk.text_content)
        assert len(invoice.definitions) == 1
        assert day in invoice.definitions[0].definition


def test_cost_and_cooldown():
    assert page_decision(10, {i: i for i in range(10)}, (20, 1, 30))["strategy"] == "incremental"
    assert page_decision(10, {i: i + 1 for i in range(10)}, (20, 1, 30))["strategy"] == "full_parse"
    assert decision(200, 100, 0.25, 0, 7200, 3600) == "due"
    assert decision(200, 100, 0.25, 7100, 7200, 3600) == "cooldown"
    assert decision(200, 5, 0.25, 0, 7200, 3600) == "below_threshold"


@pytest.mark.asyncio
async def test_pdf_cost_policy_uses_actual_parse_paths(svc, tmp_path):
    from test_mcp_and_pdf import _create_sample_pdf

    await enable(svc, cost_aware_ingest=True)
    for i in range(3):
        path = tmp_path / f"manual{i}.pdf"
        _create_sample_pdf(
            path,
            [
                "Long unchanged page for repeated parsing of a sample.",
                f"Revision {i} of the manual introduces a new feature.",
            ],
        )
        if i == 2:
            svc.diff_engine.page_costs = (1, 2, 1)
        doc = await svc.upsert_file(
            collection_name="default", external_id="manual.pdf", file_path=path, title="Manual"
        )
        if i:
            assert doc.summary.page_plan["strategy"] == ("incremental" if i == 1 else "full_parse")
            assert doc.summary.pages_skipped == (1 if i == 1 else 0)
    assert doc.summary.reuse_ratio > 0


@pytest.mark.asyncio
async def test_maintenance_unlock_and_concurrent_writes():
    import json
    from contextlib import asynccontextmanager

    from deltarag.storage.index_maintenance import maintain

    class Connection:
        def __init__(self):
            self.state = {}

        deleted = 120
        busy = False
        fail = True

        @asynccontextmanager
        async def transaction(self):
            yield

        async def execute(self, sql, args=()):
            cursor = AsyncMock()
            if "try_advisory" in sql:
                cursor.fetchone.return_value = {"acquired": not self.busy}
                self.busy = True
            elif "advisory_unlock" in sql:
                self.busy = False
            elif "SELECT value_json" in sql:
                cursor.fetchone.return_value = {"value_json": self.state}
            elif "sum(churn_deletes)" in sql:
                cursor.fetchone.return_value = {
                    "active": 200,
                    "expired": self.deleted,
                    "index_bytes": 1024,
                }
            elif "SELECT collection_id" in sql:
                cursor.fetchall.return_value = [
                    {"collection_id": "x", "churn_deletes": self.deleted}
                ]
            elif "INSERT INTO system_settings" in sql:
                self.state = json.loads(args[1])
            elif "REINDEX" in sql:
                self.deleted += 2
                if self.fail:
                    raise RuntimeError("interrupted")
            elif "UPDATE collections" in sql:
                self.deleted -= args[0]
            else:
                raise AssertionError(sql)
            return cursor

    conn = Connection()
    assert (await maintain(conn, inspect=True))["action"] == "due"
    with pytest.raises(RuntimeError):
        await maintain(conn)
    assert conn.deleted == 122 and not conn.busy
    assert conn.state["history"][0]["action"] == "failed"
    conn.fail = False
    assert (await maintain(conn))["action"] == "cooldown"
    await maintain(conn, manual=True)
    assert conn.deleted == 4 and not conn.busy
    assert conn.state["history"][0]["action"] == "completed"
    conn.busy = True
    assert (await maintain(conn, manual=True))["action"] == "busy"


@pytest.mark.asyncio
async def test_outline_never_accepts_unsent_ids(svc, monkeypatch):
    import json

    from deltarag.engine import outline_rerank
    from deltarag.models import ParsedUnit, RoutedSearchRequest, TocNode
    from deltarag.parsers.base import ParseResult

    nodes = ["Intro", "Storage", "Reviews"]
    doc = await svc.upsert_parsed(
        collection_name="default",
        external_id="outline.pdf",
        title="Outline",
        parsed=ParseResult(
            units=[
                ParsedUnit(
                    modality="text",
                    section_path=n,
                    page_num=i,
                    text_content=n + " policy",
                    exact_hash=n,
                )
                for i, n in enumerate(nodes, 1)
            ],
            toc_tree=[
                TocNode(
                    node_id=n,
                    title=n,
                    section_path=n,
                    level=1,
                    page_num=i,
                    node_hash=n,
                    chunk_count=1,
                )
                for i, n in enumerate(nodes, 1)
            ],
            pages_total=3,
            source_format="pdf",
        ),
    )

    async def choose(service, tenant, content):
        sent = json.loads(content)["nodes"]
        assert len(sent) == 1
        omitted = next(i for i in ["1", "2", "3"] if i != sent[0]["node_id"])
        return json.dumps({"nodes": [{"node_id": omitted}]})

    monkeypatch.setattr(outline_rerank, "MAX_NODES", 1)
    monkeypatch.setattr(outline_rerank, "_select_nodes", choose)
    result = await svc.routed_search(
        collection_name="default",
        request=RoutedSearchRequest(
            query="Storage", lineage_id=doc.lineage_id, outline_rerank=True
        ),
    )
    assert result.outline_rerank.status == "failed"
    assert result.search.hits


@pytest.mark.asyncio
async def test_multi_keeps_global_embedding_and_uses_majority_branch(svc, monkeypatch):
    await enable(svc, intent_routing_default=True, adaptive_outline_rerank=True)
    await seed(svc)
    await svc.ensure_collection("other")
    embed = AsyncMock(wraps=svc.embedder.embed_query)
    monkeypatch.setattr(svc.embedder, "embed_query", embed)
    pairs, _, targets = await svc.search_multi(
        collection_names=["default", "other"], query="Show me Section 2."
    )
    assert targets == ["default", "other"]
    assert pairs[0][1].chunk.section_path.endswith("2 Keys")
    assert len({h.chunk.chunk_id for _, h in pairs}) == len(pairs)
    embed.assert_awaited_once()


@pytest.mark.asyncio
async def test_default_cache_counts_and_explicit_disable(svc, monkeypatch):
    await seed(svc)
    embed = AsyncMock(wraps=svc.embedder.embed_query)
    monkeypatch.setattr(svc.embedder, "embed_query", embed)
    await svc.search(collection_name="default", query="orchid")
    await svc.search_multi(collection_names=["default"], query="orchid")
    assert embed.await_count == 1
    await enable(svc, search_model_cache=False)
    for _ in range(2):
        await svc.search_multi(collection_names=["default"], query="orchid")
    assert embed.await_count == 3


@pytest.mark.asyncio
async def test_refinement_preserves_other_collection_and_ties(svc):
    from deltarag.engine.runtime_policy import refine_federated

    await seed(svc)
    await svc.upsert_text(
        collection_name="other", external_id="small.md", text_content="Independent orchard"
    )
    base = await svc.search(collection_name="default", query="access", top_k=3)
    other = await svc.search(collection_name="other", query="orchard", top_k=1)
    assert len(base.hits) >= 2 and other.hits
    minority = ("other", other.hits[0])
    pairs = [("default", base.hits[0]), minority, ("default", base.hits[1])]
    cols = {col.name: col for col in await svc.list_collections()}
    await enable(svc, intent_routing_default=True)
    now = datetime.now(UTC)

    async def refine(items):
        return await refine_federated(
            svc, items, cols, "Show me Section 2.", "latest", "fast", "potas", now, now
        )

    assert await refine(pairs[:2]) == pairs[:2]
    result = await refine(list(pairs))
    assert result[1] == minority
    assert result[0][1].chunk.section_path.endswith("2 Keys")


def test_paired_ledger():
    import hashlib
    from pathlib import Path

    folder = Path(__file__).resolve().parents[1] / "benchmarks/evidence/exp10-runtime"
    for mode, provider, digest in [
        ("expanded", "dashscope", "b5183407b1"),
        ("expanded", "jina", "d9fd35c074"),
        ("compact", "dashscope", "d399d2d2c8"),
        ("compact", "jina", "32e4217f11"),
    ]:
        name = f"{mode}-{provider}-{digest}.json"
        data = (folder / ("federated-" + name)).read_bytes()
        assert hashlib.sha256(data).hexdigest().startswith(digest)
        assert data == (folder / name).read_bytes()
