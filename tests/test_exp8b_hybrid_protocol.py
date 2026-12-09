"""Exp 8B outline scope, page backfill, and isolation from Exp 8 evidence."""

from __future__ import annotations

import argparse
import gzip
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks"
sys.path.insert(0, str(BENCH))

from exp5_corpus import Section, Source
from exp8_hybrid import HYBRID, NODE_CAP, accept_sections, build_neighborhood
from exp8b_hybrid import (
    DOC_CAP,
    OUTLINE,
    SECTION_INSTRUCTION,
    accept_outline,
    backfill_page,
    build_skeleton,
    exp8b_summary,
    lexical_outline_result,
    public_skeleton,
    rerank_outline,
    select_outline_sources,
)
from plot_exp8b_figures import render
from run_exp8b_hybrid_v2 import EXP5_CACHE, EXP5_FORMAL, EXP8_LIVE, _paths

from deltarag.models import ParsedUnit

DATASETS = BENCH / "datasets"


def _section(node_id: str, title: str, start: int, end: int) -> Section:
    return Section(node_id, title, title, 1, start, end, (start, 0, 0.0))


def _unit(path: str, text: str, page: int) -> ParsedUnit:
    return ParsedUnit(
        modality="text", section_path=path, text_content=text, page_num=page, reading_order=page,
    )


def _source(doc_id: str, sections: tuple[Section, ...], units: tuple[ParsedUnit, ...] = ()) -> Source:
    end_page = max(section.end_page for section in sections)
    stamp = datetime(2024, 1, 2, tzinfo=UTC)
    return Source(
        doc_id, doc_id, 2, stamp, stamp, sections, ("",) * end_page, units, "mem",
    )


def test_outline_instruction_does_not_ask_for_a_page_and_keeps_exp8_caps():
    assert '"page"' not in SECTION_INSTRUCTION
    assert "node_id" in SECTION_INSTRUCTION
    assert NODE_CAP == 24
    assert DOC_CAP == 2
    source = _source("fips", (_section("n1", "Lattice", 1, 2),))
    nodes = build_neighborhood(
        [source], [{"doc_id": "fips", "version": 2, "section": "Lattice"}],
    )
    with pytest.raises(ValueError, match="page"):
        accept_sections({"nodes": [{"node_id": nodes[0]["node_id"], "page": 9}]}, nodes)


def test_public_skeleton_is_only_id_title_and_span():
    source = _source("doc", (_section("n1", "Lattice methods", 3, 6),))
    public = public_skeleton(build_skeleton([source]))
    assert public == [{
        "node_id": "doc:v2/n1", "title": "Lattice methods", "page_span": [3, 6],
    }]


def test_single_document_pool_keeps_the_full_outline_without_citations():
    source = _source("only", (
        _section("n1", "Alpha", 1, 2),
        _section("n2", "Lattice methods", 5, 8),
    ))
    chosen, reason = select_outline_sources([source], [])
    assert reason == "single_document_pool"
    assert chosen == [source]
    nodes = build_skeleton(chosen)
    assert len(nodes) == 2
    assert lexical_outline_result("lattice", nodes)["nodes"] == [{"node_id": "only:v2/n2"}]


def test_multi_document_without_a_route_abstains_and_caps_at_two_docs():
    docs = [
        _source(name, (_section("n1", title, 1, 2),))
        for name, title in (("alpha", "Alpha"), ("beta", "Beta"), ("lattice", "Lattice methods"))
    ]
    empty, reason = select_outline_sources(docs, [])
    assert empty == [] and reason == "abstain_no_route"
    routed, routed_reason = select_outline_sources(docs, [
        {"doc_id": "alpha", "version": 2, "section": "Alpha"},
        {"doc_id": "beta", "version": 2, "section": "Beta"},
        {"doc_id": "lattice", "version": 2, "section": "Lattice methods"},
    ])
    assert routed_reason == "routed_top2"
    assert [item.doc_id for item in routed] == ["alpha", "beta"]


