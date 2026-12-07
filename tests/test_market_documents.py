from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime

import pytest

from deltarag.config import DailyQuotesConfig, DeltaRAGConfig
from deltarag.engine.market_documents import MarketDocumentIndex
from deltarag.engine.service import DeltaRAGService
from deltarag.models import SearchHealth
from scripts.build_daily_quotes import build as build_quotes
from scripts.build_market_documents import build

CODE = "603986"
QUOTE = "price:603986:2026-11-30"
NEWS_ID = "news:company_event"
DIFF_DAY = "news:other_day"
REPORT = "report:603986:2026-09-30"
REPORT_TITLE = "兆易创新（603986）2026年第三季度报告"
TITLE = "兆易创新发布新产品"
BODY = "新一代控制器支持高精度位置反馈。\n\n它可用于协作机器人的旋转部件。"
DAY = "2026-12-04"
AS_OF = date(2026, 12, 7)
QUERY = "兆易创新在12月4日公布了什么新品？"


def put(path, items):
    path.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in items), encoding="utf-8")
    return path


@pytest.fixture
def index_files(tmp_path):
    companies = put(tmp_path / "companies.jsonl", [
        {"code": CODE, "name": "兆易创新", "exchange": "sh"},
        {"code": "688001", "name": "另一个企业", "exchange": "sh"},
    ])
    source = put(tmp_path / "docs.jsonl", [
        {"_id": NEWS_ID, "kind": "news", "title": TITLE, "published": DAY, "companies": [CODE],
         "source_url": "https://example.com/news", "text": TITLE},
        {"_id": DIFF_DAY, "kind": "news", "title": TITLE, "published": "2026-12-03", "companies": [CODE],
         "source_url": "https://example.com/other", "text": TITLE},
        {"_id": REPORT, "kind": "report", "title": REPORT_TITLE, "period": "2026-09-30", "companies": [CODE]},
    ])
    bodies = put(tmp_path / "bodies.jsonl", [
        {"_id": NEWS_ID, "status": "body", "source_url": "https://example.com/news",
         "resolved_url": "https://example.com/news", "published": DAY, "body": BODY,
         "body_sha256": hashlib.sha256(BODY.encode()).hexdigest()},
        {"_id": DIFF_DAY, "status": "body", "source_url": "https://example.com/other",
         "resolved_url": "https://example.com/other", "published": DAY, "body": "伪造日期", "body_sha256": "xxx"},
    ])
    catalog = tmp_path / "market.sqlite"
    assert build(companies, [source], catalog, AS_OF, [bodies]) == {"news": 2, "report": 1, "full_body": 1}
    bars = put(tmp_path / "bars.jsonl", [{
        "code": CODE, "exchange": "sh", "date": DAY, "open": "244.00", "close": "250.20",
        "high": "252.70", "low": "241.10", "adjustment": "none", "source": "测试",
        "source_url": "https://example.com/price",
    }])
    quotes = tmp_path / "quotes.sqlite"
    assert build_quotes(companies, [bars], quotes, AS_OF) == (1, 1)
    return quotes, catalog


def test_exact_publication_and_report_period(index_files):
    _, docs = index_files
    idx = MarketDocumentIndex(docs)
    assert [r.external_id for r in idx.candidates(QUERY)] == [NEWS_ID]
    assert [r.external_id for r in idx.candidates("兆易创新2026年前三季度累计营业总收入")] == [REPORT]
    assert {r.external_id for r in idx.candidates("12月初兆易创新的新闻")} == {NEWS_ID, DIFF_DAY}
    assert [r.body for r in idx.candidates("兆易创新在2026-12-03有哪些公司新闻")] == [None]
    assert not idx.candidates("兆易创新和另一个企业12月4日有哪些新闻")
    assert not idx.candidates("兆易创新在2026-12-04股价")
    assert not idx.candidates("兆易创新在2026-12-08有哪些公司新闻")


@pytest.mark.asyncio
async def test_market_search_cross_source_and_rollback(index_files, tmp_path):
    quotes, catalog = index_files
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "rag.sqlite")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.models.llm.provider = "none"
    cfg.daily_quotes = DailyQuotesConfig(database=str(quotes), document_index=str(catalog),
                                         tenant_id="default", collection="ashare")
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        docs = [
            (NEWS_ID, TITLE, "一则关于兆易创新发布新产品的报道。"),
            (DIFF_DAY, TITLE, "昨天关于兆易创新发布新产品的报道。"),
            (REPORT, REPORT_TITLE, "兆易创新前三季度营业总收入增长。"),
            (QUOTE, "兆易创新日线行情", "2026-12-04 | 244.00 | 250.20 | 252.70 | 241.10"),
        ]
        for ext, title, text in docs:
            await svc.upsert_text(collection_name="ashare", external_id=ext, title=title, text_content=text)
        await svc.upsert_text(collection_name="other", external_id=NEWS_ID, title=TITLE, text_content=TITLE)
        before = await svc.search(collection_name="ashare", query=QUERY)
        assert [h.chunk.external_id for h in before.hits] == [NEWS_ID]
        assert before.channels.market_documents == 1
        assert before.hits[0].market_document.full_body_available
        assert "协作机器人" in before.hits[0].chunk.text_content
        assert before.hits[0].market_document.source_url == "https://example.com/news"
        mixed = QUERY + " 另请给出12月4日收盘价。"
        result = await svc.search(collection_name="ashare", query=mixed)
        assert result.hits[0].daily_quote.requested_value == "250.20"
        assert result.hits[1].market_document.full_body_available
        assert result.hits[1].chunk.external_id == NEWS_ID
        found, _, _ = await svc.search_multi(collection_names=["ashare", "other"], query=mixed, health=SearchHealth())
        assert found[0][1].daily_quote
        assert found[1][1].market_document
        assert any(name == "other" for name, _ in found)
        for collection, options in [("other", {}), ("ashare", {"at_time": datetime.now(UTC)}),
                                    ("ashare", {"lineage_ids": [before.hits[0].chunk.lineage_id]})]:
            reply = await svc.search(collection_name=collection, query=QUERY, **options)
            assert reply.channels.market_documents == 0
        cfg.daily_quotes = cfg.daily_quotes.model_copy(update={"document_index": None})
        svc.load_daily_quotes()
        rollback = await svc.search(collection_name="ashare", query=mixed)
        assert rollback.channels.market_documents == 0 and rollback.channels.daily_quote == 1
        assert all(not h.market_document for h in rollback.hits)
        cfg.daily_quotes = cfg.daily_quotes.model_copy(update={"document_index": str(catalog)})
        svc.load_daily_quotes()
        await svc.upsert_text(collection_name="ashare", external_id=NEWS_ID, title=TITLE, text_content="版本更新。")
        newer = await svc.search(collection_name="ashare", query=QUERY)
        assert newer.channels.market_documents == 0
    finally:
        await svc.stop()
