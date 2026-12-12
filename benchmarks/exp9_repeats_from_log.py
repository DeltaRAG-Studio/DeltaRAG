"""Rebuild repeat-run evidence from the run log when the process dies at the end.

`exp9_timing_repeats.py` prints every arm's stage timings before it moves on, so a crash during
the final cleanup does not destroy the measurements: the log is the record. This module parses
those lines back into the same shaped evidence the live run would have written, and says so in
the payload, so nobody mistakes a reconstruction for a clean write.

The one thing it cannot recover is the parser-only control, which never printed per sample; the
payload therefore omits `parser_extract` and marks that field unavailable rather than inventing
a number.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
sys.path.insert(0, str(BENCH))

from exp9_timing_repeats import ARMS, _boot_delta, _metrics

DETAIL = re.compile(
    r"\[(?P<family>[^\]]+?)/(?P<arm>rebuild|parse_cache|incremental)\] v2: wall=(?P<wall>\d+)ms "
    r"\(parse=(?P<parse>\d+) diff=(?P<diff>\d+) align=(?P<align>\d+) embed=(?P<embed>\d+) "
    r"commit=(?P<commit>\d+)\)"
)
MARKER = re.compile(
    r"\[(?P<family>[^\]]+?)\] round (?P<round>\d+)/(?P<repeats>\d+) (?P<arm>rebuild|parse_cache|"
    r"incremental) \(position (?P<position>\d+)\) wall=(?P<wall>\d+)ms"
)


def parse(log: Path) -> tuple[list[dict], dict]:
    rounds: list[dict] = []
    pending: dict | None = None
    repeats_seen: set[int] = set()
    crashed: dict | None = None
    for line in log.read_text(errors="ignore").splitlines():
        detail = DETAIL.search(line)
        if detail:
            pending = {
                "family": detail["family"],
                "arm": detail["arm"],
                "wall_ms": float(detail["wall"]),
                "timings": {name: float(detail[name])
                            for name in ("parse", "diff", "align", "embed", "commit")},
            }
            continue
        marker = MARKER.search(line)
        if marker and pending and pending["family"] == marker["family"] \
                and pending["arm"] == marker["arm"]:
            rounds.append({
                "round": int(marker["round"]) - 1,
                "order_index": int(marker["position"]) - 1,
                "arm": pending["arm"],
                "wall_ms": pending["wall_ms"],
                "timings": pending["timings"],
                "family": pending["family"],
                "recovered_from_marker": True,
            })
            repeats_seen.add(int(marker["repeats"]))
            pending = None
    if pending:
        crashed = pending
    meta = {"repeats": max(repeats_seen) if repeats_seen else None,
            "incomplete_arm": crashed}
    return rounds, meta


def build(rounds: list[dict], meta: dict) -> dict:
    families = sorted({row["family"] for row in rounds})
    detail = []
    for family in families:
        rows = [row for row in rounds if row["family"] == family]
        arms = {}
        for arm in ARMS:
            arm_rows = [row for row in rows if row["arm"] == arm]
            arms[arm] = {
                "wall_ms": _metrics([row["wall_ms"] for row in arm_rows]),
                "stages": {f"{name}_ms": _metrics([row["timings"][name] for row in arm_rows])
                           for name in ("parse", "diff", "align", "embed", "commit")},
                "by_order": {row["order_index"]: row["wall_ms"] for row in arm_rows},
            }
        delta = _boot_delta([row["wall_ms"] for row in rows if row["arm"] == "rebuild"],
                            [row["wall_ms"] for row in rows if row["arm"] == "incremental"],
                            draws=4000, seed=abs(hash(family)) % 10000)
        detail.append({
            "family": family,
            "repeats": max(row["round"] for row in rows) + 1,
            "arms": arms,
            "incremental_minus_rebuild_wall_ms": delta,
            "rebuild_wall_ms": arms["rebuild"]["wall_ms"]["median"],
            "incremental_wall_ms": arms["incremental"]["wall_ms"]["median"],
            "wall_delta": delta,
            "parse": {arm: arms[arm]["stages"]["parse_ms"] for arm in ARMS},
            "commit": {arm: arms[arm]["stages"]["commit_ms"] for arm in ARMS},
            "parser_extract": None,
            "parser_order_effect_ms": None,
            "arms_recorded": {arm: len([row for row in rows if row["arm"] == arm])
                              for arm in ARMS},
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
        "provenance": {
            "reconstructed": True,
            "reason": ("the live run aborted during temporary-directory cleanup after the last "
                       "arm, before writing its payload; every arm had already printed its stage "
                       "timings, which is what this file is rebuilt from"),
            "source": "benchmarks/evidence/exp9-timing-repeats-2026-12-12/run.log",
            "missing": (f"one arm ({meta['incomplete_arm']['family']}/"
                        f"{meta['incomplete_arm']['arm']}) finished its measurements but has no "
                        f"round marker" if meta["incomplete_arm"] else "none"),
            "parser_control": "unavailable in a reconstructed payload",
        },
        "design": {
            "arms": list(ARMS),
            "repeat_unit": "one full v1->v2 ingest of the family into a fresh store",
            "order": "arm order shuffled per round; shuffled again across families",
            "reported": "median of per-round v2 wall and stage timings, with IQR and CV",
            "delta": "percentile bootstrap of median(incremental) - median(rebuild)",
        },
        "families": detail,
        "rounds": [{"family": family,
                    "rounds": [row for row in rounds if row["family"] == family]}
                   for family in families],
        "parse_cv_median": round(statistics.median(parse_cv), 4) if parse_cv else None,
        "reading": [
            ("The same PDF parses at very different costs within one family, so a single-shot "
             "arm difference cannot identify a mechanism."),
            ("The incremental arm never re-reads the previous edition: diff_engine times one "
             "parse of the new file and takes the old structure from stored lineage."),
            ("Stage spreads are reported so a reader can see how much of any arm delta is "
             "machine noise rather than mechanism."),
        ],
        "generated_at_utc": datetime.now(UTC).isoformat(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path,
                        default=ROOT / "benchmarks/evidence/exp9-timing-repeats-2026-12-12/run.log")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    rounds, meta = parse(args.log)
    if not rounds:
        raise SystemExit("no arm timings found in the log")
    payload = build(rounds, meta)
    target = args.output or (args.log.parent / "repeats.json")
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    for row in payload["families"]:
        delta = row["wall_delta"]
        print(f"{row['family']:<32} rebuild {row['rebuild_wall_ms']:>8.0f} ms "
              f"incremental {row['incremental_wall_ms']:>8.0f} ms "
              f"delta {delta['median_delta']:>7.0f} ms CI {delta['ci95']} "
              f"arms {row['arms_recorded']}")
    print(f"written {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
