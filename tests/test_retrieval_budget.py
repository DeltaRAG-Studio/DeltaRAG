from __future__ import annotations

import asyncio

import pytest

from deltarag import retrieval_budget
from deltarag.retrieval_budget import QueryBudgetError, SearchBusyError, check_query
from deltarag.storage.tenant_context import tenant_scope


def test_query_budget_keeps_short_cjk_and_empty_image_text():
    check_query("")
    check_query("查询可回查的历史版本")
    check_query(" ".join(["same"] * 600))
    with pytest.raises(QueryBudgetError, match="characters"):
        check_query("a" * (retrieval_budget.MAX_QUERY_CHARS + 1))
    with pytest.raises(QueryBudgetError, match="UTF-8 bytes"):
        check_query("😀" * (retrieval_budget.MAX_QUERY_BYTES // 4 + 1))
    with pytest.raises(QueryBudgetError, match="distinct lexical terms"):
        check_query(" ".join(f"token{i}" for i in range(retrieval_budget.MAX_QUERY_TERMS + 1)))


def test_postgres_counts_unicode_query_terms_and_deduplicates_index_clauses():
    assert retrieval_budget.postgres_lexical_query(" ".join(["Orchid"] * 600)) == '"Orchid"'
    assert retrieval_budget.postgres_lexical_query("AND OR OR") == '"AND" OR "OR"'
    terms = [
        chr(0x430 + i // 32) + chr(0x430 + i % 32)
        for i in range(retrieval_budget.MAX_QUERY_TERMS + 1)
    ]
    with pytest.raises(QueryBudgetError, match="distinct lexical terms"):
        check_query(" ".join(terms))


async def test_workspace_at_capacity_does_not_block_another_workspace(monkeypatch):
    monkeypatch.setattr(retrieval_budget, "_MAX_SEARCHES", 2)
    monkeypatch.setattr(retrieval_budget, "_MAX_SEARCHES_PER_WORKSPACE", 1)
    entered = asyncio.Event()
    release = asyncio.Event()

    @retrieval_budget.limit_searches
    async def search(hold: bool = False):
        if hold:
            entered.set()
            await release.wait()
        return "ok"

    with tenant_scope("workspace-a"):
        busy = asyncio.create_task(search(True))
        await asyncio.wait_for(entered.wait(), timeout=1)
        with pytest.raises(SearchBusyError):
            await search()
    with tenant_scope("workspace-b"):
        assert await search() == "ok"
    release.set()
    assert await busy == "ok"
    with tenant_scope("workspace-a"):
        assert await search() == "ok"


async def test_disconnected_search_keeps_scan_slot_until_work_finishes(monkeypatch):
    monkeypatch.setattr(retrieval_budget, "SCAN_WORKERS", 1)
    first_started = asyncio.Event()
    finished = asyncio.Event()
    second_started = asyncio.Event()

    @retrieval_budget.bounded_scan
    async def scan(first: bool):
        if first:
            first_started.set()
            await finished.wait()
        else:
            second_started.set()

    first = asyncio.create_task(scan(True))
    await asyncio.wait_for(first_started.wait(), timeout=1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    second = asyncio.create_task(scan(False))
    await asyncio.sleep(0)
    assert not second_started.is_set()
    finished.set()
    await asyncio.wait_for(second, timeout=1)
    assert second_started.is_set()
