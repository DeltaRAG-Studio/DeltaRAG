"""Run the offline LivingDocBench intake lane.

Candidates stay out of the formal catalog and the Exp 5 fixture. Missing
local bytes exit 2 and print the official fetch commands.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from livingdocbench_intake import (
    CATALOG,
    DATASETS,
    EXP5_FIXTURE,
    INTAKE_CATALOG,
    INTAKE_EVIDENCE,
    INTAKE_OBSERVATION,
    run_intake,
)
from livingdocbench_registry import BENCHMARKS

ROOT = BENCHMARKS.parent


def _isolated(output: Path, protected: list[Path]) -> None:
    output = output.resolve()
    research_plan = (ROOT / "docs/RESEARCH_PAPER_PLAN.md").resolve()
    if output.is_relative_to(ROOT / "data") or output == research_plan:
        raise ValueError("Output must be isolated from application data and the research plan")
    for path in protected:
        if output == path.resolve():
            raise ValueError("Output must not overwrite an intake or formal input")


def _write_result(output: Path | None, result: dict, protected: list[Path]) -> None:
    data = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if output is None:
        print(data, end="")
        return
    _isolated(output, protected)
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
    parser.add_argument("--mode", choices=("offline",), required=True)
    parser.add_argument("--catalog", type=Path, default=INTAKE_CATALOG)
    parser.add_argument("--evidence", type=Path, default=INTAKE_EVIDENCE)
    parser.add_argument("--observation", type=Path, default=INTAKE_OBSERVATION)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--formal-catalog", type=Path, default=CATALOG)
    parser.add_argument("--exp5-fixture", type=Path, default=EXP5_FIXTURE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    protected = [
        args.catalog,
        args.evidence,
        args.observation,
        args.formal_catalog,
        args.exp5_fixture,
    ]
    try:
        result = run_intake(
            catalog_path=args.catalog,
            evidence_path=args.evidence,
            observation_path=args.observation,
            datasets=args.datasets,
            formal_catalog=args.formal_catalog,
            exp5_fixture=args.exp5_fixture,
        )
        _write_result(args.output, result, protected)
    except (OSError, ValueError, KeyError) as exc:
        print(f"LivingDocBench intake: {exc}", file=sys.stderr)
        return 1
    if result["status"] == "bytes_absent":
        print("LivingDocBench intake: local bytes are absent.", file=sys.stderr)
        for item in result["official_fetch"]:
            print(item["command"], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
