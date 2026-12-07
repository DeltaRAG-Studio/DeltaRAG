"""Generate the compact Studio replay from digest-verified research evidence."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from deltarag.engine.benchmark_research import build_catalog

CATALOG = (
    Path(__file__).resolve().parents[1] / "src/deltarag/engine/benchmark_research_catalog.json"
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    document = json.dumps(build_catalog(), ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if CATALOG.read_text(encoding="utf-8") != document:
            raise SystemExit("The Studio research catalog differs from the source evidence.")
    else:
        CATALOG.write_text(document, encoding="utf-8")


if __name__ == "__main__":
    main()
