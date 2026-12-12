"""Run the frozen Exp 5 DeltaRAG / PageIndex-style versioned retrieval benchmark."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import gzip
import json
import math
import os
import platform
import tempfile
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

import pymupdf
from exp5_corpus import read_source
from exp5_ground_truth import load_fixture, verify_query_ground_truth
from exp5_meter import PRICE_SOURCE, RATES, BudgetExceeded, Cache, Meter
from exp5_metrics import scaling_summary, summarize
from exp5_run import Experiment, sample_for_scaling

ROOT = Path(__file__).resolve().parents[1]
FORMAL = ROOT / "benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07"
DEFAULT_CACHE = ROOT / "benchmarks/runs/exp5-cache/cache.db"
OFFLINE_OUTPUT = Path("/tmp/exp5-offline-smoke")
PROTOCOL = "exp5-2"
SIZES = (1, 5, 20, 50)


def _atomic(path: Path, payload: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(payload)
            temp.close()
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def _json(path: Path, content: dict) -> None:
    _atomic(path, (json.dumps(content, indent=2, ensure_ascii=False) + "\n").encode())


def _jsonl(path: Path, records: list[dict]) -> None:
    data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records)
    _atomic(path, gzip.compress(data.encode(), mtime=0))


def _billing(meter: Meter, mode: str) -> tuple[dict, list[dict]]:
    rows = meter.rows()
    groups = defaultdict(list)
    for row in rows:
        groups[row["model"]].append(row)
    models = {
        model: {
            "http_requests": len(items), "prompt_tokens": sum(r["prompt_tokens"] or 0 for r in items),
            "completion_tokens": sum(r["completion_tokens"] or 0 for r in items),
            "estimated_cny": sum(r.get("estimated_cny", 0) for r in items),
            "unconfirmed_requests": sum(r["state"] in {"reserved", "unconfirmed", "invalid_usage"} for r in items),
        }
        for model, items in groups.items()
    }
    return {
        "mode": mode, "limit_cny": meter.limit / 1_000_000_000, "by_model": models,
        "estimated_cny": sum(r.get("estimated_cny", 0) for r in rows),
        "held_and_reconciled_cny": sum(r["held_cny"] for r in rows),
        "request_count": len(rows),
        "attribution": "Provider charges counted once here; arm comparisons price equivalent requests.",
        "rates_cny_per_million": RATES, "public_rate_source": PRICE_SOURCE,
        "embedding_text_cny_per_million": 0.7,
        "price_basis": "Published busy-hour rates without prompt-cache, discount or free-tier credits.",
        "account_invoice_verified": False,
    }, rows


def _paths(args: argparse.Namespace) -> None:
    args.output_dir = (args.output_dir or (FORMAL if args.mode == "live" else OFFLINE_OUTPUT)).resolve()
    args.cache_db = (args.cache_db or (
        DEFAULT_CACHE if args.mode == "live" else args.output_dir.parent / (args.output_dir.name + "-cache") / "cache.db"
    )).resolve()
    data = (ROOT / "data").resolve()
    settings = args.settings_db.resolve()
    for path in (args.output_dir, args.cache_db):
        if path.is_relative_to(data) or path in {settings, settings.parent}:
            raise ValueError("Output and cache must be isolated from the application settings")
    if args.mode == "offline" and any(
        path.is_relative_to(FORMAL.resolve()) or path == DEFAULT_CACHE.resolve()
        for path in (args.output_dir, args.cache_db)
    ):
        raise ValueError("Offline runs must use offline output and cache paths")
    protected = {
        settings, (settings.parent / ".master.key").resolve(),
        (data / "deltarag.db").resolve(), (data / ".master.key").resolve(),
    }
    destinations = [args.cache_db, args.cache_db.with_suffix(".lock")]
    destinations.extend(Path(str(args.cache_db) + suffix) for suffix in ("-shm", "-wal"))
    destinations.extend(args.output_dir / name for name in (
        "manifest.json", "summary.json", "per_query.jsonl.gz", "scaling.json",
        "billing.json", "provider_requests.jsonl.gz",
    ))
    if any(
        path.resolve() in protected or (
            path.exists() and any(p.exists() and path.samefile(p) for p in protected)
        )
        for path in destinations
    ):
        raise ValueError("A benchmark destination aliases the settings database or master key")


def _cases(args: argparse.Namespace, queries: list[dict]) -> list[dict]:
    if args.limit_per_category is None:
        return queries
    counts: Counter = Counter()
    out = []
    for case in queries:
        category = case["category"]
        if counts[category] < args.limit_per_category:
            counts[category] += 1
            out.append(case)
    return out


async def run(args: argparse.Namespace) -> str:
    _paths(args)
    lab_tree_diff = getattr(args, "lab_tree_diff", False)
    intent_routing = getattr(args, "intent_routing", False)
    fixture = load_fixture(args.fixture)
    verified = verify_query_ground_truth(fixture, args.datasets)
    cases = _cases(args, fixture["queries"])
    sample = sample_for_scaling(
        fixture["queries"] if args.limit_per_category is None else cases, args.scaling_queries,
    )
    fingerprint = sha256(args.fixture.read_bytes()).hexdigest()
    study_files = [
        Path(__file__), *sorted(Path(__file__).parent.glob("exp5_*.py")),
        *(ROOT / "src/deltarag/engine" / name for name in (
            "service.py", "routed_retrieval.py", "retrieval.py", "diff_engine.py", "tree_diff.py",
            "change_retrieval.py",
        )),
    ]
    implementation = sha256(b"".join(sha256(p.read_bytes()).digest() for p in study_files)).hexdigest()
    run_id = sha256(repr((
        PROTOCOL, implementation, args.mode, args.output_dir, fingerprint, [q["id"] for q in cases],
        [q["id"] for q in sample], args.scaling_sizes, lab_tree_diff, intent_routing,
    )).encode()).hexdigest()
    manifest = {
        "protocol": PROTOCOL, "mode": args.mode, "run_id": run_id, "fixture_sha256": fingerprint,
        "implementation_sha256": implementation,
        "ground_truth": verified, "documents": fixture["documents"],
        "query_counts": dict(Counter(q["category"] for q in cases)),
        "scaling_sizes": args.scaling_sizes, "scaling_query_ids": [q["id"] for q in sample],
        "rerank_candidate_budget": 8, "citation_budget": 5, "python": platform.python_version(),
        "pymupdf": pymupdf.VersionBind,
        "pageindex_baseline": "PageIndex-style adapter using PDF bookmarks, per-node LLM summaries and no vectors",
        "snapshot_basis": (
            "Dates define the logical revision replay. The pinned NIST draft PDFs include retrospective "
            "withdrawal sheets, retained as traps. PIT gold citations use draft body pages."
        ),
        "paper_metrics": "Exact physical-page citations for retrieval; diff queries scored on change F1.",
        "native_pipeline": (
            "Both systems start from the same PyMuPDF blocks and bookmarks. The DeltaRAG side uses "
            "upsert_parsed, the native Merkle builder and routed_search. PDF parsing and page skipping "
            "are outside the timed ingestion stages."
        ),
        "latency_basis": (
            "Observed end-to-end wall time plus original provider service time for replayed HTTP requests. "
            "The individual row also retains the actual observed wall time."
        ),
        "offline_simulation": args.mode == "offline",
        "lab_tree_diff": lab_tree_diff,
        "intent_routing": intent_routing,
        "scaling_corpus": (
            "Nested extracts from the five final PDFs overlap their source pages. "
            "At N=1 the corpus is target-conditioned and the retrieval request has no document selector."
        ),
        "resume": "Same output directory, fixture, scale and sample flags reuse checkpoints and the spent budget ledger.",
    }
    previous = args.output_dir / "manifest.json"
    if previous.exists() and json.loads(previous.read_text())["run_id"] != run_id:
        raise ValueError("Output directory contains a different Exp 5 experiment")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.cache_db.parent.mkdir(parents=True, exist_ok=True)
    with args.cache_db.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return await _execute(args, fixture, cases, sample, manifest)


async def _execute(args, fixture, cases, sample, manifest) -> str:
    sources = [
        read_source(args.datasets, doc, revision)
        for doc in fixture["documents"] for revision in doc["versions"]
    ]
    cache = Cache(args.cache_db)
    meter = Meter(cache, manifest["run_id"], args.budget_cny)
    experiment = Experiment(
        meter, args.mode, sources, lab_tree_diff=manifest["lab_tree_diff"],
        intent_routing=manifest["intent_routing"],
    )
    status = "complete"
    try:
        _json(args.output_dir / "manifest.json", {**manifest, "status": "running"})
        meter.check_prior_spend()
        with tempfile.TemporaryDirectory(prefix="deltarag-exp5-") as tmp:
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
            scale = scaling_summary(experiment.rows, args.scaling_sizes)
            _json(out / "summary.json", summarize(experiment.rows, experiment.ingestions))
            _json(out / "scaling.json", {**scale, "corpora": experiment.levels})
            _json(out / "billing.json", billing)
            _jsonl(out / "provider_requests.jsonl.gz", requests)
            _jsonl(out / "per_query.jsonl.gz", experiment.rows)
            _json(out / "manifest.json", {**manifest, "status": status, "result_rows": len(experiment.rows)})
        finally:
            cache.close()
    print(json.dumps({"status": status, "result_rows": len(experiment.rows),
                      "verified": manifest["ground_truth"], "output_dir": str(args.output_dir)}))
    return status


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "live"), required=True)
    parser.add_argument("--settings-db", type=Path, default=ROOT / "data/deltarag.db")
    parser.add_argument("--fixture", type=Path, default=ROOT / "benchmarks/fixtures/exp5-livingdoc-queries.json")
    parser.add_argument("--datasets", type=Path, default=ROOT / "benchmarks/datasets")
    parser.add_argument("--cache-db", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--budget-cny", type=float, default=15.0)
    parser.add_argument("--scaling-sizes", type=int, choices=SIZES, nargs="+", default=list(SIZES))
    parser.add_argument("--scaling-queries", type=int, default=10)
    parser.add_argument("--limit-per-category", type=int)
    parser.add_argument("--intent-routing", action="store_true", help="Compare experimental query-intent routing.")
    args = parser.parse_args()
    args.scaling_sizes = sorted(set(args.scaling_sizes))
    if args.scaling_queries < 1 or (args.limit_per_category is not None and args.limit_per_category < 1):
        parser.error("Sample sizes must be positive")
    if not math.isfinite(args.budget_cny) or args.budget_cny < 0:
        parser.error("Budget must be finite and nonnegative")
    raise SystemExit(0 if asyncio.run(run(args)) == "complete" else 2)


if __name__ == "__main__":
    main()
