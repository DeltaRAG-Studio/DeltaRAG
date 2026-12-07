"""Exercise the frozen physical citations, provider guard, and offline Exp 5 CLI."""

from __future__ import annotations

import gzip
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pymupdf
import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks"
sys.path.insert(0, str(BENCH))

from exp5_corpus import Section, Source
from exp5_delta import CHAT_ENDPOINT, NATIVE_ENDPOINT, read_settings
from exp5_ground_truth import load_fixture, verify_query_ground_truth
from exp5_meter import EMBED, LLM, RERANK, BudgetExceeded, Cache, Meter, MeteredTransport, operation
from exp5_metrics import PAGEINDEX, score, summarize
from exp5_offline import OfflineCompletion
from exp5_pageindex import build_tree, parse_json_object, retrieve
from exp5_run import PRIMARY_ARMS

FIXTURE = BENCH / "fixtures/exp5-livingdoc-queries.json"
DATASETS = BENCH / "datasets"


def pdfs_available() -> None:
    if not DATASETS.is_dir():
        pytest.skip("Local public PDF datasets are absent")


def test_fixture_schema_and_frozen_cardinalities():
    fixture = load_fixture(FIXTURE)
    assert len(fixture["documents"]) == 5
    assert len(fixture["queries"]) == 72
    assert all("target_doc_id" not in q for q in fixture["queries"] if q["category"] == "multi_doc_corpus")


def test_ground_truth_opens_all_ten_pdfs_and_rejects_wrong_physical_page():
    pdfs_available()
    fixture = load_fixture(FIXTURE)
    assert verify_query_ground_truth(fixture, DATASETS) == {
        "pdfs": 10, "physical_pages": 441, "verified_query_anchors": 72,
        "verified_forbidden_anchors": 10, "verified_change_locations": 11,
    }
    fixture["queries"][0]["gold_pages"] = [1]
    with pytest.raises(ValueError, match="anchor pages"):
        verify_query_ground_truth(fixture, DATASETS)


def test_settings_use_existing_encrypted_file_read_only(tmp_path):
    key_bytes = Fernet.generate_key()
    key_path = tmp_path / ".master.key"
    key_path.write_bytes(key_bytes)
    fernet = Fernet(key_bytes)
    settings = {
        role: {
            "provider": provider, "model": model, "base_url": url,
            "api_key_enc": "enc:v1:" + fernet.encrypt(f"test-secret-{role}".encode()).decode(),
        }
        for role, provider, model, url in (
            ("embedding", "dashscope", EMBED, NATIVE_ENDPOINT),
            ("reranker", "dashscope", RERANK, NATIVE_ENDPOINT),
            ("llm", "openai_compat", LLM, CHAT_ENDPOINT),
        )
    }
    db = tmp_path / "deltarag.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE system_settings(key TEXT, value_json TEXT)")
        conn.execute("INSERT INTO system_settings VALUES ('runtime_config', ?)", (json.dumps(settings),))
    before = db.read_bytes(), key_path.read_bytes()
    assert read_settings(db) == {role: f"test-secret-{role}" for role in settings}
    assert (db.read_bytes(), key_path.read_bytes()) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [".master.key", "deltarag.db"]


def _source(doc: str, version: int = 2) -> Source:
    now = datetime(2024, 8, 13, tzinfo=UTC)
    sections = (
        Section("n1", "Introduction", "Introduction", 1, 1, 1, (1, 0, 10.0)),
        Section("n2", "Evidence", "Introduction > Evidence", 2, 1, 1, (1, 0, 20.0)),
    )
    return Source(doc, f"Title {doc}", version, now, now, sections, ("Evidence on page one.",), (), "fake.pdf")


async def test_tree_summary_restart_safe_and_two_stage_json_retry(tmp_path):
    cache = Cache(tmp_path / "cache.db")
    offline = OfflineCompletion()
    try:
        built = [await build_tree(_source(doc), offline, cache) for doc in ("a", "b", "c")]
        assert built[0].nodes[1]["parent"] == "a:v2/n1"
        assert all(node["summary"] and "excerpt" not in node for node in built[0].nodes)

        async def should_use_cache(*_args):
            pytest.fail("A cached tree was summarized again")

        assert (await build_tree(_source("a"), should_use_cache, cache)).nodes == built[0].nodes
        assert parse_json_object('Here is the citation.\n```json\n{"nodes": []}\n```') == {"nodes": []}
        with pytest.raises(ValueError, match="No JSON object"):
            parse_json_object("invalid")

        calls = []

        async def completion(task, prompt, data, _max_tokens):
            calls.append(task)
            if task == "route":
                assert [r["document_id"] for r in data["catalog"]] == ["a:v2", "b:v2", "c:v2"]
                assert all("nodes" not in obj for obj in data["catalog"])
                if len(calls) == 1:
                    return '{"document_ids":["not-in-catalog"]}'
                assert "retry 1" in prompt
                return '{"document_ids":["b:v2","a:v2"]}'
            assert [t["document_id"] for t in data["trees"]] == ["b:v2", "a:v2"]
            if calls.count("retrieve") == 1:
                return '{"nodes":[{"node_id":"b:v2/n2","page":2}]}'
            return 'Result: {"nodes":[{"node_id":"b:v2/n2","page":1}]}'

        hits, selected = await retrieve("Which branch contains this?", built, completion, route_documents=True)
        assert calls == ["route", "route", "retrieve", "retrieve"]
        assert selected == ["b:v2", "a:v2"]
        assert (hits[0]["doc_id"], hits[0]["page"], hits[0]["section"]) == ("b", 1, "Introduction > Evidence")
    finally:
        cache.close()


