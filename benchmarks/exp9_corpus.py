"""Cache the parsed chunk structure of every LivingDocBench intake edition.

The Exp 9 representation arms all need the same chunk inventory: text, section path, page, and
the exact hash the incremental path uses to decide reuse. Re-parsing four families on every run
would make the experiment unreproducible for anyone without the PDFs, so this builder writes a
committed JSONL cache plus a manifest that records the PDF digests it came from.

Parsing deliberately matches Exp 7A: Docling is disabled so the deterministic PyMuPDF fallback
runs, which is what produced the 60,311 slices and the 21.32% reuse rate in that report.
"""

from __future__ import annotations

import argparse
import gzip
import json
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
FIXTURE = ROOT / "benchmarks/fixtures/livingdocbench-acquired-batch-2026-12-08.json"
DATASETS = ROOT / "benchmarks/datasets"
OUT = ROOT / "benchmarks/evidence/exp9-decoupling-2026-12-12/corpus"

# Text-bearing modalities only: the representation question is about written knowledge, and the
# intake families are layout-heavy PDFs whose visual regions carry no answer text.
TEXT_MODALITIES = frozenset({"text", "table", "list", "code", "equation"})


def _rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path.resolve())


def _digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _parser():
    # Importing the service first resolves the parsers/engine cycle the same way the
    # application does; importing docling_parser on its own fails inside a circular import.
    import deltarag.engine.service  # noqa: F401
    from deltarag.config import ParserConfig
    from deltarag.parsers.factory import create_parser

    return create_parser(ParserConfig())


def parse_edition(path: Path, title: str) -> list[dict]:
    """Return one row per text-bearing parsed unit, in reading order."""
    parser = _parser()
    result = parser.parse_file(path, title=title)
    rows = []
    for order, unit in enumerate(result.units):
        modality = getattr(unit.modality, "value", unit.modality)
        text = (unit.text_content or "").strip()
        if not text or modality not in TEXT_MODALITIES:
            continue
        rows.append({
            "order": order,
            "section_path": unit.section_path or "",
            "text": text,
            "page": unit.page_num,
            "modality": modality,
            "exact_hash": unit.exact_hash,
            "chars": len(text),
        })
    return rows


def build(manifest: Path, datasets: Path, output: Path, only: set[str] | None) -> dict:
    import deltarag.engine.service  # noqa: F401  (patch targets and import order)

    payload = json.loads(manifest.read_text())
    output.mkdir(parents=True, exist_ok=True)
    families = []
    with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False), \
            patch("deltarag.parsers.docling_parser.docling_serve_url", return_value=""):
        for family in payload["families"]:
            if only and family["family"] not in only:
                continue
            editions = []
            for snapshot in family["snapshots"]:
                path = datasets / snapshot["path"]
                if not path.exists():
                    raise FileNotFoundError(path)
                rows = parse_edition(path, family["title"])
                name = f"{family['family']}__{snapshot['edition'].replace(' ', '-').lower()}"
                target = output / f"{name}.jsonl.gz"
                with gzip.open(target, "wt", encoding="utf-8") as stream:
                    for row in rows:
                        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                editions.append({
                    "edition": snapshot["edition"],
                    "pdf_sha256": _digest(path),
                    "pdf_bytes": path.stat().st_size,
                    "physical_pages": snapshot["physical_pages"],
                    "chunks": len(rows),
                    "chars": sum(row["chars"] for row in rows),
                    "sections": len({row["section_path"] for row in rows}),
                    "pages_covered": len({row["page"] for row in rows}),
                    "cache": _rel(target),
                })
                print(f"  {family['family']:<32} {snapshot['edition']:<14} "
                      f"{len(rows):>6} chunks  {editions[-1]['chars']:>9} chars", flush=True)
            families.append({"family": family["family"], "title": family["title"],
                             "publisher": family["publisher"], "editions": editions})
    document = {
        "schema_version": 1,
        "experiment": "exp9-decoupling-corpus",
        "status": "draft_only",
        "formal_truth": False,
        "parser": "PyMuPDF fallback (Docling disabled)",
        "source_fixture": _rel(manifest),
        "families": families,
        "totals": {
            "families": len(families),
            "chunks": sum(ed["chunks"] for fam in families for ed in fam["editions"]),
            "chars": sum(ed["chars"] for fam in families for ed in fam["editions"]),
        },
    }
    (output / "manifest.json").write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return document


def load(family: str, edition_index: int = 1, corpus: Path | None = None) -> list[dict]:
    corpus = corpus or OUT
    manifest = json.loads((corpus / "manifest.json").read_text())
    for fam in manifest["families"]:
        if fam["family"] == family:
            cache = ROOT / fam["editions"][edition_index]["cache"]
            # The cache is gzipped because it is committed: 31,929 parsed chunks are ~18 MB of JSON
            # and ~1.5 MB compressed, and nothing reads it often enough to justify the raw size.
            opener = gzip.open if cache.suffix == ".gz" else open
            with opener(cache, "rt", encoding="utf-8") as stream:
                return [json.loads(line) for line in stream]
    raise KeyError(family)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=FIXTURE)
    parser.add_argument("--datasets", type=Path, default=DATASETS)
    parser.add_argument("--families", nargs="*", default=None)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    document = build(args.manifest, args.datasets, args.output,
                     set(args.families) if args.families else None)
    totals = document["totals"]
    print(f"written {totals['chunks']} chunks / {totals['chars']} chars "
          f"for {totals['families']} families -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
