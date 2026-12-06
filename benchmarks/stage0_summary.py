"""Concise terminal report for the phase 0 benchmark."""

from pathlib import Path
from statistics import median


def print_summary(report: dict, output: Path) -> int:
    updates = {"numeric-and-vector-edit", "insert-and-reflow", "delete-page"}
    measurements = report["measurements"]
    for strategy in ("rebuild", "parse_cache", "incremental"):
        durations = [
            row["wall_ms"]
            for row in measurements
            if row["strategy"] == strategy
            and row["workload"] == "controlled"
            and row["case"] in updates
        ]
        print(f"{strategy}: controlled update median {median(durations):.1f} ms")
    for workload in report["inputs"]:
        if workload == "controlled":
            continue
        print(f"{workload} draft → final:")
        for strategy in ("rebuild", "parse_cache", "incremental"):
            rows = [
                row
                for row in measurements
                if row["workload"] == workload
                and row["strategy"] == strategy
                and row["case"] == "nist-final"
            ]
            pages = median(row["pages_parsed"] for row in rows)
            items = median(row["embed_items"] for row in rows)
            elapsed = median(row["wall_ms"] for row in rows)
            print(f"  {strategy}: {pages:g} pages, {items:g} embedding items, {elapsed:.1f} ms")
    checks = report["checks"]
    failures = [row for row in checks if not row["passed"]]
    print(f"{len(checks) - len(failures)}/{len(checks)} passed; {output}")
    for workload, strategy, case in sorted(
        {(row["workload"], row["strategy"], row["case"]) for row in failures}
    ):
        print(f"FAIL [{workload}/{strategy}] {case}")
    return len(failures)
