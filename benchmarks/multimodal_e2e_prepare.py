"""Build a validated native-parse cache before the funded Exp 3 sweep."""

from __future__ import annotations

import argparse
import base64
import gzip
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

from multimodal_e2e_corpus import create_views, file_digest

from deltarag.config import ParserConfig
from deltarag.models import ParsedUnit, TocNode
from deltarag.parsers.base import ParseResult
from deltarag.parsers.docling_parser import DoclingParser


def cache_key(spec: dict, backend: str) -> str:
    from importlib.metadata import version

    identity = {key: spec[key] for key in ("id", "first", "last", "sha256")}
    identity.update(backend=backend, version=version(backend))
    for source in ("multimodal_e2e_corpus.py", "mineru_pdf_eval.py"):
        identity[source] = file_digest(Path(__file__).parent / source)
    return sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def payload(result: ParseResult) -> dict:
    units = []
    for unit in result.units:
        record = unit.model_dump(mode="json", exclude={"image_bytes", "hi_res_image_bytes"})
        for attr in ("image_bytes", "hi_res_image_bytes"):
            data = getattr(unit, attr)
            record[attr] = base64.b64encode(data).decode("ascii") if data else None
        units.append(record)
    return {
        "units": units,
        "toc_tree": [node.model_dump(mode="json") for node in result.toc_tree],
        "pages_total": result.pages_total,
        "source_format": result.source_format,
        "parser_used": result.parser_used,
    }


def load_views(path: Path) -> dict:
    cached = json.loads(gzip.decompress(path.read_bytes()))
    views = {}
    for name, view in cached["views"].items():
        for unit in view["units"]:
            for attr in ("image_bytes", "hi_res_image_bytes"):
                if unit[attr] is not None:
                    unit[attr] = base64.b64decode(unit[attr], validate=True)
        views[name] = ParseResult(
            units=[ParsedUnit.model_validate(unit) for unit in view["units"]],
            toc_tree=[TocNode.model_validate(node) for node in view["toc_tree"]],
            pages_total=view["pages_total"],
            source_format=view["source_format"],
            parser_used=view["parser_used"],
        )
    return views


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--backend", required=True, choices=("docling", "mineru"))
    cli.add_argument("--manifest", type=Path, required=True)
    cli.add_argument("--data", type=Path, default=Path("benchmarks/datasets/multimodal-e2e"))
    cli.add_argument("--cache", type=Path, required=True)
    args = cli.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    cfg = ParserConfig(ocr_fallback="off")
    parser = DoclingParser(cfg)
    holder = SimpleNamespace(parser=parser, cfg=SimpleNamespace(parser=cfg))
    specs = json.loads(args.manifest.read_text())["documents"]
    with TemporaryDirectory(prefix="deltarag-exp3-prepare-") as directory:
        for spec in specs:
            source = args.data / spec.get("pdf", f"{spec['id']}.pdf")
            if file_digest(source) != spec["sha256"]:
                raise ValueError(f"Unpinned source {source.name}")
            target = args.cache / f"{cache_key(spec, args.backend)}.json.gz"
            if target.exists():
                print(f"Reused {args.backend}/{spec['id']}", flush=True)
                continue
            started = perf_counter()
            views = create_views(holder, source, spec, args.backend, Path(directory))
            record = {
                "source_sha256": spec["sha256"],
                "backend": args.backend,
                "parse_and_view_ms": round((perf_counter() - started) * 1000, 3),
                "views": {name: payload(view) for name, view in views.items()},
            }
            temporary = target.with_suffix(".part")
            temporary.write_bytes(gzip.compress(json.dumps(record).encode(), mtime=0))
            temporary.replace(target)
            print(
                f"Prepared {args.backend}/{spec['id']}: "
                + str({name: len(view.units) for name, view in views.items()}),
                flush=True,
            )


if __name__ == "__main__":
    main()
