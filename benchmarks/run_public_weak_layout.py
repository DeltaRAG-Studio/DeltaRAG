"""Paired parsing and DeltaRAG retrieval on public forms and mixed layouts."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import tempfile
from pathlib import Path
from unittest.mock import patch

from public_text_embeddings import MiniLMEmbedder

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService


def normalize(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def is_evidence(chunk, filename: str, page: int, anchor: str) -> bool:
    return (
        chunk.modality == "text"
        and chunk.external_id == filename
        and chunk.page_num == page
        and anchor in normalize(chunk.text_content)
    )


def is_section(chunk, section: str) -> bool:
    def unnumbered(part: str) -> str:
        return re.sub(r"^(?:\d+\s+)+", "", normalize(part))

    return unnumbered(section) in {unnumbered(part) for part in locations(chunk)}


def locations(chunk) -> list[str]:
    parts = chunk.section_path.split(" > ")
    if chunk.bbox and chunk.bbox.form_line:
        parts.append(f"Form line {chunk.bbox.form_line}")
    return parts


async def run_arm(
    args, fixture, embedder, *, form_layout: bool, known_document: bool = False
) -> list[dict]:
    rows = []
    with tempfile.TemporaryDirectory(prefix="deltarag-public-layout-") as tmp:
        cfg = DeltaRAGConfig()
        cfg.storage.backend = "sqlite"
        cfg.storage.sqlite_path = str(Path(tmp) / "index.db")
        cfg.storage.cas_dir = str(Path(tmp) / "blobs")
        cfg.storage.default_embedding_dim = 384
        cfg.models.embedding.dimensions = 384
        cfg.models.reranker.provider = "none"
        cfg.parser.ocr_fallback = "off"
        svc = DeltaRAGService(cfg)
        await svc.start()
        svc.embedder = svc.retrieval.embedder = svc.diff_engine.embedder = embedder
        chunks = []
        lineages = {}
        try:
            for filename, title in fixture["documents"].items():
                receipt = await svc.upsert_file(
                    collection_name="public-layout",
                    external_id=filename,
                    file_path=args.pdfs / filename,
                    title=title,
                )
                lineages[filename] = receipt.lineage_id
                chunks.extend(await svc.storage.get_chunks_for_version(receipt.lineage_id, 1))
            for filename, page, section, query, anchor in fixture["cases"]:
                result = await svc.search(
                    collection_name="public-layout",
                    query=query,
                    top_k=5,
                    latency_mode="fast",
                    lineage_ids=[lineages[filename]] if known_document else None,
                )
                matched = [
                    chunk
                    for chunk in chunks
                    if is_evidence(chunk, filename, page, normalize(anchor))
                ]
                evidence = [
                    i
                    for i, hit in enumerate(result.hits, 1)
                    if is_evidence(hit.chunk, filename, page, normalize(anchor))
                ]
                located = [
                    i
                    for i, hit in enumerate(result.hits, 1)
                    if i in evidence and is_section(hit.chunk, normalize(section))
                ]
                rows.append(
                    {
                        "document": filename,
                        "query": query,
                        "page": page,
                        "expected_section": section,
                        "evidence_in_index": bool(matched),
                        "found_sections": sorted(
                            {" > ".join(locations(chunk)) for chunk in matched}
                        ),
                        "section_located": any(
                            is_section(chunk, normalize(section)) for chunk in matched
                        ),
                        "evidence_rank": min(evidence, default=0),
                        "located_rank": min(located, default=0),
                    }
                )
        finally:
            await svc.stop()
    print(f"{'form layout' if form_layout else 'baseline'}: {len(chunks)} indexed chunks")
    return rows


def summarize(rows: list[dict]) -> dict:
    return {
        "cases": len(rows),
        "evidence_in_index": sum(row["evidence_in_index"] for row in rows),
        "section_localized": sum(row["section_located"] for row in rows),
        "evidence_at_1": sum(row["evidence_rank"] == 1 for row in rows),
        "evidence_at_5": sum(bool(row["evidence_rank"]) for row in rows),
        "localized_evidence_at_5": sum(bool(row["located_rank"]) for row in rows),
    }


async def main(args) -> None:
    fixture = json.loads(args.fixture.read_text())
    embedder = MiniLMEmbedder(args.model, args.tokenizer)
    with (
        patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False),
        patch("deltarag.parsers.docling_parser.form_widgets", return_value=[]),
    ):
        baseline = await run_arm(args, fixture, embedder, form_layout=False)
    with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False):
        proposed = await run_arm(args, fixture, embedder, form_layout=True)
    result = {
        "sha256": {
            name: hashlib.sha256((args.pdfs / name).read_bytes()).hexdigest()
            for name in fixture["documents"]
        },
        "metrics": {"baseline": summarize(baseline), "form_layout": summarize(proposed)},
        "per_document": {
            name: {
                "baseline": summarize([row for row in baseline if row["document"] == name]),
                "form_layout": summarize([row for row in proposed if row["document"] == name]),
            }
            for name in fixture["documents"]
        },
        "cases": {"baseline": baseline, "form_layout": proposed},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result["metrics"], indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdfs", type=Path)
    cli.add_argument(
        "--fixture", type=Path, default=Path(__file__).parent / "fixtures/public_weak_layout.json"
    )
    cli.add_argument("--model", type=Path, required=True)
    cli.add_argument("--tokenizer", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    asyncio.run(main(cli.parse_args()))
