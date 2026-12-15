"""Explicit section references should not jump to a same-numbered local decoy."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import test_storage_contract

from deltarag.engine.historical_refs import NamedSection
from deltarag.engine.section_renumbering import MAX_FACTS, SectionHistory, named_section_chunks
from deltarag.models import ChunkRecord
from deltarag.parsers.docling_parser import extract_zero_llm_cross_refs

storage_service = test_storage_contract.service


@pytest.mark.parametrize(
    "citation, expected",
    [
        ("See Section 1.", "Section 1"),
        ("See Section 1 for details.", "Section 1"),
        ("See Section 111(1)(a).", "Section 111(1)(a)"),
        ("参见第十二条。", "第十二条"),
        ("参见第 3.2 节。", "3.2 Keys"),
        ("See Section 3.2.", "3.2 Keys"),
        ("See Section 11.", ""),
        ("See Section 2 for details.", ""),
    ],
)
def test_only_unique_complete_heading_matches(citation, expected):
    paths = [
        "Section 12",
        "Section 1",
        "Section 111(1)(b)",
        "Section 111(1)(a)",
        "第十二条",
        "3.2 Keys",
        "A > Section 2",
        "B > Section 2",
    ]
    for order in (paths, paths[::-1]):
        refs = extract_zero_llm_cross_refs("src", citation, order)
        assert [ref.target_section_path for ref in refs] == [expected]


@pytest.mark.parametrize(
    "citation",
    [
        "See Section 12 of Birch Policy for the retention period.",
        "See Section 111(1)(a) of Birch Policy.",
        "参见《白桦办法》第十二条。",
    ],
)
def test_named_references_never_create_local_edges(citation):
    paths = ["Section 12", "Section 111(1)(a)", "第十二条"]
    assert not extract_zero_llm_cross_refs("src", citation, paths)


async def test_named_hop_uses_both_clocks_and_never_falls_back(storage_service):
    svc = storage_service
    start = datetime.now(UTC) - timedelta(days=90)
    change = start + timedelta(days=30)

    async def add(key, body, valid=start, collection="default"):
        return await svc.upsert_text(
            collection_name=collection,
            external_id=key,
            text_content=body,
            valid_from=valid,
        )

    source = await add(
        "a",
        "# Alpha Manual\n\nORCHID_KEY: See Section 12 of Birch Policy for details."
        "\n\n## Section 12\n\nLOCAL_DECOY",
    )
    target = "# Birch Policy\n\n## Section 120\n\nWRONG_PREFIX\n\n## Section 12\n\n"
    await add("outside", target + "OTHER_COLLECTION", collection="other")

    async def follow(valid=change, tx=None, scope=None):
        result = await svc.search(
            collection_name="default",
            query="ORCHID_KEY",
            top_k=1,
            latency_mode="fast",
            temporal_mode="point_in_time",
            at_time=valid,
            at_tx_time=tx,
            structural_hop=True,
            lineage_ids=scope,
        )
        first, *extra = result.hits
        assert first.chunk.external_id == "a"
        assert all(h.expanded_from_chunk_id == first.chunk.chunk_id for h in extra)
        return [(h.chunk.external_id, h.chunk.text_content) for h in extra]

    # Simulate an existing index that persisted the old, incorrect internal edge.
    if svc.cfg.storage.backend == "sqlite":
        chunks = await svc.storage.get_chunks_for_version(source.lineage_id, 1)
        entry = next(c for c in chunks if "ORCHID_KEY" in c.text_content)
        await svc.storage.conn.execute(
            """INSERT OR REPLACE INTO cross_ref_edges
               (edge_id, collection_id, lineage_id, version, source_chunk_id,
                target_ref_text, target_section_path, ref_type)
               VALUES ('legacy', ?, ?, 1, ?, 'Section 12', 'Alpha Manual > Section 12',
                       'internal_section')""",
            (entry.collection_id, source.lineage_id, entry.chunk_id),
        )
        await svc.storage.conn.commit()
    assert await follow() == []
    original = await add("b", target + "OLD")
    revised = await add("b", target + "NEW", change)
    assert await follow(start, revised.committed_at) == [("b", "OLD")]
    assert await follow(change, original.committed_at) == [("b", "OLD")]
    assert await follow(change, revised.committed_at) == [("b", "NEW")]
    assert await follow(scope=[source.lineage_id]) == []
    assert await follow(scope=["a", "b"]) == [("b", "NEW")]
    await add("duplicate", target + "AMBIGUOUS", change + timedelta(days=1))
    assert await follow(change + timedelta(days=1)) == []
    await add("b", "# Birch Policy\n\n## Section 15\n\nRENUMBERED", change)
    assert await follow(change) == []
    assert await follow(change, revised.committed_at) == [("b", "NEW")]
    await add("b", "# Other Title\n\n## Section 12\n\nRENAMED", change)
    assert await follow(change) == []
    assert await follow(start) == [("b", "OLD")]


async def test_named_chinese_and_internal_hops_share_budget(storage_service):
    svc = storage_service
    for key, body in [
        (
            "a",
            (
                "# 甲手册\n\nJADE_KEY 参见《白桦办法》第十二条。参见第十二条。"
                "\n\n## 第十二条\n\nLOCAL\n\n## 第十二条之二\n\nWRONG"
            ),
        ),
        ("b", "# 白桦办法\n\n## 第十二条\n\nTARGET"),
    ]:
        await svc.upsert_text(collection_name="default", external_id=key, text_content=body)
    for budget in (0, 1, 2):
        result = await svc.search(
            collection_name="default",
            query="JADE_KEY",
            top_k=1,
            latency_mode="fast",
            structural_hop=True,
            max_hop2_chunks=budget,
        )
        extra = [h.chunk.text_content for h in result.hits if h.hop_index == 2]
        assert len(extra) == budget
        assert set(extra) <= {"TARGET", "LOCAL"}
        if budget == 2:
            assert set(extra) == {"TARGET", "LOCAL"}


async def test_renumbered_target_tracks_visible_revision(storage_service):
    svc = storage_service
    start = datetime.now(UTC) - timedelta(days=90)
    change = start + timedelta(days=30)

    async def add(key, text, valid=start):
        return await svc.upsert_text(
            collection_name="default",
            external_id=key,
            text_content=text,
            valid_from=valid,
        )

    source = await add(
        "a",
        "# Alpha\n\nORCHID_KEY See Section 12 of Birch Policy.\n\n## Section 12\n\nLOCAL_DECOY",
    )
    old = await add("b", "# Birch Policy\n\n## Section 12\n\n30 days.")
    revised = await add(
        "b",
        "# Birch Policy\n\n## Section 15\n\n45 days. Formerly Section 12.",
        change,
    )
    future = await add(
        "b",
        "# Birch Policy\n\n## Section 18\n\n99 days. Formerly Section 12.",
        start + timedelta(days=365),
    )

    async def follow(valid, tx, **options):
        result = await svc.search(
            collection_name="default",
            query="ORCHID_KEY",
            top_k=1,
            latency_mode="fast",
            temporal_mode="point_in_time",
            at_time=valid,
            at_tx_time=tx,
            structural_hop=True,
            **options,
        )
        first, *extra = result.hits
        assert first.chunk.external_id == "a"
        for hit in extra:
            assert hit.hop_index == 2 and hit.expanded_from_chunk_id == first.chunk.chunk_id
            assert hit.chunk.lineage_id == old.lineage_id
        return [(h.chunk.version, h.chunk.section_path, h.chunk.text_content) for h in extra]

    before = [(1, "Birch Policy > Section 12", "30 days.")]
    after = [(2, "Birch Policy > Section 15", "45 days. Formerly Section 12.")]
    assert await follow(start, revised.committed_at) == before
    assert await follow(change, old.committed_at) == before
    assert await follow(change, revised.committed_at, max_hop2_chunks=1) == after
    assert await follow(change, future.committed_at) == after
    assert await follow(change, future.committed_at, lineage_ids=[source.lineage_id]) == []
    assert await follow(change, future.committed_at, max_hop2_chunks=0) == []
    # Removing the statement in a later correction must revoke the link, not cache it.
    corrected = await add("b", "# Birch Policy\n\n## Section 15\n\n45 days.", change)
    assert await follow(change, corrected.committed_at) == []
    assert await follow(change, revised.committed_at) == after


async def test_explicit_renumbering_requires_unique_evidence(storage_service):
    svc = storage_service
    for key, body in [
        ("a", "# Manual\n\nJADE_KEY 参见《白桦办法》第十二条。\n\n## 第十二条\n\nDECOY"),
        ("b", "# 白桦办法\n\n## 第十五条（原第十二条）\n\n存档四十五天。"),
    ]:
        await svc.upsert_text(collection_name="default", external_id=key, text_content=body)

    async def follow():
        result = await svc.search(
            collection_name="default",
            query="JADE_KEY",
            top_k=1,
            latency_mode="fast",
            structural_hop=True,
        )
        return [h.chunk.text_content for h in result.hits if h.hop_index == 2]

    assert await follow() == ["存档四十五天。"]
    for body, expected in [
        (
            "## 第十五条\n\n原第十二条改为第十五条。存档四十五天。",
            ["原第十二条改为第十五条。存档四十五天。"],
        ),
        ("## 第十五条\n\n原第十二条规定应存档。", []),
        ("## 第十五条\n\n原第十二条。\n\n## 第十六条\n\n原第十二条。", []),
        ("## 第十五条\n\n原第十二条。\n\n## 第十二条\n\n原号仍在。", ["原号仍在。"]),
    ]:
        await svc.upsert_text(
            collection_name="default",
            external_id="b",
            text_content="# 白桦办法\n\n" + body,
        )
        assert await follow() == expected


def _fact(path, text, index=0):
    return ChunkRecord(
        chunk_id=str(index),
        collection_id="c",
        lineage_id="b",
        anchor_id="anchor",
        version=2,
        modality="text",
        exact_hash="hash",
        valid_from=datetime(2025, 6, 1, tzinfo=UTC),
        section_path=path,
        text_content=text,
    )


@pytest.mark.parametrize(
    "token, leaf, text, expected",
    [
        ("Section 12", "Section 15", "Section 12 was renumbered as Section 15.", True),
        ("Section 12", "Section 15 (formerly Section 12)", "Retention.", True),
        ("Section 111(1)(a)", "Section 115(1)(a)", "Formerly Section 111(1)(a).", True),
        ("Section 111(1)(a)", "Section 115(1)(a)", "Formerly Section 111(1)(b).", False),
        ("Section 12", "Section 15", "Formerly Section 12.1.", False),
        ("Section 12", "Section 15", "Not formerly Section 12.", False),
        ("Section 12", "Section 15", "Formerly Section 12 of Other Policy.", False),
        ("Section 12", "Section 15", "Section 12 was renumbered as Section 16.", False),
        ("Section 12", "Section 15", "Formerly Section 12. Formerly Section 13.", False),
        ("Section 12", "Section 15(a)", "Formerly Section 12.", False),
        ("Section 12", "Article 15", "Formerly Section 12.", False),
        ("第十二条", "第十五条", "原第十二条第（二）款。", False),
        ("第十二条", "第十五条（原第十三条）", "原第十二条。", False),
    ],
)
def test_renumbering_declarations(token, leaf, text, expected):
    path = "Handbook > " + leaf
    target = NamedSection("b", "Handbook", token, [path])
    assert bool(named_section_chunks(target, [_fact(path, text)])) is expected


def test_only_missing_numbers_can_follow_a_unique_visible_note():
    path = "Handbook > Section 15"
    target = NamedSection("b", "Handbook", "Section 12", [path])
    body = _fact(path, "Long preamble.")
    evidence = _fact(path, "Formerly Section 12.", 1)
    assert named_section_chunks(target, [body, evidence]) == [evidence, body]
    unrelated = evidence.model_copy(update={"lineage_id": "other"})
    assert not named_section_chunks(target, [body, unrelated])
    for extra in [
        ["Section 12"],  # Original heading with no visible chunk
        ["A > Section 12", "B > Section 12"],
        ["B > Section 15"],
    ]:
        assert not named_section_chunks(target._replace(paths=[path, *extra]), [evidence])
    assert not named_section_chunks(
        target, [evidence.model_copy(update={"needs_visual_verification": True})]
    )


async def test_multiple_renumbers_are_bound_to_both_clocks(storage_service, monkeypatch):
    svc = storage_service
    start = datetime.now(UTC) - timedelta(days=90)
    day = timedelta(days=1)

    async def add(key, text, offset=0, end=None):
        return await svc.upsert_text(
            collection_name="default",
            external_id=key,
            text_content=text,
            valid_from=start + offset * day,
            valid_to=start + end * day if end is not None else None,
        )

    source = await add(
        "a", "# Alpha\n\nORCHID_KEY See Section 12 of Birch Policy.\n\n## Section 12\n\nLOCAL_DECOY"
    )
    await add("b", "# Birch Policy\n\n## Section 12\n\n30 days.")
    first = await add("b", "# Birch Policy\n\n## Section 15\n\n45 days. Formerly Section 12.", 10)
    second = await add("b", "# Birch Policy\n\n## Section 18\n\n60 days. Formerly Section 15.", 20)
    third = await add("b", "# Birch Policy\n\n## Section 21\n\n90 days. Formerly Section 18.", 30)
    staged = await add("b", "# Birch Policy\n\n## Section 24\n\nFuture. Formerly Section 21.", 120)

    async def follow(offset, known, budget=1, scope=None):
        result = await svc.search(
            collection_name="default",
            query="ORCHID_KEY",
            top_k=1,
            latency_mode="fast",
            temporal_mode="point_in_time",
            at_time=start + offset * day,
            at_tx_time=known.committed_at,
            structural_hop=True,
            max_hop2_chunks=budget,
            lineage_ids=scope,
        )
        entry, *extra = result.hits
        assert entry.chunk.lineage_id == source.lineage_id
        for hit in extra:
            assert hit.hop_index == 2 and hit.expanded_from_chunk_id == entry.chunk.chunk_id
            assert hit.chunk.lineage_id == first.lineage_id
        return [(h.chunk.version, h.chunk.section_path, h.chunk.text_content) for h in extra]

    old = [(2, "Birch Policy > Section 15", "45 days. Formerly Section 12.")]
    mid = [(3, "Birch Policy > Section 18", "60 days. Formerly Section 15.")]
    new = [(4, "Birch Policy > Section 21", "90 days. Formerly Section 18.")]
    assert await follow(9, staged) == [(1, "Birch Policy > Section 12", "30 days.")]
    assert await follow(10, staged) == old
    assert await follow(20, first) == old
    assert await follow(20, second) == mid
    with monkeypatch.context() as limited:
        limited.setattr("deltarag.engine.section_renumbering.MAX_HISTORY_READS", 1)
        assert await follow(20, second) == mid
        assert await follow(30, third) == []  # Never return a partial chain on exhaustion.
    assert await follow(30, third, budget=4) == new
    assert await follow(30, staged, budget=0) == []
    assert await follow(30, staged, scope=["a"]) == []
    assert await follow(30, staged, scope=["a", "b"]) == new

    # Backfill only the middle interval; latest version number is not business order.
    correction = await add("b", "# Birch Policy\n\n## Section 15\n\n45 days.", 10, 20)
    assert await follow(30, correction) == []
    assert await follow(30, third) == new
    restored = await add(
        "b", "# Birch Policy\n\n## Section 15\n\n47 days. Formerly Section 12.", 10, 20
    )
    assert await follow(30, restored) == new
    assert await follow(30, correction) == []


async def test_chinese_renumber_chain_stops_on_conflict_gap_or_cycle(storage_service):
    svc = storage_service
    start = datetime.now(UTC) - timedelta(days=90)
    day = timedelta(days=1)
    await svc.upsert_text(
        collection_name="default",
        external_id="a",
        valid_from=start,
        text_content="# 甲手册\n\nJADE_KEY 参见《白桦办法》第十二条。",
    )

    async def revise(offset, body, end=None):
        await svc.upsert_text(
            collection_name="default",
            external_id="b",
            valid_from=start + offset * day,
            valid_to=start + end * day if end is not None else None,
            text_content="# 白桦办法\n\n" + body,
        )

    async def follow():
        response = await svc.search(
            collection_name="default",
            query="JADE_KEY",
            top_k=1,
            latency_mode="fast",
            structural_hop=True,
        )
        return [h.chunk.text_content for h in response.hits if h.hop_index == 2]

    await revise(0, "## 第十二条\n\n原文。", 10)
    await revise(10, "## 第十五条（原第十二条）\n\n首次改号。", 20)
    await revise(21, "## 第十八条\n\n原第十五条改为第十八条。")
    assert await follow() == []  # No visible facts during day 20.
    await revise(20, "## 第十五条（原第十二条）\n\n补齐。", 21)
    assert await follow() == ["原第十五条改为第十八条。"]
    await revise(30, "## 第二十一条（原第十八条）\n\n最终条款。")
    assert await follow() == ["最终条款。"]
    await revise(25, "## 第十八条\n\n仅修改正文，沿用条号。", 30)
    assert await follow() == ["最终条款。"]
    await revise(25, "## 第十八条\n\n原第十七条。", 30)
    assert await follow() == []  # A reused number is not continuous evidence.
    await revise(25, "## 第十八条\n\n原第十五条。", 30)
    assert await follow() == ["最终条款。"]
    await revise(40, "## 第十五条（原第二十一条）\n\n循环。")
    assert await follow() == []
    await revise(40, "## 第二十四条\n\n原第二十一条。\n\n## 第二十五条\n\n原第二十一条。")
    assert await follow() == []


async def test_history_never_infers_uniqueness_from_truncated_facts():
    storage = AsyncMock()
    now = datetime(2025, 6, 1, tzinfo=UTC)
    history = SectionHistory(storage, "c", now)
    path = "Handbook > Section 18"
    target = NamedSection("b", "Handbook", "Section 12", [path])
    current = _fact(path, "Formerly Section 15.")
    previous = _fact("Handbook > Section 15", "Formerly Section 12.")
    previous.valid_from = now - timedelta(days=1)
    storage.get_lineage_chunks_at.return_value = [previous] * (MAX_FACTS + 1)
    assert not await history.resolve(target, [current])
    assert not await history.resolve(target, [current])
    storage.get_lineage_chunks_at.assert_awaited_once_with(
        "b",
        now - timedelta(microseconds=1),
        now,
        limit=MAX_FACTS + 1,
    )
    storage.get_version.assert_not_awaited()
