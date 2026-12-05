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
    checks = report["checks"]
    failures = [row for row in checks if not row["passed"]]
    print(f"{len(checks) - len(failures)}/{len(checks)} passed; {output}")
    for workload, strategy, case in sorted(
        {(row["workload"], row["strategy"], row["case"]) for row in failures}
    ):
        print(f"FAIL [{workload}/{strategy}] {case}")
    return len(failures)
