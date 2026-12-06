"""Run the budget-gated real PDF/native vision connectivity trial for Exp 3."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import pymupdf
from mineru_pdf_eval import MinerUEvaluationParser
from multimodal_e2e_meter import BudgetMeter, benchmark_config
from multimodal_e2e_run import run_sweep
from PIL import Image

from deltarag.engine.service import DeltaRAGService
from deltarag.parsers import docling_parser
from deltarag.parsers.base import ParseResult
from deltarag.providers.base import ModalInput

PILOT_SHA256 = "8c645bfe56ebb1d74f535841633000dbc7c117007a27a324906a1c0bbc3e1827"


def shrink(data: bytes) -> bytes:
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((768, 768))
        output = io.BytesIO()
        image.convert("RGB").save(output, format="PNG")
        return output.getvalue()


def page_subset(source: Path, target: Path) -> bytes:
    with pymupdf.open(source) as pdf, pymupdf.open() as short:
        short.insert_pdf(pdf, from_page=0, to_page=2)
        short.save(target)
        page = pdf[3]
        query_image = page.get_pixmap(matrix=pymupdf.Matrix(1, 1)).tobytes("png")
    return shrink(query_image)


async def pilot(args, root: Path, meter: BudgetMeter, report: dict) -> None:
    pdf_hash = sha256(args.pdf.read_bytes()).hexdigest()
    if pdf_hash != PILOT_SHA256:
        raise ValueError("Unexpected SHA-256 for the confirmed ColPali v2 development PDF")
    subset = root / "colpali-v2-pages-1-3.pdf"
    query_image = page_subset(args.pdf, subset)
    report["input"] = {
        "source": "https://arxiv.org/pdf/2407.01449v2",
        "sha256": pdf_hash,
        "indexed_pages": [1, 2, 3],
        "query_image_source_page": 4,
        "query_image_sha256": sha256(query_image).hexdigest(),
        "derived_pdf_sha256": sha256(subset.read_bytes()).hexdigest(),
    }

    service = DeltaRAGService(benchmark_config(root, args.settings_db))
    await service.start()
    try:
        meter.attach(service.embedder)
        meter.attach(service.reranker)
        started = perf_counter()
        parser = (
            service.parser
            if args.backend == "docling"
            else MinerUEvaluationParser(service.cfg.parser)
        )
        if args.backend == "docling" and not docling_parser.is_docling_installed():
            raise RuntimeError("Real Docling is not installed")
        with patch.object(docling_parser, "is_docling_installed", return_value=True):
            parsed = parser.parse_file(subset, title="ColPali v2")
        if parsed.parser_used != "docling" or not any(unit.image_bytes for unit in parsed.units):
            raise RuntimeError("Pilot did not produce visual crops via the selected native backend")
        units = [
            unit.model_copy(update={"image_bytes": shrink(unit.image_bytes), "exact_hash": ""})
            if unit.image_bytes
            else unit
            for unit in parsed.units
        ]
        prepared = ParseResult(
            units=units,
            toc_tree=parsed.toc_tree,
            page_fingerprints=parsed.page_fingerprints,
            pages_total=parsed.pages_total,
            source_format="pdf",
            parser_used=parsed.parser_used,
        )
        report["parser"] = {
            "name": parser.name,
            "duration_ms": round((perf_counter() - started) * 1000, 3),
            "units": len(units),
            "visual_units": sum(bool(unit.image_bytes) for unit in units),
        }
        receipt = await service.upsert_parsed(
            collection_name="exp3", external_id="colpali-v2", title="ColPali v2", parsed=prepared
        )
        if receipt.summary.llm_tokens_used != 0:
            raise RuntimeError("Pilot ingestion consumed generative tokens")
        report["ingest"] = {"generation_tokens": receipt.summary.llm_tokens_used}
        image_hit_checks = []
        for kind, query, image in (
            (
                "text_to_image",
                "Diagram of the ColPali visual document retrieval architecture",
                None,
            ),
            ("image_to_image", "", query_image),
            (
                "image_and_text",
                "Find the corresponding retrieval architecture diagram.",
                query_image,
            ),
        ):
            offset = len(meter.rows)
            started = perf_counter()
            response = await service.search(
                collection_name="exp3",
                query=query,
                image_bytes=image,
                fusion_mode="potas",
                latency_mode="fast",
                top_k=12,
                tree_boost_enabled=False,
            )
            visual = [hit.chunk for hit in response.hits if hit.chunk.modality == "visual_region"]
            query_record = {
                "kind": kind,
                "request_rows": [offset, len(meter.rows)],
                "wall_ms": round((perf_counter() - started) * 1000, 3),
                "result_status": response.result_status,
                "degradations": [item.code for item in response.degradations],
                "visual_citations": [
                    {
                        "page": chunk.page_num,
                        "bbox": chunk.bbox.model_dump() if chunk.bbox else None,
                        "hash": chunk.exact_hash,
                    }
                    for chunk in visual
                ],
            }
            report["queries"].append(query_record)
            image_hit_checks.append(
                bool(visual and any(1 <= (unit.page_num or 0) <= 3 for unit in visual))
            )
            candidates = [
                ModalInput(image_bytes=service.cas.read_bytes(chunk.blob_uri))
                for chunk in visual[:4]
                if chunk.blob_uri
            ]
            offset = len(meter.rows)
            # The documented provider interface exposes separate text and image query formats.
            modalities = ([ModalInput(text=query)] if query else []) + (
                [ModalInput(image_bytes=image)] if image else []
            )
            for single_query in modalities:
                ranked = await service.reranker.rerank(single_query, candidates, len(candidates))
                if len(ranked) != len(candidates):
                    raise RuntimeError("Pilot reranker returned incomplete candidates")
            query_record["rerank_request_rows"] = [offset, len(meter.rows)]
        if not all(image_hit_checks):
            raise RuntimeError("One or more pilot query modes returned no visual citation")
        if not meter.rows or any(not row.get("usage") for row in meter.rows):
            raise RuntimeError("Provider usage missing from one or more pilot responses")
        report["connectivity_passed"] = True
    finally:
        await service.stop()


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mode", required=True, choices=("pilot", "development", "formal"))
    cli.add_argument("--backend", choices=("docling", "mineru"), default="docling")
    cli.add_argument(
        "--pdf", type=Path, default=Path("benchmarks/datasets/livingdocbench/2407.01449v2.pdf")
    )
    cli.add_argument("--settings-db", type=Path, default=Path("data/deltarag.db"))
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--budget-cny", type=float, default=15)
    cli.add_argument("--manifest", type=Path)
    cli.add_argument("--data", type=Path, default=Path("benchmarks/datasets/multimodal-e2e"))
    cli.add_argument("--concurrency", type=int, default=8)
    cli.add_argument("--cache", type=Path)
    args = cli.parse_args()
    if args.mode != "pilot":
        upper = 117.5 if args.mode == "formal" else 15
        if args.manifest is None or not 0 < args.budget_cny <= upper or args.concurrency < 1:
            cli.error(
                f"Supply a manifest, positive concurrency and a budget no greater than ¥{upper}"
            )
        with TemporaryDirectory(prefix="deltarag-exp3-sweep-") as directory:
            asyncio.run(run_sweep(args, Path(directory)))
        return 0
    if not 0 < args.budget_cny <= 15:
        cli.error("Pilot budget must be between 0 and ¥15")
    meter = BudgetMeter(args.budget_cny)
    report = {
        "mode": args.mode,
        "backend": args.backend,
        "connectivity_passed": False,
        "queries": [],
    }
    try:
        with TemporaryDirectory(prefix="deltarag-exp3-") as directory:
            asyncio.run(pilot(args, Path(directory), meter, report))
    except Exception as exc:
        report["failure"] = {"type": type(exc).__name__, "message": str(exc)[:300]}
    finally:
        report["billing"] = meter.report()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Connectivity passed: {report['connectivity_passed']}; {args.output}")
    return int(not report["connectivity_passed"])


if __name__ == "__main__":
    raise SystemExit(main())
