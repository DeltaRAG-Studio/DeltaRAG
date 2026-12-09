"""Exp 8 shortlist constraints, offline token labeling, and figure hygiene."""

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
from exp8_hybrid import (
    BLENDED,
    DIFF_SCORE_GAP,
    DIFF_SHORTLIST,
    DOC_CAP,
    HYBRID,
    NODE_CAP,
    PAGEINDEX,
    accept_changes,
    accept_sections,
    build_neighborhood,
    exp8_summary,
    lexical_change_result,
    rerank_neighborhood,
)
from plot_exp8_figures import render
from run_exp8_hybrid_two_tier import EXP5_CACHE, EXP5_FORMAL, _paths

DATASETS = BENCH / "datasets"


def _source(doc_id: str, version: int, title: str, *, end_page: int = 2) -> Source:
    section = Section(f"n-{title}", title, title, 1, 1, end_page, (1, 0, 0.0))
    stamp = datetime(2024, 1, version, tzinfo=UTC)
    return Source(doc_id, doc_id, version, stamp, stamp, (section,), ("",) * end_page, (), "mem")


def test_shortlist_caps_are_the_preregistered_budgets():
    assert DOC_CAP == 2
    assert NODE_CAP == 24
    assert DIFF_SHORTLIST == 8
    assert DIFF_SCORE_GAP == 0.0


def test_neighborhood_stays_inside_cited_versions_and_document_cap():
    current = _source("fips", 2, "Current heading")
    withdrawn = _source("fips", 1, "Withdrawn heading")
    other = _source("other", 2, "Other heading")
    extra = _source("third", 2, "Third heading")
    nodes = build_neighborhood(
        [current, withdrawn, other],
        [{"doc_id": "fips", "version": 2, "section": "Current heading"}],
    )
    assert [node["title"] for node in nodes] == ["Current heading"]
    assert {(node["doc_id"], node["version"]) for node in nodes} == {("fips", 2)}
    cites = [
        {"doc_id": doc, "version": 2, "section": "Current heading" if doc == "fips" else f"{doc} heading"}
        for doc in ("fips", "other", "third")
    ]
    cites[1]["section"] = "Other heading"
    cites[2]["section"] = "Third heading"
    capped = build_neighborhood([current, other, extra], cites)
    assert {node["doc_id"] for node in capped} == {"fips", "other"}


def test_section_validator_rejects_foreign_nodes_and_pages():
    nodes = build_neighborhood(
        [_source("fips", 2, "Lattice")],
        [{"doc_id": "fips", "version": 2, "section": "Lattice"}],
    )
    with pytest.raises(ValueError, match="shortlist"):
        accept_sections({"nodes": [{"node_id": "missing", "page": 1}]}, nodes)
    with pytest.raises(ValueError, match="page"):
        accept_sections({"nodes": [{"node_id": nodes[0]["node_id"], "page": 9}]}, nodes)
    kept = accept_sections({"nodes": [{"node_id": nodes[0]["node_id"], "page": 1}]}, nodes)
    assert kept[0]["version"] == 2 and kept[0]["page"] == 1


def test_change_validator_cannot_emit_an_unlisted_change():
    shortlist = [{
        "change_id": "c0",
        "kind": "renamed",
        "title": "Zifencei",
        "section": "Zifencei",
        "previous_title": "Fence",
        "previous_section": "Fence",
        "page_a": 3,
        "page_b": 4,
        "prediction": {"kind": "renamed", "before": {"page": 3}, "after": {"page": 4}},
    }]
    assert lexical_change_result("HeldOutTitle", shortlist)["change_ids"] == []
    chosen = accept_changes(lexical_change_result("Zifencei", shortlist), shortlist)
    assert chosen == [shortlist[0]["prediction"]]
    with pytest.raises(ValueError):
        accept_changes({"change_ids": ["c9"]}, shortlist)


async def test_offline_rerank_does_not_call_a_model_and_skips_an_empty_shortlist():
    class Boom:
        async def __call__(self, *_args, **_kwargs):
            raise AssertionError("offline rerank must not call a completion model")

    source = _source("fips", 2, "Lattice")
    empty = await rerank_neighborhood("lattice", [source], [], Boom(), "offline")
    assert empty["citations"] == [] and empty["details"]["llm_called"] is False
    ranked = await rerank_neighborhood(
        "lattice", [source], [{"doc_id": "fips", "version": 2, "section": "Lattice"}], Boom(), "offline",
    )
    assert ranked["details"]["llm_called"] is True
    assert ranked["citations"][0]["node_id"] in ranked["details"]["shortlist_node_ids"]
    assert ranked["citations"][0]["version"] == 2


def _row(arm: str, quality: dict, tokens: int) -> dict:
    return {
        "arm": arm, "query_id": "q1", "category": "single_doc_tree", "scale_n": None,
        "mode": "offline", "quality": quality, "citations": [{"page": 1}], "changes": [],
        "simulated_prompt_tokens": tokens, "simulated_completion_tokens": 0,
        "llm_prompt_tokens": 0, "llm_completion_tokens": 0,
        "latency_ms": 1.0, "observed_wall_ms": 1.0, "estimated_cny": 0,
    }


