"""Order-controlled repeat runs of the three indexing arms, plus a parser control.

Exp 7A recorded one wall time per arm, in a fixed order (rebuild, parse_cache,
incremental). The per-family ``extra_parse`` the Exp 9 budget derived from those runs is
therefore confounded: the same 696-page PDF parses in 35.9 s under one arm and 61.8 s under
another *within the same family*, which cannot be a property of the incremental mechanism.
Reading the ingest path confirms it, since ``diff_engine`` times exactly one parse of the new
file and takes the previous edition's structure from stored lineage rather than re-reading it.

This module reruns the arms several times per family in a fresh temporary store, shuffling the
arm order each round, and separately times raw PyMuPDF extraction on both editions of every
family in shuffled order. It reports medians, spread and the incremental-minus-rebuild wall
delta with a bootstrap interval, so the cost track can use an order-controlled number instead
of a single-shot difference.

Local only: mock embeddings, SQLite, no network, no paid calls.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import sys
import time
from datetime import UTC
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
sys.path.insert(0, str(BENCH))

from livingdocbench_acquired import BENCHMARKS
from run_livingdocbench_scale_eval import FAMILY_SCENARIOS, _run_arm

FIXTURE = BENCHMARKS / "fixtures/livingdocbench-acquired-batch-2026-12-08.json"
DATASETS = BENCHMARKS / "datasets"
OUT = ROOT / "benchmarks/evidence/exp9-timing-repeats-2026-12-12"
ARMS = ("rebuild", "parse_cache", "incremental")


def _resolve(manifest: Path, datasets: Path, only: set[str] | None) -> list[dict]:
    payload = json.loads(manifest.read_text())
    families = []
    for family in payload["families"]:
        if only and family["family"] not in only:
            continue
        paths = [datasets / snapshot["path"] for snapshot in family["snapshots"]]
        missing = [path for path in paths if not path.exists()]
        if missing:
            raise FileNotFoundError(f"{family['family']}: {missing[0]} is not on disk")
        families.append({"family": family["family"], "paths": paths})
    return families


def _metrics(values: list[float]) -> dict:
    ordered = sorted(values)
    spread = statistics.quantiles(ordered, n=4) if len(ordered) >= 2 else [ordered[0], ordered[0],
                                                                          ordered[0]]
    return {
        "n": len(values),
        "median": round(statistics.median(ordered), 3),
        "min": round(ordered[0], 3),
        "max": round(ordered[-1], 3),
        "iqr": round(spread[2] - spread[0], 3),
        "cv": round(statistics.stdev(ordered) / statistics.mean(ordered), 4)
        if len(ordered) > 1 and statistics.mean(ordered) else None,
        "values": [round(value, 3) for value in values],
    }


def _boot_delta(rebuild: list[float], incremental: list[float], draws: int, seed: int) -> dict:
    """Percentile bootstrap of the difference in medians; independent resampling per arm."""
    rng = random.Random(seed)
    deltas = []
    for _ in range(draws):
        reb = [rng.choice(rebuild) for _ in rebuild]
        inc = [rng.choice(incremental) for _ in incremental]
        deltas.append(statistics.median(inc) - statistics.median(reb))
    ordered = sorted(deltas)
    low, high = ordered[int(0.025 * draws)], ordered[int(0.975 * draws) - 1]
    return {"median_delta": round(statistics.median(ordered), 1),
            "ci95": [round(low, 1), round(high, 1)],
            "excludes_zero": low > 0 or high < 0}


def _parser_control(paths: list[Path], repeats: int, rng: random.Random) -> dict:
    """Time raw text extraction per edition in shuffled order.

    Nothing from DeltaRAG is involved: this is the floor cost a parse can have, and its spread
    across shuffled repeats bounds how much of an arm delta can be attributed to the parser.
    """
    units = [(edition, path) for edition, path in zip(("v1", "v2"), paths, strict=True)]
    samples: dict[str, list[dict]] = {edition: [] for edition, _ in units}
    for round_index in range(repeats):
        order = list(units)
        rng.shuffle(order)
        for edition, path in order:
            started = time.perf_counter()
            with pymupdf.open(path) as pdf:
                chars = sum(len(page.get_text()) for page in pdf)
                page_count = pdf.page_count
            samples[edition].append({
                "round": round_index,
                "ms": round((time.perf_counter() - started) * 1000.0, 1),
                "chars": chars,
                "pages": page_count,
            })
    return {
        "extract_ms": {edition: _metrics([row["ms"] for row in rows])
                       for edition, rows in samples.items()},
        "chars_per_page": {edition: round(rows[-1]["chars"] / rows[-1]["pages"], 1)
                           for edition, rows in samples.items()},
        "order_effect": {
            edition: round(rows[-1]["ms"] - rows[0]["ms"], 1) for edition, rows in samples.items()
        },
    }


async def _family_runs(entry: dict, scenario: dict, repeats: int,
                       rng: random.Random) -> dict:
    family, paths = entry["family"], entry["paths"]
    rounds: list[dict] = []
    for round_index in range(repeats):
        order = list(ARMS)
        rng.shuffle(order)
        for arm in order:
            with TemporaryDirectory(prefix=f"exp9-{family}-{arm}-") as tmp:
                result, _ = await _run_arm(Path(tmp), family, arm, paths, scenario, [], False)
            v2 = result["ingest"][1]
            timings = v2["diff"]["timings"]
            rounds.append({
                "round": round_index,
                "order_index": order.index(arm),
                "arm": arm,
                "wall_ms": round(v2["wall_ms"], 1),
                "embedded_items": v2["embedded_items"],
                "timings": {name: round(timings[name], 1) for name in
                            ("parse_ms", "diff_ms", "align_ms", "embed_ms", "commit_ms")},
            })
            print(f"    [{family}] round {round_index + 1}/{repeats} {arm}"
                  f" (position {order.index(arm) + 1}) wall={v2['wall_ms']:.0f}ms",
                  file=sys.stderr, flush=True)
    summary = {}
    for arm in ARMS:
        rows = [row for row in rounds if row["arm"] == arm]
        summary[arm] = {
            "wall_ms": _metrics([row["wall_ms"] for row in rows]),
            "stages": {name: _metrics([row["timings"][name] for row in rows])
                       for name in ("parse_ms", "diff_ms", "align_ms", "embed_ms", "commit_ms")},
            "by_order": {row["order_index"]: row["wall_ms"] for row in rows},
        }
    delta = _boot_delta([row["wall_ms"] for row in rounds if row["arm"] == "rebuild"],
                        [row["wall_ms"] for row in rounds if row["arm"] == "incremental"],
                        draws=4000, seed=abs(hash(family)) % 10000)
    return {
        "family": family,
        "repeats": repeats,
        "rounds": rounds,
        "arms": summary,
        "incremental_minus_rebuild_wall_ms": delta,
        "parse_control": _parser_control(paths, max(repeats, 5), rng),
    }


def _scenario(family: str) -> dict:
    spec = FAMILY_SCENARIOS[family]
    return {"title": spec["title"], "valid_times_utc": spec["valid_times_utc"],
            "probes": spec["probes"]}


async def run(manifest: Path, datasets: Path, only: set[str] | None, repeats: int,
              seed: int) -> dict:
    rng = random.Random(seed)
    families = _resolve(manifest, datasets, only)
    rng.shuffle(families)
    results = []
    for entry in families:
        print(f"  family {entry['family']} ({repeats} rounds)", file=sys.stderr, flush=True)
        results.append(await _family_runs(entry, _scenario(entry["family"]), repeats, rng))
    detail = []
    for row in results:
        stages = row["arms"]
        detail.append({
            "family": row["family"],
            "repeats": row["repeats"],
            "rebuild_wall_ms": stages["rebuild"]["wall_ms"]["median"],
            "incremental_wall_ms": stages["incremental"]["wall_ms"]["median"],
            "wall_delta": row["incremental_minus_rebuild_wall_ms"],
            "parse": {arm: stages[arm]["stages"]["parse_ms"] for arm in ARMS},
            "diff_plus_align": {
                arm: round(stages[arm]["stages"]["diff_ms"]["median"]
                           + stages[arm]["stages"]["align_ms"]["median"], 1)
                for arm in ARMS},
            "commit": {arm: stages[arm]["stages"]["commit_ms"] for arm in ARMS},
            "parser_extract": row["parse_control"]["extract_ms"],
            "parser_order_effect_ms": row["parse_control"]["order_effect"],
        })
    parse_cv = [row["parse"]["incremental"]["cv"] for row in detail
                if row["parse"]["incremental"]["cv"] is not None]
    return {
        "schema_version": 1,
        "experiment": "exp9-timing-repeats",
        "status": "draft_only",
        "formal_truth": False,
        "paid_api_calls": 0,
        "embedding": "mock",
        "storage": "SQLite",
        "parser": "PyMuPDF",
        "seed": seed,
        "design": {
            "arms": list(ARMS),
            "repeat_unit": "one full v1->v2 ingest of the family into a fresh store",
            "order": "arm order shuffled per round; shuffled again across families",
            "reported": "median of per-round v2 wall and stage timings, with IQR and CV",
            "delta": "percentile bootstrap of median(incremental) - median(rebuild)",
        },
        "families": detail,
        "rounds": results,
        "reading": [
            ("The same PDF parses at very different costs within one family, so a single-shot "
             "arm difference cannot identify a mechanism."),
            ("The incremental arm never re-reads the previous edition: diff_engine times one "
             "parse of the new file and takes the old structure from stored lineage."),
            ("Parser-only repeats bound how much of any arm delta the parser alone can explain."),
        ],
        "parse_cv_median": round(statistics.median(parse_cv), 4) if parse_cv else None,
    }


def _display(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=FIXTURE)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--families", nargs="*", default=None)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20261212)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    started = time.perf_counter()
    payload = asyncio.run(run(args.manifest, args.datasets,
                              set(args.families) if args.families else None,
                              args.repeats, args.seed))
    payload["wall_seconds"] = round(time.perf_counter() - started, 1)
    payload["seed_note"] = "order and family sequence drawn from --seed"
    payload["generated_at_utc"] = __import__("datetime").datetime.now(UTC).isoformat()
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / "repeats.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    for row in payload["families"]:
        delta = row["wall_delta"]
        print(f"{row['family']:<32} rebuild {row['rebuild_wall_ms']:>9.0f} ms  "
              f"incremental {row['incremental_wall_ms']:>9.0f} ms  "
              f"delta {delta['median_delta']:>8.0f} ms  CI {delta['ci95']}")
    print(f"written {_display(target)} in {payload['wall_seconds']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
