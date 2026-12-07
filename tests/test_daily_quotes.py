import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from deltarag.config import DailyQuotesConfig, DeltaRAGConfig
from deltarag.engine.daily_quotes import DailyQuoteIndex
from deltarag.engine.service import DeltaRAGService
from deltarag.models import SearchHealth
from scripts.build_daily_quotes import build

CODE = "603986"
WEEK = "price:603986:2026-11-30"
DAY = date(2026, 12, 4)
PRICE_TEXT = "人民币未复权。\n2026-12-04 | 244.00 | 250.20 | 252.70 | 241.10 | 13000"
QUERY = "603986 在 2026-12-04 的收盘价是多少？"


def rows(path, items):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in items),
                    encoding="utf-8")
    return path


@pytest.fixture
def source(tmp_path: Path):
    companies = rows(tmp_path / "issuers.jsonl", [
        {"code": CODE, "name": "兆易创新", "exchange": "sh"},
        {"code": "920185", "name": "贝特瑞", "exchange": "bj"},
    ])
    bars = rows(tmp_path / "bars.jsonl", [
        {"code": CODE, "exchange": "sh", "date": DAY.isoformat(),
         "open": "244.00", "close": "250.20", "high": "252.70", "low": "241.10",
         "volume_lots": "13000", "volume_shares": None,
         "adjustment": "none", "source": "测试来源", "source_url": "https://example.com/daily"},
    ])
    db = tmp_path / "daily.sqlite"
    assert build(companies, [bars], db, date(2026, 12, 7)) == (1, 1)
    return companies, bars, db


def test_parser_scope_and_asof(source):
    *_, db = source
    index = DailyQuoteIndex(db)
    m = index.intent(QUERY)
    assert m and (m.code, m.day, m.field, m.rag_query) == (CODE, DAY, "close", "")
    assert index.get(m).requested_value == "250.20"
    assert index.intent("兆易创新12月4日的行情").field == "all"
    assert index.intent("兆易创新和贝特瑞12月4日收盘价") is None
    assert index.intent("兆易创新昨天收盘价") is None
    assert index.intent("兆易创新2026年11月31日收盘价") is None
    assert index.intent("兆易创新12月3日和12月4日的收盘价") is None
    assert index.intent("601986 在 2026-12-04 的收盘价是多少") is None
    assert index.intent("兆易创新 2026-12-04 有什么新闻") is None
    assert index.intent("兆易创新12月7日已买回的股份如何处理，涉及多少股？") is None
    assert index.intent("兆易创新12月4日总共成交了多少股").field == "volume_shares"
    for q in ("兆易创新12月7日收盘价", "兆易创新12月8日收盘价", "兆易创新12月4日成交量多少股"):
        assert index.get(index.intent(q)) is None
    m = index.intent("给出兆易创新三季报的营业总收入，以及12月4日的收盘价")
    assert m and m.rag_query == "给出兆易创新三季报的营业总收入"
    assert m.code == CODE and m.day == DAY


def test_append_is_atomic_and_rejects_overlaps(source, tmp_path):
    companies, bars, seed = source
    with pytest.raises(sqlite3.IntegrityError):
        build(companies, [bars], tmp_path / "bad.sqlite", date(2026, 12, 7), seed=seed)
    assert not (tmp_path / "bad.sqlite").exists()
    added = json.loads(bars.read_text(encoding="utf-8"))
    added["date"] = "2024-11-20"
    path = rows(tmp_path / "older.jsonl", [added])
    new_db = tmp_path / "success.sqlite"
    assert build(companies, [path], new_db, date(2026, 12, 7), bucket="quarter", seed=seed) == (1, 2)
    index = DailyQuoteIndex(new_db)
    assert index.get(index.intent("603986 2024-11-20 收盘价")).document_id == "price:603986:2024Q4"
    assert index.get(index.intent(QUERY)).document_id == WEEK
    assert DailyQuoteIndex(seed).get(index.intent("603986 2024-11-20 收盘价")) is None


@pytest.mark.asyncio
async def test_actual_single_and_federated_routes(source, tmp_path):
    *_, db = source
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "deltarag.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.models.llm.provider = "none"
    cfg.daily_quotes = DailyQuotesConfig(tenant_id="default", collection="market", database=str(db))
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        price_receipt = await svc.upsert_text(collection_name="market", external_id=WEEK,
                                             title="兆易创新日线股价", text_content=PRICE_TEXT)
        report = await svc.upsert_text(collection_name="market", external_id="report:giga:q3",
                                       title="兆易创新三季报", text_content="兆易创新三季报营业总收入。")
        await svc.upsert_text(collection_name="market", external_id="news:giga",
                              title="兆易创新回购", text_content="兆易创新回购股份、公布实施进展。")
        await svc.upsert_text(collection_name="unbound", external_id=WEEK,
                              title="其他知识库日线", text_content=PRICE_TEXT)
        res = await svc.search(collection_name="market", query=QUERY)
        assert len(res.hits) == 1 and res.channels.daily_quote == 1 and not res.channels.lexical
        assert res.hits[0].chunk.lineage_id == price_receipt.lineage_id
        assert res.hits[0].daily_quote.requested_value == "250.20"
        assert "250.20" in res.hits[0].context_envelope
        assert "https://example.com/daily" in res.hits[0].context_envelope

        cfg.lab.routed_retrieval_default = True
        assert (await svc.search(collection_name="market", query=QUERY)).channels.daily_quote == 1
        cfg.lab.routed_retrieval_default = False

        day_off = await svc.search(collection_name="market", query="兆易创新12月6日收盘价")
        assert not day_off.hits and day_off.degradations[0].code == "daily_quote_not_found"

        q = "给出兆易创新三季报的营业总收入，以及12月4日的收盘价"
        res = await svc.search(collection_name="market", query=q, top_k=5)
        assert res.query == q and res.hits[0].daily_quote is not None
        assert report.external_id in {h.chunk.external_id for h in res.hits[1:]}
        assert not any(h.daily_quote for h in res.hits[1:])

        federated = SearchHealth()
        pairs, _, targets = await svc.search_multi(
            collection_names=["unbound", "market"], query=q, top_k=5, health=federated,
        )
        assert targets == ["unbound", "market"]
        assert pairs[0][0] == "market" and pairs[0][1].daily_quote is not None
        assert federated.channels.daily_quote == 1
        assert report.external_id in {h.chunk.external_id for _, h in pairs[1:]}

        public_paths = (
            await svc.search(collection_name="unbound", query=QUERY),
            await svc.search(collection_name="market", query=QUERY,
                             lineage_ids=[report.lineage_id]),
            await svc.search(collection_name="market", query=QUERY,
                             temporal_mode="point_in_time", at_time=datetime.now(UTC)),
            await svc.search(collection_name="market", query=QUERY, frozen_now=datetime.now(UTC)),
        )
        assert all(not any(h.daily_quote for h in response.hits) for response in public_paths)
        cfg.daily_quotes = cfg.daily_quotes.model_copy(update={"tenant_id": "another-tenant"})
        assert not any(h.daily_quote for h in (await svc.search(collection_name="market", query=QUERY)).hits)
        cfg.daily_quotes = cfg.daily_quotes.model_copy(update={"tenant_id": "default"})
        await svc.delete_document(collection_name="market", external_id=WEEK)
        removed = await svc.search(collection_name="market", query=QUERY)
        assert not removed.hits and removed.degradations[0].code == "daily_quote_document_unavailable"
    finally:
        await svc.stop()
