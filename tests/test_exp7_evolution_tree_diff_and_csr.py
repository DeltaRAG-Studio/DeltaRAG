"""Regression and algorithmic invariant tests for Exp 7A/7B improvements:
- Vectorized NumPy CSR & minimum-member-share guard in DeltaDiffEngine._two_stage_evolution_align
- Evolution-Aware Merkle Tree Diff (Stage 2 chunk-lineage + CSR body overlap + heading-stem alignment)
- Pagination-reflow guard in section_changes (ICH Q9(R1) regression)
- Leaf-IDF, Direct-vs-Inherited specificity, and score-gap calibration in rank_section_changes
"""

from __future__ import annotations

from datetime import UTC, datetime

from deltarag.engine.change_retrieval import rank_section_changes, section_changes
from deltarag.engine.diff_engine import DeltaDiffEngine
from deltarag.engine.tree_diff import diff_toc_trees, normalize_heading_stem
from deltarag.models import ChunkRecord, ParsedUnit, TocNode


def _chunk(
    cid: str,
    anchor: str,
    section: str,
    text: str,
    *,
    version: int = 1,
    page: int = 1,
    exact_hash: str | None = None,
) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=cid,
        anchor_id=anchor,
        lineage_id="doc-lineage",
        collection_id="kb",
        version=version,
        modality="text",
        section_path=section,
        page_num=page,
        exact_hash=exact_hash or f"h-{cid}",
        text_content=text,
        valid_from=datetime.now(UTC),
    )


def _toc(
    title: str,
    page: int,
    node_hash: str,
    *,
    level: int = 1,
    parent: str = "",
    children: list[TocNode] | None = None,
) -> TocNode:
    sp = f"{parent} > {title}" if parent else title
    return TocNode(
        node_id=sp,
        title=title,
        level=level,
        section_path=sp,
        page_num=page,
        node_hash=node_hash,
        children=children or [],
    )


def test_normalize_heading_stem_strips_numbering_prefixes() -> None:
    assert normalize_heading_stem('Chapter 6. "Zifencei" Extension') == "zifencei extension"
    assert normalize_heading_stem('Chapter 5. "Zifencei" Extension') == "zifencei extension"
    assert normalize_heading_stem("4 Digital Identity Model") == "digital identity model"
    assert normalize_heading_stem("Appendix B: Glossary") == "glossary"
    assert normalize_heading_stem("11.1. Zcmop Extension") == "zcmop extension"


def test_evolution_aware_tree_diff_recovers_renamed_with_edit_and_zero_false_positives() -> None:
    # Mimics RISC-V cascade renumbering (Chapter 5 RV128I removed; Chapter 6 -> 5 edited; new Zicfiss added)
    toc_a = [
        _toc("Chapter 5. RV128I Base Integer ISA", 62, "hash-rv128"),
        _toc("Chapter 6. Zifencei Extension", 63, "hash-zif-v1"),
        _toc("Appendix B — Montgomery Reduction", 56, "hash-mont-v1"),
    ]
    toc_b = [
        _toc("Chapter 5. Zifencei Extension", 64, "hash-zif-v2"),
        _toc("Appendix A — Scaled Modular Products", 60, "hash-mont-v2"),
        _toc("Chapter 32. Zicfiss Shadow Stack", 580, "hash-zicfiss"),
    ]
    chunks_a = [
        _chunk(
            "a1", "anc-rv128", "Chapter 5. RV128I Base Integer ISA",
            "RV128I defines a 128-bit flat address space and quadword integer loads.",
            version=1, page=62,
        ),
        _chunk(
            "a2", "anc-zif", "Chapter 6. Zifencei Extension",
            "The FENCE.I instruction synchronizes instruction and data streams on a hart.",
            version=1, page=63,
        ),
        _chunk(
            "a3", "anc-mont", "Appendix B — Montgomery Reduction",
            "Montgomery reduction computes scaled modular products modulo prime q without division.",
            version=1, page=56,
        ),
    ]
    chunks_b = [
        _chunk(
            "b1", "anc-zif", "Chapter 5. Zifencei Extension",
            "The FENCE.I instruction synchronizes instruction and data streams on a single hart in version 2.",
            version=2, page=64,
        ),
        _chunk(
            "b2", "anc-mont", "Appendix A — Scaled Modular Products",
            "Montgomery reduction computes scaled modular products modulo prime q extracting four bytes.",
            version=2, page=60,
        ),
        _chunk(
            "b3", "anc-zicfiss", "Chapter 32. Zicfiss Shadow Stack",
            "Shadow stack hardware protection defends return addresses against ROP exploits.",
            version=2, page=580,
        ),
    ]

    # Without chunks (Stage 1 exact Merkle only): none of the edited renames can be detected
    base_changes = section_changes("lin", "spec", 1, 2, toc_a, toc_b)
    assert all(ch.change_type != "renamed" for ch in base_changes.changes)

    # With chunks (Stage 1 + Stage 2 Evolution-Aware): both edited renames recovered, zero false positives!
    evo_changes = section_changes(
        "lin", "spec", 1, 2, toc_a, toc_b, chunks_a=chunks_a, chunks_b=chunks_b,
    )
    by_type = {ch.section_path: ch for ch in evo_changes.changes}

    assert by_type["Chapter 5. Zifencei Extension"].change_type == "renamed"
    assert by_type["Chapter 5. Zifencei Extension"].previous_section_path == "Chapter 6. Zifencei Extension"
    assert by_type["Chapter 5. Zifencei Extension"].content_changed is True

    assert by_type["Appendix A — Scaled Modular Products"].change_type == "renamed"
    assert by_type["Appendix A — Scaled Modular Products"].previous_section_path == "Appendix B — Montgomery Reduction"
    assert by_type["Appendix A — Scaled Modular Products"].content_changed is True

    # Genuinely removed RV128I and genuinely added Zicfiss MUST NOT be falsely paired!
    assert by_type["Chapter 5. RV128I Base Integer ISA"].change_type == "removed"
    assert by_type["Chapter 32. Zicfiss Shadow Stack"].change_type == "added"