async def test_budget_is_persisted_truncates_before_http_and_can_replay(tmp_path):
    db = tmp_path / "cache.db"
    num_calls = 0

    async def reply(_request):
        nonlocal num_calls
        num_calls += 1
        return httpx.Response(200, json={"id": "paid", "usage": {"prompt_tokens": 500, "completion_tokens": 100}})

    async def call(meter, payload):
        transport = MeteredTransport(meter, httpx.MockTransport(reply))
        async with httpx.AsyncClient(transport=transport) as client:
            with operation("scope") as scope:
                result = await client.post("https://example.com/chat/completions", json=payload)
            return result, scope

    payload = {"model": LLM, "max_tokens": 100}
    cache = Cache(db)
    try:
        meter = Meter(cache, "run", .0035)
        _, scope = await call(meter, payload)
        assert scope.stats()["llm_prompt_tokens"] == 500
        assert meter.rows()[0]["estimated_cny"] == pytest.approx(.0018)
    finally:
        cache.close()
    cache = Cache(db)
    try:
        resumed = Meter(cache, "run", .0035)
        _, scope = await call(resumed, payload)
        assert scope.stats()["request_cache_hits"] == 1
        with pytest.raises(BudgetExceeded):
            await call(resumed, {**payload, "messages": [{"role": "user", "content": "new"}]})
        assert num_calls == 1
        assert sum(row["held_cny"] for row in resumed.rows()) <= .0035
    finally:
        cache.close()


async def test_transport_failure_keeps_budget_reservation(tmp_path):
    def lost(request):
        raise httpx.ReadTimeout("connection lost after request", request=request)

    cache = Cache(tmp_path / "cache.db")
    try:
        meter = Meter(cache, "run", .004)
        transport = MeteredTransport(meter, httpx.MockTransport(lost))
        async with httpx.AsyncClient(transport=transport) as client:
            with operation("failed"), pytest.raises(httpx.ReadTimeout):
                await client.post("https://example.com/", json={"model": LLM, "max_tokens": 100})
        assert meter.rows()[0]["state"] == "unconfirmed"
        assert meter.rows()[0]["held_cny"] == meter.rows()[0]["reserved_cny"]
    finally:
        cache.close()


def test_exact_pit_scoring_and_paired_bootstrap():
    case = {"category": "bitemporal_pit", "gold_doc_id": "a", "gold_version": 1,
            "gold_pages": [2], "gold_section_prefix": "4.2"}
    hit = {"doc_id": "a", "version": 1, "section": "Title > 4.2 Method", "page": 2}
    wrong = {**hit, "version": 2}
    assert score(case, [wrong, hit], [], {})["pit_exact_citation_accuracy"] == 0
    assert score(case, [hit, wrong], [], {})["pit_exact_citation_accuracy"] == 1
    assert score(case, [{**hit, "section": "Title > 4.20 Other"}], [], {})["section_hit_at_5"] == 0
    stats = {"query_id": "q1", "category": "single_doc_tree", "scale_n": None, "mode": "live",
                 "llm_prompt_tokens": 0, "llm_completion_tokens": 0, "latency_ms": 1, "observed_wall_ms": 1,
                 "estimated_cny": 0}
    rows = [{**stats, "arm": arm, "quality": {"page_recall_at_5": metric}}
            for arm, metric in [("deltarag_routed_auto", 1), ("flat_hybrid", 0)]]
    bootstrap = summarize(rows, [])["bootstrap"]
    assert bootstrap["draws"] == 10_000 and bootstrap["seed"] == 20261207
    pair = bootstrap["contrasts"]["deltarag_routed_auto - flat_hybrid"]["page_recall_at_5"]
    assert pair == {"paired_queries": 1, "point_delta": 1, "ci95_low": 1, "ci95_high": 1}


def test_offline_cli_runs_all_arms_and_generates_two_vector_pdfs(tmp_path):
    pdfs_available()
    cmd = [
        sys.executable, str(BENCH / "run_exp5_tree_vs_pageindex.py"), "--mode", "offline",
        "--output-dir", str(tmp_path / "output"), "--limit-per-category", "1", "--scaling-sizes", "1", "5",
    ]
    subprocess.run(cmd, check=True, cwd=ROOT, timeout=240)
    out = tmp_path / "output"
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["status"] == "complete"
    assert manifest["result_rows"] == 31
    rows = [json.loads(row) for row in gzip.decompress((out / "per_query.jsonl.gz").read_bytes()).splitlines()]
    assert {r["arm"] for r in rows if r["scale_n"] is None} >= set(PRIMARY_ARMS)
    assert all(r["llm_prompt_tokens"] == 0 for r in rows)
    assert all(len(r["citations"]) <= 5 for r in rows)
    assert any(r["arm"] == PAGEINDEX and r["simulated_prompt_tokens"] > 0 for r in rows)
    levels = json.loads((out / "scaling.json").read_text())
    assert sorted(levels["levels"]) == ["1", "5"]
    for n, level in levels["corpora"].items():
        assert all(len(specs) == int(n) for specs in level["corpora"].values())
    assert gzip.decompress((out / "provider_requests.jsonl.gz").read_bytes()) == b""
    assert json.loads((out / "billing.json").read_text())["estimated_cny"] == 0
    subprocess.run([
        sys.executable, str(BENCH / "plot_exp5_figures.py"), "--input-dir", str(out),
    ], check=True, cwd=ROOT, timeout=30)
    for name in ("exp5_accuracy_vs_cost_pareto.pdf", "exp5_multidoc_scaling.pdf"):
        pdf = out / name
        assert pdf.stat().st_size > 1024 and pdf.read_bytes().startswith(b"%PDF-")
        with pymupdf.open(pdf) as doc:
            assert len(doc) == 1 and doc[0].get_drawings() and not doc[0].get_images()
