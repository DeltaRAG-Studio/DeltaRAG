"""Verify the LivingDocBench v1 corpus or generate its offline scorecard."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from livingdocbench_registry import (
    BENCHMARKS,
    CATALOG,
    DATASETS,
    Catalog,
    FrozenDocument,
    digest,
    load_catalog,
    verify_local,
)
from livingdocbench_scorecard import EXP6_REPORTS, compile_dimensions, read_exp6

EXPERIMENT_FIXTURE = BENCHMARKS / "fixtures/exp5-livingdoc-queries.json"
ROOT = BENCHMARKS.parent


def _validate_exp5_subset(catalog: Catalog, fixture: dict) -> None:
    required_fields = ("path", "version", "pages", "sha256", "valid_from", "known_from")
    registered = {
        (doc.doc_id, version.version): version.model_dump(mode="json", include=set(required_fields))
        for doc in catalog.documents
        if isinstance(doc, FrozenDocument)
        for version in doc.versions
    }
    for doc in fixture["documents"]:
        for version in doc["versions"]:
            pins = {key: version[key] for key in required_fields}
            if registered.get((doc["doc_id"], version["version"])) != pins:
                raise ValueError(f"Exp 5 fixture is not pinned by the registry: {version['path']}")


async def _run_offline(datasets: Path, *, stage0_repeat: int) -> tuple[dict, dict, dict]:
    from run_exp5_tree_vs_pageindex import run as run_exp5
    from run_stage0 import run as run_stage0

    with TemporaryDirectory(prefix="livingdocbench-v1-") as temp:
        work = Path(temp)
        output = work / "exp5"
        stage0 = await run_stage0(
            argparse.Namespace(public=True, repeat=stage0_repeat),
            work,
            datasets=datasets,
            local_only=True,
        )
        status = await run_exp5(
            argparse.Namespace(
                mode="offline",
                lab_tree_diff=True,
                output_dir=output,
                cache_db=work / "cache.db",
                datasets=datasets,
                fixture=EXPERIMENT_FIXTURE,
                settings_db=work / "unused-settings.db",
                budget_cny=0.0,
                limit_per_category=None,
                scaling_sizes=[1],
                scaling_queries=1,
            )
        )
        exp5 = json.loads((output / "summary.json").read_bytes())
        manifest = json.loads((output / "manifest.json").read_bytes())
        billing = json.loads((output / "billing.json").read_bytes())
        if status != "complete" or billing["request_count"] != 0:
            raise RuntimeError("Exp 5 offline execution is incomplete or attempted a provider call")
        return stage0, exp5, manifest


def _write_result(output: Path | None, result: dict) -> None:
    data = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if output is None:
        print(data, end="")
        return
    output = output.resolve()
    if output.is_relative_to(ROOT / "data") or output == ROOT / "docs/RESEARCH_PAPER_PLAN.md":
        raise ValueError("Output must be isolated from application data and the research plan")
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as temp:
        path = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            os.replace(path, output)
        finally:
            path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--verify-local", action="store_true", help="Check local pinned PDFs.")
    operation.add_argument("--mode", choices=("offline",), help="Run local scorecard workloads.")
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--stage0-repeat", type=int, default=1)
    parser.add_argument("--output", type=Path, help="Write an atomic JSON file. Default: stdout.")
    args = parser.parse_args()
    if args.stage0_repeat < 1:
        parser.error("--stage0-repeat must be positive")
    try:
        catalog = load_catalog(args.catalog)
        verification = verify_local(catalog, args.datasets)
        result = {
            "schema_version": 1,
            "benchmark": "LivingDocBench v1",
            "report": "LivingDocBench v1 Scorecard",
            "mode": "verify_local" if args.verify_local else "offline",
            "catalog_sha256": digest(args.catalog),
            "verification": verification,
        }
        if args.mode == "offline" and verification["ok"]:
            fixture = json.loads(EXPERIMENT_FIXTURE.read_bytes())
            _validate_exp5_subset(catalog, fixture)
            exp6, evidence = read_exp6()
            with redirect_stdout(sys.stderr):
                stage0, exp5_result, exp5_manifest = asyncio.run(
                    _run_offline(args.datasets.resolve(), stage0_repeat=args.stage0_repeat)
                )
            failures = [row for row in stage0["checks"] if not row["passed"]]
            result["evidence"] = {
                "stage0": {
                    "mode": "rerun_offline",
                    "environment": stage0["environment"],
                    "checks": len(stage0["checks"]),
                    "failures": failures,
                },
                "exp5": {
                    "mode": "rerun_offline_simulation",
                    "ground_truth": exp5_manifest["ground_truth"],
                    "fixture_sha256": exp5_manifest["fixture_sha256"],
                    "implementation_sha256": exp5_manifest["implementation_sha256"],
                    "query_counts": exp5_manifest["query_counts"],
                    "result_rows": exp5_manifest["result_rows"],
                },
                "exp6": evidence,
            }
            result["dimensions"] = compile_dimensions(stage0, exp5_result, exp6)
            visual = exp6[EXP6_REPORTS[1]]
            result["supplemental"] = {
                "exp6_frozen_visual_dilution": {
                    "query_rows": visual["queries"],
                    "rerank_enabled": visual["rerank_enabled"],
                    "dilutions": visual["dilutions"],
                }
            }
            result["status"] = "complete_with_failed_checks" if failures else "complete"
        else:
            result["status"] = "verified" if verification["ok"] else "invalid_local_corpus"
        _write_result(args.output, result)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f"LivingDocBench: {exc}", file=sys.stderr)
        return 1
    return int(result["status"] not in {"verified", "complete"})


if __name__ == "__main__":
    raise SystemExit(main())