def test_pagination_reflow_guard_prevents_false_content_modification() -> None:
    # Mimics ICH Q9(R1) pages 23-29: identical word stream re-sliced across a shifted page break
    toc_a = [
        _toc("Annex I", 23, "merkle-v1"),
        _toc("Annex II", 10, "merkle-same-page-v1"),
    ]
    toc_b = [
        _toc("Annex I", 24, "merkle-v2"),
        _toc("Annex II", 10, "merkle-same-page-v2"),
    ]
    chunks_a = [
        _chunk("a1", "anc1", "Annex I", "Quality risk management facilitates continual improvement Page 23", version=1, page=23),
        _chunk("a2", "anc2", "Annex I", "across the entire product lifecycle.", version=1, page=24),
        _chunk("a3", "anc3", "Annex II", "Statistical tools support process capability analysis.", version=1, page=10),
    ]
    chunks_b = [
        _chunk("b1", "anc1", "Annex I", "Quality risk management facilitates continual", version=2, page=24),
        _chunk("b2", "anc2", "Annex I", "improvement Page 24 across the entire product lifecycle.", version=2, page=25),
        _chunk("b3", "anc3", "Annex II", "Statistical tools support", version=2, page=10),
        _chunk("b4", "anc4", "Annex II", "process capability analysis.", version=2, page=10),
    ]
    res = section_changes("lin", "ich-q9", 1, 2, toc_a, toc_b, chunks_a=chunks_a, chunks_b=chunks_b)
    # Annex II had identical words on same page -> suppressed completely (no false modification)
    # Annex I had identical words shifted p.23 -> p.24 -> moved with content_changed=False
    assert len(res.changes) == 1
    assert res.changes[0].section_path == "Annex I"
    assert res.changes[0].change_type == "moved"
    assert res.changes[0].content_changed is False


def test_rank_section_changes_specificity_and_score_gap_calibration() -> None:
    toc_a = [_toc("Discussion", 18, "disc-v1")]
    toc_b = [
        _toc(
            "Discussion", 19, "disc-v2",
            children=[
                _toc("Modality Extension of RAG", 21, "mod-v2", level=2, parent="Discussion"),
                _toc("Unrelated Future Topic", 22, "unrel-v2", level=2, parent="Discussion"),
            ],
        )
    ]
    chunks_a = [
        _chunk("a1", "anc-d", "Discussion", "General outlook on text retrieval systems.", version=1, page=18),
    ]
    chunks_b = [
        _chunk("b1", "anc-d", "Discussion", "General outlook on text retrieval systems.", version=2, page=19),
        _chunk(
            "b2", "anc-m", "Discussion > Modality Extension of RAG",
            "Multimodal retrieval extends beyond plain text into images, audio, and video.",
            version=2, page=21,
        ),
        _chunk(
            "b3", "anc-u", "Discussion > Unrelated Future Topic",
            "Hardware latency benchmarks for CPU quantization.",
            version=2, page=22,
        ),
    ]
    raw = section_changes("lin", "survey", 1, 2, toc_a, toc_b, chunks_a=chunks_a, chunks_b=chunks_b)
    ranked = rank_section_changes(
        raw,
        "What new subsection covers multimodal retrieval beyond plain text?",
        top_k=5,
        before=chunks_a,
        after=chunks_b,
        score_gap_ratio=0.72,
    )
    assert len(ranked.changes) == 1
    assert ranked.changes[0].section_path == "Discussion > Modality Extension of RAG"
    assert ranked.changes[0].change_type == "added"
    assert ranked.changes[0].page_b == 21


def test_csr_min_member_share_rejects_one_token_boilerplate_splits() -> None:
    engine = object.__new__(DeltaDiffEngine)
    old = [
        _chunk(
            "o0", "anc-o0", "Controls",
            "Organizations implement access control policies reviewing system accounts "
            "and enforcing least privilege across federal information systems.",
            version=1, page=10,
        )
    ]
    # Boilerplate 1-token table cells must NOT falsely form a 1->N SPLIT of a 16-token paragraph!
    new = [
        ParsedUnit(modality="text", text_content="control"),
        ParsedUnit(modality="text", text_content="system"),
        ParsedUnit(modality="text", text_content="access"),
        ParsedUnit(modality="text", text_content="policies"),
        ParsedUnit(modality="text", text_content="accounts"),
        ParsedUnit(modality="text", text_content="privilege"),
        ParsedUnit(modality="text", text_content="federal"),
        ParsedUnit(modality="text", text_content="information"),
        ParsedUnit(modality="text", text_content="organizations"),
        ParsedUnit(modality="text", text_content="implement"),
    ]
    _, dag = engine._two_stage_evolution_align(new, [None] * len(new), old)
    assert dag == []


def test_diff_toc_trees_stage1_backward_compat_without_chunks() -> None:
    toc_a = [_toc("Old", 1, "same-hash")]
    toc_b = [_toc("New", 2, "same-hash")]
    nodes = diff_toc_trees(toc_a, toc_b)
    assert len(nodes) == 1
    assert nodes[0].status == "shifted"
    assert nodes[0].renamed_from == "Old"
