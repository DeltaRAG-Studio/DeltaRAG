import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deltarag.config import DeltaRAGConfig
from deltarag.engine.chat_engine import execute_mcp_tool
from deltarag.engine.evidence_gap import evidence_gaps
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces import mcp_server


def hit(text, visual=False):
    return SimpleNamespace(
        chunk=SimpleNamespace(
            text_content=text,
            modality="text",
            needs_visual_verification=visual,
        )
    )


def test_references_and_excerpt_boundaries():
    query = "Compare article 12.4(2) and section 15"
    rows = [hit("Article 112.4(2), section 15.1. See article 12.4(2) and section 15.")]
    assert evidence_gaps(query, rows, limit=30) == ["12.4(2)", "15"]
    assert evidence_gaps(query, rows) == []
    assert evidence_gaps(query, []) == []
    assert evidence_gaps(query, [hit("Figure", True)]) == []


def test_lexical_warning_is_not_a_completeness_check():
    query = "Which policy specifies maximum storage duration?"
    assert evidence_gaps(query, [hit("General policy")]) == []
    assert evidence_gaps(query, [hit("(a) General policy")]) == ["maximum storage duration"]
    assert evidence_gaps('Find "annual revenue"', [hit("Annual costs")]) == ["annual revenue"]
    assert evidence_gaps("Find “annual revenue”", [hit("Annual\nRevenue")]) == []
    assert evidence_gaps('Find "annual revenue"', [hit("Annual"), hit("Revenue")]) == [
        "annual revenue"
    ]
    assert evidence_gaps(query, [hit("Maximum storage duration is unknown.")]) == []
    assert evidence_gaps("Compare cold storage duration and cost", [hit("Cost")]) == []
    assert evidence_gaps("文档存储期限", [hit("其他")]) == []


@pytest.mark.asyncio
async def test_historical_warning_preserves_candidates_across_tools(tmp_path, monkeypatch):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "test.db")
    cfg.storage.cas_dir = str(tmp_path / "cas")
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        await svc.upsert_text(
            collection_name="default",
            external_id="storage.md",
            text_content="Storage policy under section 171.",
        )
        query = "Which storage policy refers to section 17?"
        now = datetime.now(UTC)
        opts = {
            "collection_name": "default",
            "query": query,
            "temporal_mode": "point_in_time",
            "at_time": now,
        }
        baseline = await svc.search(**opts)
        assert baseline.hits and not baseline.evidence_gaps
        cfg.lab.historical_evidence_warnings = True
        result = await svc.search(**opts)
        assert result.evidence_gaps == ["17"]
        assert result.hits == baseline.hits
        assert not (await svc.search(collection_name="default", query=query)).evidence_gaps
        args = {"query": query, "at_time": now.isoformat()}
        chat = await execute_mcp_tool(
            svc, collection_name="default", tool_name="time_travel_search", arguments=args
        )
        assert chat["hits"] and chat["evidence_gaps"] == ["17"]
        monkeypatch.setattr(mcp_server, "_get_service", AsyncMock(return_value=svc))
        monkeypatch.setattr(mcp_server, "authorize_mcp_tool", AsyncMock())
        for cols in (None, ["default"]):
            payload = json.loads(await mcp_server.time_travel_search(**args, collections=cols))
            assert payload["results"] and payload["evidence_gaps"] == ["17"]
    finally:
        await svc.stop()
