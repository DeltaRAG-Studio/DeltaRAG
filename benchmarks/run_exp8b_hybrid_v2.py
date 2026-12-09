"""Run Exp 8B: zero-LLM Merkle outline rerank with physical-page backfill.

Offline mode is a lexical surrogate over titles and section paths. It writes an isolated
cache and labels every token count as an offline proxy. Live mode reuses the Exp 5 HTTP
cache and stops at the hard CNY budget.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import math
import platform
import tempfile
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pymupdf
from exp5_corpus import read_source
from exp5_ground_truth import load_fixture, verify_query_ground_truth
from exp5_meter import BudgetExceeded, Cache, Meter
from exp5_run import sample_for_scaling
from exp8b_hybrid import (
    BLENDED,
    DOC_CAP,
    OUTLINE,
    PAGEINDEX,
    Exp8BExperiment,
    exp8b_scaling_summary,
    exp8b_summary,
    load_qasper_distractors,
)
from plot_exp8b_figures import render
from run_exp5_tree_vs_pageindex import _billing, _json, _jsonl

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = "exp8b-hybrid-outline-v2"
SIZES = (1, 5, 20, 50)
EXP5_FORMAL = ROOT / "benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07"
EXP5_CACHE = ROOT / "benchmarks/runs/exp5-cache/cache.db"
EXP8_OFFLINE = ROOT / "benchmarks/evidence/exp8-hybrid-two-tier-2026-12-08-offline"
EXP8_LIVE = ROOT / "benchmarks/evidence/exp8-hybrid-two-tier-2026-12-08"
OFFLINE_OUTPUT = ROOT / "benchmarks/evidence/exp8b-hybrid-v2-2026-12-09-offline"
LIVE_OUTPUT = ROOT / "benchmarks/evidence/exp8b-hybrid-v2-2026-12-09"
OFFLINE_CACHE = ROOT / "benchmarks/runs/exp8b-offline-cache/cache.db"


def _paths(args: argparse.Namespace) -> None:
    default_out = LIVE_OUTPUT if args.mode == "live" else OFFLINE_OUTPUT
    default_cache = EXP5_CACHE if args.mode == "live" else OFFLINE_CACHE
    args.output_dir = (args.output_dir or default_out).resolve()
    args.cache_db = (args.cache_db or default_cache).resolve()
    data = (ROOT / "data").resolve()
    settings = args.settings_db.resolve()
    for path in (args.output_dir, args.cache_db):
        if path.is_relative_to(data) or path in {settings, settings.parent}:
            raise ValueError("Output and cache must be isolated from the application settings")
    protected = {
        EXP5_FORMAL.resolve(), EXP8_OFFLINE.resolve(), EXP8_LIVE.resolve(),
    }
    offline_uses_live_cache = args.mode == "offline" and args.cache_db == EXP5_CACHE.resolve()
    if args.output_dir in protected or offline_uses_live_cache:
        raise ValueError("Exp 8B must not write Exp 5 or Exp 8 evidence, or the Exp 5 live cache from offline")
    if args.mode == "offline" and args.output_dir == LIVE_OUTPUT.resolve():
        raise ValueError("Offline Exp 8B must not write the live Exp 8B evidence directory")


def _cases(args: argparse.Namespace, queries: list[dict]) -> list[dict]:
    if args.limit_per_category is None:
        return queries
    counts: Counter = Counter()
    chosen = []
    for case in queries:
        if counts[case["category"]] < args.limit_per_category:
            counts[case["category"]] += 1
            chosen.append(case)
    return chosen


def _implementation() -> str:
    files = [
        Path(__file__),
        Path(__file__).parent / "exp8b_hybrid.py",
        Path(__file__).parent / "exp8_hybrid.py",
        Path(__file__).parent / "plot_exp8b_figures.py",
        Path(__file__).parent / "plot_exp8_figures.py",
        *sorted(Path(__file__).parent.glob("exp5_*.py")),
        *(ROOT / "src/deltarag/engine" / name for name in (
            "service.py", "routed_retrieval.py", "retrieval.py", "diff_engine.py",
            "tree_diff.py", "change_retrieval.py",
        )),
    ]
    return sha256(b"".join(sha256(path.read_bytes()).digest() for path in files)).hexdigest()


def _artifact_hashes(directory: Path) -> dict[str, str]:
    hashes = {}
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.name != "manifest.json":
            hashes[path.name] = sha256(path.read_bytes()).hexdigest()
    return hashes


async def _execute(args, fixture, cases, sample, manifest) -> str:
    sources = [
        read_source(args.datasets, doc, revision)
        for doc in fixture["documents"] for revision in doc["versions"]
    ]
    distractors, errors = ([], [])
    if not args.skip_heterogeneous:
        distractors, errors = load_qasper_distractors(args.datasets)
    cache = Cache(args.cache_db)
    meter = Meter(cache, manifest["run_id"], args.budget_cny)
    experiment = Exp8BExperiment(meter, args.mode, sources)
    experiment.distractors = distractors
    experiment.distractor_errors = errors
    experiment.heterogeneous_sizes = [] if args.skip_heterogeneous else [17]
    status = "complete"
    try:
        _json(args.output_dir / "manifest.json", {**manifest, "status": "running"})
        meter.check_prior_spend()
        with tempfile.TemporaryDirectory(prefix="deltarag-exp8b-") as tmp:
            await experiment.run(
                Path(tmp), args.settings_db if args.mode == "live" else None,
                cases, args.scaling_sizes, sample,
            )
    except BudgetExceeded:
        status = "budget_exhausted"
    except BaseException:
        status = "failed"
        raise
    finally:
        try:
            out = args.output_dir
            billing, requests = _billing(meter, args.mode)
            summary = exp8b_summary(experiment.rows, experiment.ingestions)
            scaling = {
                **exp8b_scaling_summary(experiment.rows, args.scaling_sizes),
                "corpora": experiment.levels,
                "distractors": [
                    {"doc_id": source.doc_id, "pages": len(source.pages), "nodes": len(source.sections)}
                    for source in distractors
                ],
                "distractor_errors": errors,
            }
            _json(out / "summary.json", summary)
            _json(out / "scaling.json", scaling)
            _json(out / "billing.json", billing)
            _jsonl(out / "provider_requests.jsonl.gz", requests)
            _jsonl(out / "per_query.jsonl.gz", experiment.rows)
            _json(out / "manifest.json", {
                **manifest, "status": status, "result_rows": len(experiment.rows),
                "distractor_count": len(distractors),
            })
        finally:
            cache.close()
    if status == "complete":
        render(summary, scaling, out / "exp8b_pareto.pdf")
        manifest_path = out / "manifest.json"
        body = json.loads(manifest_path.read_text())
        body["artifacts_sha256"] = _artifact_hashes(out)
        _json(manifest_path, body)
    print(json.dumps({
        "status": status, "result_rows": len(experiment.rows),
        "verified": manifest["ground_truth"], "output_dir": str(args.output_dir),
        "mode": args.mode, "distractors": len(distractors),
    }))
    return status


async def run(args: argparse.Namespace) -> str:
    _paths(args)
    if args.budget_cny is None:
        args.budget_cny = 15.0 if args.mode == "live" else 0.0
    if not math.isfinite(args.budget_cny) or args.budget_cny < 0:
        raise ValueError("Budget must be finite and nonnegative")
    fixture = load_fixture(args.fixture)
    verified = verify_query_ground_truth(fixture, args.datasets)
    cases = _cases(args, fixture["queries"])
    sample = sample_for_scaling(
        fixture["queries"] if args.limit_per_category is None else cases, args.scaling_queries,
    )
    fingerprint = sha256(args.fixture.read_bytes()).hexdigest()
    run_id = sha256(repr((
        PROTOCOL, _implementation(), args.mode, str(args.output_dir), fingerprint,
        [query["id"] for query in cases], [query["id"] for query in sample],
        list(args.scaling_sizes), args.skip_heterogeneous, args.budget_cny,
    )).encode()).hexdigest()
    manifest = {
        "protocol": PROTOCOL,
        "mode": args.mode,
        "offline_simulation": args.mode == "offline",
        "run_id": run_id,
        "fixture_sha256": fingerprint,
        "implementation_sha256": _implementation(),
        "ground_truth": verified,
        "query_counts": dict(Counter(query["category"] for query in cases)),
        "scaling_sizes": list(args.scaling_sizes),
        "scaling_query_ids": [query["id"] for query in sample],
        "heterogeneous": {
            "enabled": not args.skip_heterogeneous,
            "requested_sizes": [] if args.skip_heterogeneous else [17],
            "scale_n_encoding": "1000 + actual document count",
            "background": "qasper-weak-holdout PDFs, not overlapping extracts",
            "clock": "distractor stamp 2020-01-01Z is not a disclosure time",
        },
        "arms": [BLENDED, OUTLINE, PAGEINDEX],
        "outline": {
            "doc_cap": DOC_CAP,
            "node_cap": None,
            "fields": ["node_id", "title", "page_span"],
            "page_policy": "bottom citation page, else best indexed text unit, else section start",
            "single_document_pool": "full outline even when bottom citations are empty",
            "multi_document_pool": "full outlines of the two bottom-routed documents, else abstain",
            "diff_path": "unchanged Exp 8 evolution shortlist",
            "basis": (
                "Document cap matches the Exp 5 PageIndex route cap. "
                "The outline is the zero-LLM bookmark skeleton. "
                "No question-specific lexicon is added."
            ),
        },
        "python": platform.python_version(),
        "pymupdf": pymupdf.VersionBind,
        "token_accounting": (
            "offline_token_proxy" if args.mode == "offline" else "provider_reported"
        ),
        "account_invoice_verified": False,
        "live_cache": str(EXP5_CACHE) if args.mode == "live" else None,
        "forbidden": "Do not describe offline proxy tokens as a model provider measurement.",
    }
    previous = args.output_dir / "manifest.json"
    if previous.exists() and json.loads(previous.read_text()).get("run_id") != run_id:
        raise ValueError("Output directory contains a different Exp 8B run")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.cache_db.parent.mkdir(parents=True, exist_ok=True)
    with args.cache_db.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return await _execute(args, fixture, cases, sample, manifest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "live"), required=True)
    parser.add_argument("--settings-db", type=Path, default=ROOT / "data/deltarag.db")
    parser.add_argument(
        "--fixture", type=Path, default=ROOT / "benchmarks/fixtures/exp5-livingdoc-queries.json",
    )
    parser.add_argument("--datasets", type=Path, default=ROOT / "benchmarks/datasets")
    parser.add_argument("--cache-db", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--budget-cny", type=float)
    parser.add_argument("--scaling-sizes", type=int, choices=SIZES, nargs="+", default=list(SIZES))
    parser.add_argument("--scaling-queries", type=int, default=10)
    parser.add_argument("--limit-per-category", type=int)
    parser.add_argument("--skip-heterogeneous", action="store_true")
    args = parser.parse_args()
    args.scaling_sizes = sorted(set(args.scaling_sizes))
    if args.scaling_queries < 1 or (
        args.limit_per_category is not None and args.limit_per_category < 1
    ):
        parser.error("Sample sizes must be positive")
    raise SystemExit(0 if asyncio.run(run(args)) == "complete" else 2)


if __name__ == "__main__":
    main()