def test_backfill_ignores_a_model_page_and_prefers_the_indexed_chunk():
    source = _source(
        "doc",
        (_section("n1", "Lattice methods", 5, 8),),
        (_unit("Lattice methods", "lattice reduction basis", 7),),
    )
    nodes = build_skeleton([source])
    cited = accept_outline(
        {"nodes": [{"node_id": nodes[0]["node_id"], "page": 99}]},
        nodes, "lattice reduction", [source], [],
    )
    assert cited[0]["page"] == 7
    assert cited[0]["page_source"] == "indexed_chunk"
    page, origin = backfill_page(
        "lattice reduction", nodes[0], source,
        [{"doc_id": "doc", "version": 2, "section": "Lattice methods", "page": 6}],
    )
    assert page == 6 and origin == "bottom_citation"
    relabeled, relabeled_origin = backfill_page(
        "lattice reduction", nodes[0], source,
        [{"doc_id": "doc", "version": 1, "section": "Lattice methods", "page": 6}],
    )
    assert relabeled == 6 and relabeled_origin == "bottom_citation_relabeled"
    mixed, mixed_origin = backfill_page(
        "lattice reduction", nodes[0], source,
        [
            {"doc_id": "doc", "version": 1, "section": "Lattice methods", "page": 6},
            {"doc_id": "doc", "version": 2, "section": "Other", "page": 5},
        ],
    )
    assert mixed == 7 and mixed_origin == "indexed_chunk"
    with pytest.raises(ValueError, match="outside"):
        accept_outline({"nodes": [{"node_id": "missing"}]}, nodes, "lattice", [source], [])


async def test_offline_outline_runs_on_an_empty_bottom_tier():
    class Boom:
        async def __call__(self, *_args, **_kwargs):
            raise AssertionError("offline outline must not call a completion model")

    source = _source(
        "only",
        (_section("n1", "Alpha", 1, 2), _section("n2", "Lattice methods", 5, 8)),
        (_unit("Lattice methods", "lattice reduction basis", 7),),
    )
    ranked = await rerank_outline("lattice reduction", [source], [], Boom(), "offline", "single_document_pool")
    assert ranked["details"]["llm_called"] is True
    assert ranked["details"]["model_invoked"] is False
    assert ranked["details"]["skeleton_nodes"] == 2
    assert ranked["citations"][0]["page"] == 7
    assert ranked["citations"][0]["node_id"] in ranked["details"]["shortlist_node_ids"]
    assert "page" not in ranked["details"]["skeleton_fields"] or "page_span" in ranked["details"]["skeleton_fields"]


def test_summary_charges_no_outline_ingest_tokens(tmp_path):
    del tmp_path
    row = {
        "arm": OUTLINE, "query_id": "q1", "category": "single_doc_tree", "scale_n": None,
        "mode": "offline", "quality": {"section_hit_at_5": 1.0}, "citations": [{"page": 7}],
        "changes": [], "simulated_prompt_tokens": 80, "simulated_completion_tokens": 8,
        "llm_prompt_tokens": 0, "llm_completion_tokens": 0, "latency_ms": 1.0,
        "observed_wall_ms": 1.0, "estimated_cny": 0,
    }
    page = {
        **row, "arm": "pageindex_self", "simulated_prompt_tokens": 800, "quality": {"section_hit_at_5": 0.0},
    }
    summary = exp8b_summary([row, page], [{
        "stage": "main", "system": "pageindex", "mode": "offline",
        "simulated_prompt_tokens": 10, "simulated_completion_tokens": 0,
        "llm_prompt_tokens": 0, "llm_completion_tokens": 0,
    }])
    assert summary["cost_accounting"]["token_kind"] == "offline_token_proxy"
    assert summary["cost_accounting"]["outline_main_ingest_llm_tokens"] == 0
    assert summary["arms"][OUTLINE]["section_hit_at_5"] == 1
    assert HYBRID not in summary["arms"]


def test_offline_paths_do_not_alias_exp5_or_exp8(tmp_path):
    settings = tmp_path / "settings" / "deltarag.db"
    args = argparse.Namespace(
        mode="offline", output_dir=tmp_path / "out", cache_db=EXP5_CACHE, settings_db=settings,
    )
    with pytest.raises(ValueError, match="Exp 5|Exp 8"):
        _paths(args)
    args.cache_db = tmp_path / "cache.db"
    args.output_dir = EXP5_FORMAL
    with pytest.raises(ValueError, match="Exp 5|Exp 8"):
        _paths(args)
    args.output_dir = EXP8_LIVE
    with pytest.raises(ValueError, match="Exp 5|Exp 8"):
        _paths(args)