def test_summary_charges_no_ingest_tokens_to_hybrid_and_labels_the_proxy():
    rows = [
        _row(HYBRID, {"section_hit_at_5": 0.0}, 40),
        _row(PAGEINDEX, {"section_hit_at_5": 1.0}, 400),
        _row(BLENDED, {"section_hit_at_5": 0.0}, 0),
    ]
    ingestions = [{
        "stage": "main", "system": "pageindex", "mode": "offline",
        "simulated_prompt_tokens": 100, "simulated_completion_tokens": 20,
        "llm_prompt_tokens": 0, "llm_completion_tokens": 0,
    }]
    summary = exp8_summary(rows, ingestions)
    cost = summary["cost_accounting"]
    assert cost["token_kind"] == "offline_token_proxy"
    assert cost["hybrid_main_ingest_llm_tokens"] == 0
    assert cost["pageindex_main_ingest_llm_tokens"] == 120
    live_rows = [{**row, "mode": "live"} for row in rows]
    live_ingest = [{
        "stage": "main", "system": "pageindex",
        "llm_prompt_tokens": 50, "llm_completion_tokens": 10,
        "simulated_prompt_tokens": 0, "simulated_completion_tokens": 0,
    }]
    live_cost = exp8_summary(live_rows, live_ingest)["cost_accounting"]
    assert live_cost["token_kind"] == "provider_reported"
    assert live_cost["pageindex_main_ingest_llm_tokens"] == 60
    assert cost["query_token_ratio_vs_pageindex"][HYBRID] == pytest.approx(0.1)
    contrast = summary["bootstrap"]["contrasts"][f"{HYBRID} - {PAGEINDEX}"]["section_hit_at_5"]
    assert contrast["paired_queries"] == 1
    assert contrast["ci95_low"] == contrast["ci95_high"] == -1


def test_offline_paths_do_not_alias_exp5_evidence(tmp_path):
    settings = tmp_path / "settings" / "deltarag.db"
    args = argparse.Namespace(
        mode="offline", output_dir=tmp_path / "out", cache_db=EXP5_CACHE, settings_db=settings,
    )
    with pytest.raises(ValueError, match="Exp 5"):
        _paths(args)
    args.cache_db = tmp_path / "cache.db"
    args.output_dir = EXP5_FORMAL
    with pytest.raises(ValueError, match="Exp 5"):
        _paths(args)


def test_pareto_figure_is_vector_text_and_marked_offline(tmp_path):
    arms = {}
    for arm, hit, diff, ghost, tokens in (
        (BLENDED, 0.40, 0.00, 0.00, 0),
        (HYBRID, 0.55, 0.25, 0.00, 80),
        (PAGEINDEX, 0.90, 0.50, 0.20, 800),
    ):
        arms[arm] = {
            "section_hit_at_5": hit, "cross_version_diff_f1": diff, "ghost_recall_rate": ghost,
            "query_llm_tokens_mean": tokens,
        }
    summary = {
        "arms": arms,
        "cost_accounting": {
            "token_kind": "offline_token_proxy",
            "query_token_ratio_vs_pageindex": {HYBRID: 0.1},
        },
    }
    scaling = {"levels": {
        str(size): {
            HYBRID: {"query_llm_tokens_mean": 100 + size},
            PAGEINDEX: {"query_llm_tokens_mean": 1000 * size},
        }
        for size in (1, 5, 20, 50)
    }}
    dest = tmp_path / "exp8_pareto.pdf"
    render(summary, scaling, dest)
    with pymupdf.open(dest) as doc:
        assert len(doc) == 1 and doc[0].get_drawings() and not doc[0].get_images()
        text = doc[0].get_text()
    assert "OFFLINE" in text and "10.0%" in text


def test_offline_cli_keeps_hybrid_citations_inside_the_shortlist(tmp_path):
    if not DATASETS.is_dir():
        pytest.skip("Local public PDF datasets are absent")
    output = tmp_path / "output"
    cmd = [
        sys.executable, str(BENCH / "run_exp8_hybrid_two_tier.py"), "--mode", "offline",
        "--output-dir", str(output), "--cache-db", str(tmp_path / "cache.db"),
        "--limit-per-category", "1", "--scaling-sizes", "1", "--scaling-queries", "1",
    ]
    subprocess.run(cmd, check=True, cwd=ROOT, timeout=300)
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["status"] == "complete"
    assert manifest["offline_simulation"] is True
    assert manifest["token_accounting"] == "offline_token_proxy"
    assert manifest["account_invoice_verified"] is False
    rows = [
        json.loads(line)
        for line in gzip.decompress((output / "per_query.jsonl.gz").read_bytes()).splitlines()
    ]
    assert rows and all(row["llm_prompt_tokens"] == 0 for row in rows)
    hybrid = [row for row in rows if row["arm"] == HYBRID and row["scale_n"] is None]
    assert {row["category"] for row in hybrid} == {
        "single_doc_tree", "multi_doc_corpus", "anti_ghost_trap", "bitemporal_pit", "cross_version_diff",
    }
    for row in hybrid:
        if row["category"] == "cross_version_diff":
            offered = {item["change_id"] for item in row["details"]["shortlist"]}
            assert set(row["details"]["selected_change_ids"]) <= offered
            assert len(row["changes"]) <= 5
        else:
            allowed = set(row["details"]["shortlist_node_ids"])
            for cite in row["citations"]:
                assert cite["node_id"] in allowed
                assert [cite["doc_id"], cite["version"]] in row["details"]["shortlist_documents"]
    pdf = output / "exp8_pareto.pdf"
    assert pdf.read_bytes().startswith(b"%PDF-")
    with pymupdf.open(pdf) as doc:
        assert doc[0].get_drawings() and not doc[0].get_images()
        assert "OFFLINE" in doc[0].get_text()
