"""Check a local batch of public LivingDocBench PDFs and generate draft diffs."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from livingdocbench_acquired import DEFAULT_MANIFEST, build_report
from livingdocbench_registry import BENCHMARKS, DATASETS


def _refuse_output(output: Path, manifest: Path, datasets: Path) -> None:
    target = output.resolve()
    roots = [(BENCHMARKS / "fixtures").resolve()]
    root = datasets.resolve()
    if root.is_dir():
        roots.append(root)
        roots.extend(child.resolve() for child in datasets.iterdir() if child.is_symlink())
    banned = target in {manifest.resolve(), Path(__file__).resolve()}
    if banned or any(target.is_relative_to(folder) for folder in roots):
        raise ValueError("refusing to overwrite inputs, fixtures, or dataset bytes")


def _write(output: Path | None, report: dict, manifest: Path, datasets: Path) -> None:
    data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if output is None:
        print(data, end="")
        return
    _refuse_output(output, manifest, datasets)
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, delete=False) as temp:
        path = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            os.replace(path, output)
        finally:
            path.unlink(missing_ok=True)


def _announce(report: dict) -> None:
    print(f"LivingDocBench acquired: {report['status']}", file=sys.stderr)
    for pair in report["pairs"]:
        label = pair.get("family") or "(invalid family)"
        diff = pair.get("diff_first")
        if not diff:
            print(f"  {label}: {pair['status']}", file=sys.stderr)
            continue
        added = sum(row["change_type"] == "added" for row in diff["candidates"])
        removed = sum(row["change_type"] == "removed" for row in diff["candidates"])
        print(
            f"  {label}: {pair.get('from_edition')} -> {pair.get('to_edition')} "
            f"unchanged={diff['unchanged_pages']} removed={removed} added={added}",
            file=sys.stderr,
        )
    for path in report["missing"]:
        print(f"missing: {path}", file=sys.stderr)
    for row in report["failures"]:
        print(f"failed: {row['path']}: {', '.join(row['errors'])}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.manifest.is_file():
        print(f"LivingDocBench acquired: manifest not found: {args.manifest}", file=sys.stderr)
        return 1
    try:
        report = build_report(args.manifest, args.datasets)
        _write(args.output, report, args.manifest, args.datasets)
    except (OSError, TypeError, ValueError) as exc:
        print(f"LivingDocBench acquired: {exc}", file=sys.stderr)
        return 1
    _announce(report)
    return {"draft_only": 0, "bytes_absent": 2}.get(report["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