def test_outline_figure_is_vector_text(tmp_path):
    arms = {}
    for arm, hit, diff, ghost, tokens in (
        ("deltarag_routed_blended", 0.40, 0.00, 0.00, 0),
        (OUTLINE, 0.70, 0.50, 0.00, 120),
        ("pageindex_llm_tree", 0.90, 0.50, 0.20, 800),
    ):
        arms[arm] = {
            "section_hit_at_5": hit, "cross_version_diff_f1": diff, "ghost_recall_rate": ghost,
            "query_llm_tokens_mean": tokens,
        }
    summary = {
        "arms": arms,
        "cost_accounting": {
            "token_kind": "offline_token_proxy",
            "query_token_ratio_vs_pageindex": {OUTLINE: 0.15},
        },
    }
    scaling = {"levels": {
        str(size): {
            OUTLINE: {"query_llm_tokens_mean": 100 + size},
            "pageindex_llm_tree": {"query_llm_tokens_mean": 1000 * size},
        }
        for size in (1, 5, 20, 50)
    }}
    dest = tmp_path / "exp8b_pareto.pdf"
    render(summary, scaling, dest)
    with pymupdf.open(dest) as doc:
        assert doc[0].get_drawings() and not doc[0].get_images()
        text = doc[0].get_text()
    assert "Exp 8B" in text and "OFFLINE" in text and "15.0%" in text


def test_protocol_source_does_not_route_on_gold_labels():
    text = (BENCH / "exp8b_hybrid.py").read_text()
    rerank = text.split("def rerank_outline", 1)[1].split("def read_distractor", 1)[0]
    assert "gold_doc_id" not in rerank
    assert "gold_section" not in rerank
    assert "livingdocbench-v1-catalog" not in text
    assert "exp5-livingdoc-queries" not in text


def test_held_out_qasper_skeleton_uses_no_exp5_question():
    folder = DATASETS / "qasper-weak-holdout"
    pdfs = sorted(folder.glob("*.pdf")) if folder.is_dir() else []
    if not pdfs:
        pytest.skip("QASPER holdout PDFs are absent")
    from exp8b_hybrid import read_distractor

    source = read_distractor(pdfs[0], "heldout-" + pdfs[0].stem)
    assert source.doc_id.startswith("heldout-")
    nodes = build_skeleton([source])
    assert nodes
    assert set(public_skeleton(nodes)[0]) == {"node_id", "title", "page_span"}
    query = nodes[0]["title"]
    picked = lexical_outline_result(query, nodes)["nodes"]
    assert picked
    chosen = next(node for node in nodes if node["node_id"] == picked[0]["node_id"])
    page, _origin = backfill_page(query, chosen, source, [])
    assert chosen["start_page"] <= page <= chosen["end_page"]


def test_offline_cli_fills_a_page_inside_the_outline(tmp_path):
    if not DATASETS.is_dir():
        pytest.skip("Local public PDF datasets are absent")
    output = tmp_path / "output"
    cmd = [
        sys.executable, str(BENCH / "run_exp8b_hybrid_v2.py"), "--mode", "offline",
        "--output-dir", str(output), "--cache-db", str(tmp_path / "cache.db"),
        "--limit-per-category", "1", "--scaling-sizes", "1", "--scaling-queries", "1",
        "--skip-heterogeneous",
    ]
    subprocess.run(cmd, check=True, cwd=ROOT, timeout=300)
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["status"] == "complete"
    assert manifest["offline_simulation"] is True
    assert manifest["account_invoice_verified"] is False
    rows = [
        json.loads(line)
        for line in gzip.decompress((output / "per_query.jsonl.gz").read_bytes()).splitlines()
    ]
    assert rows and all(row["llm_prompt_tokens"] == 0 for row in rows)
    outline = [row for row in rows if row["arm"] == OUTLINE]
    assert outline
    singleton = [row for row in outline if row["scale_n"] == 1]
    assert singleton
    assert singleton[0]["details"]["outline_scope"] == "single_document_pool"
    assert singleton[0]["details"]["skeleton_nodes"] > 0
    assert singleton[0]["details"]["llm_called"] is True
    for row in outline:
        if row["category"] == "cross_version_diff":
            offered = {item["change_id"] for item in row["details"]["shortlist"]}
            assert set(row["details"]["selected_change_ids"]) <= offered
            continue
        allowed = set(row["details"]["shortlist_node_ids"])
        for cite in row["citations"]:
            assert cite["node_id"] in allowed
            start, end = cite["page_span"]
            assert start <= cite["page"] <= end
            assert cite["page_source"] in {
                "bottom_citation", "bottom_citation_relabeled", "indexed_chunk", "section_start",
            }
    assert (output / "exp8b_pareto.pdf").read_bytes().startswith(b"%PDF-")
