"""Explicit section references should not jump to a same-numbered local decoy."""

from datetime import UTC, datetime, timedelta

import pytest
import test_storage_contract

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
