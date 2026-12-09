"""Ingest the five admitted SEC restatements and probe look-ahead, ghosts, and arm identity.

The run is draft_only. It does not edit the v1 catalog. Embeddings are the local
mock model, so this process records no provider invoice.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from livingdocbench_sec_restatement import ARMS, arm_identity, load_admitted, run_arm

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "benchmarks/fixtures/livingdocbench-v2-sec-admitted-2026-12-09.json"
DATASETS = ROOT / "benchmarks"
OUTPUT = ROOT / "benchmarks/evidence/livingdocbench-v2-sec-2026-12-09"


def _json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _public_row(row: dict) -> dict:
    item = dict(row)
    item.pop("snapshot", None)
    return item


async def execute(fixture: Path, datasets: Path, output: Path) -> dict:
    pairs, texts = load_admitted(fixture, datasets)
    results = {}
    with TemporaryDirectory(prefix="deltarag-sec-restatement-") as tmp:
        root = Path(tmp)
        for arm in ARMS:
            results[arm] = await run_arm(root / arm, arm, pairs, texts)
    identity = arm_identity(results)
    incremental = results["incremental"]["pairs"]
    summary = {
        "benchmark": "LivingDocBench v2 SEC restatement",
        "draft_only": True,
        "formal_truth": False,
        "blind_review_admission": False,
        "pdf_moddate_used": False,
        "embedder": "mock",
        "llm_tokens": 0,
        "account_invoice_verified": False,
        "clock": (
            "valid_from is the fiscal report day at UTC midnight, date precision. "
            "tx time is the filing's data.sec.gov acceptanceDateTime, frozen as the commit clock. "
            "Acceptance is not a dissemination time."
        ),
        "pairs": len(pairs),
        "look_ahead_restated_leaks": sum(row["look_ahead"]["restated_visible"] for row in incremental),
        "look_ahead_previous_hits": sum(row["look_ahead"]["previous_visible"] for row in incremental),
        "current_restated_hits": sum(row["current"]["restated_visible"] for row in incremental),
        "current_superseded_v1_visible": sum(
            row["current"]["superseded_v1_hashes_visible"] for row in incremental
        ),
        "clock_match_failures": sum(
            not all(row["clock_matches_acceptance"].values()) for row in incremental
        ),
        "arm_identity_failures": sum(not row["passed"] for row in identity),
        "incremental_v2": [
            {
                "doc_id": row["doc_id"],
                "reuse_ratio": row["v2"]["reuse_ratio"],
                "write_amplification": row["v2"]["write_amplification"],
                "inserted": row["v2"]["inserted"],
                "expired": row["v2"]["expired"],
                "reused": row["v2"]["reused"],
                "llm_tokens_used": row["v2"]["llm_tokens_used"],
                "look_ahead_restated_visible": row["look_ahead"]["restated_visible"],
                "look_ahead_previous_visible": row["look_ahead"]["previous_visible"],
                "current_restated_visible": row["current"]["restated_visible"],
                "current_previous_visible": row["current"]["previous_visible"],
                "superseded_v1_hashes_visible": row["current"]["superseded_v1_hashes_visible"],
            }
            for row in incremental
        ],
    }
    output.mkdir(parents=True, exist_ok=True)
    _json(output / "restatement.json", {
        "summary": summary,
        "identity": [{key: value for key, value in row.items() if key != "snapshot"} for row in identity],
        "arms": {
            arm: [_public_row(row) for row in payload["pairs"]]
            for arm, payload in results.items()
        },
    })
    manifest = {
        "protocol": "livingdocbench-v2-sec-restatement",
        "draft_only": True,
        "formal_truth": False,
        "python": platform.python_version(),
        "fixture_sha256": sha256(fixture.read_bytes()).hexdigest(),
        "status": "complete",
        "summary": summary,
    }
    body = (output / "restatement.json").read_bytes()
    manifest["artifacts_sha256"] = {"restatement.json": sha256(body).hexdigest()}
    _json(output / "restatement-manifest.json", manifest)
    print(json.dumps({
        "status": "complete",
        "leaks": summary["look_ahead_restated_leaks"],
        "previous_hits": summary["look_ahead_previous_hits"],
        "restated_hits": summary["current_restated_hits"],
        "ghosts": summary["current_superseded_v1_visible"],
        "arm_failures": summary["arm_identity_failures"],
        "clock_failures": summary["clock_match_failures"],
    }))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    asyncio.run(execute(args.fixture, args.datasets, args.output))


if __name__ == "__main__":
    main()
