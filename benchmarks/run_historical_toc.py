"""Compare section ranking on the two public FIPS 203 PDF revisions."""

import argparse
import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, quantiles
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf
from public_text_embeddings import MiniLMEmbedder

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService

QUESTIONS = (
    ("1.1", "What applications are in scope for this standard?"),
    ("1.2", "Why is this standard needed in the context of quantum computing?"),
    ("2.1", "Where are the formal definitions of encapsulation key and shared secret key?"),
    ("2.2", "Which abbreviations expand to the names of the public key schemes?"),
    ("2.3", "Where are the conventions for mathematical notation and symbols explained?"),
    ("2.4", "How should an implementer interpret the pseudocode notation?"),
    ("3.1", "How do two parties establish a shared key across a public channel?"),
    ("3.2", "Which components make up the overall key encapsulation scheme?"),
    ("3.3", "What compliance requirements apply to the implementation?"),
    ("4.1", "Which hashing and extendable-output functions are used as building blocks?"),
    ("4.2.1", "Where are serialization and lossy compression of coefficients defined?"),
    ("4.2.2", "Where are the routines for sampling random coefficient distributions explained?"),
    ("4.3", "Where is the polynomial transform introduced?"),
    ("4.3.1", "Where is multiplication in the transformed domain described?"),
    ("5.1", "Where does the component encryption scheme generate its key pair?"),
    ("5.2", "Where does the component encryption scheme create ciphertext?"),
    ("5.3", "Where does the component encryption scheme recover a message from ciphertext?"),
    ("6.1", "Where is internal generation of the encapsulation and decapsulation keys defined?"),
    ("6.2", "Which internal operation generates a shared secret together with a ciphertext?"),
    ("6.3", "Which internal operation recovers the shared secret from a ciphertext?"),
)


def outline_labels(pdf: Path) -> dict[str, tuple[int, int]]:
    with pymupdf.open(pdf) as doc:
        outline = doc.get_toc()
        labels = {}
        for index, (level, title, page) in enumerate(outline):
            number = title.split(maxsplit=1)[0]
            end = next(
                (start for depth, _, start in outline[index + 1 :] if depth <= level), len(doc)
            )
            labels[number] = (page, end)
        return labels


def matches_section(path: str, section: str) -> bool:
    return any(part.split(maxsplit=1)[0] == section for part in path.split(" > ") if part.strip())


async def evaluate(args: argparse.Namespace) -> None:
    names = ("fips203-draft.pdf", "fips203-final.pdf")
    pdfs = [args.pdfs / name for name in names]
    labels = [outline_labels(pdf) for pdf in pdfs]
    cases = [(key, query) for key, query in QUESTIONS if all(key in outline for outline in labels)]
    embedder = MiniLMEmbedder(args.model, args.tokenizer)
    with TemporaryDirectory(prefix="deltarag-history-toc-") as tmp:
        cfg = DeltaRAGConfig()
        cfg.storage.backend = "sqlite"
        cfg.storage.sqlite_path = f"{tmp}/retrieval.sqlite"
        cfg.storage.cas_dir = f"{tmp}/blobs"
        cfg.storage.default_embedding_dim = 384
        cfg.models.embedding.dimensions = 384
        cfg.models.reranker.provider = "none"
        cfg.parser.ocr_fallback = "off"
        svc = DeltaRAGService(cfg)
        await svc.start()
        svc.embedder = svc.diff_engine.embedder = svc.retrieval.embedder = embedder
        rows = []
        dates = (datetime(2023, 8, 24, tzinfo=UTC), datetime(2024, 8, 13, tzinfo=UTC))
        try:
            with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False):
                receipts = [
                    await svc.upsert_file(
                        collection_name="standards",
                        external_id="fips-203",
                        title="NIST FIPS 203",
                        file_path=pdf,
                        valid_from=date,
                    )
                    for pdf, date in zip(pdfs, dates, strict=True)
                ]
            # For the draft, use the final publication date under the earlier transaction view.
            query_date = dates[1]
            for receipt, outline in zip(receipts, labels, strict=True):
                for key, query in cases:
                    row = {"version": receipt.version, "section": key, "query": query}
                    start, end = outline[key]
                    for boost in (False, True) if len(rows) % 2 == 0 else (True, False):
                        response = await svc.search(
                            collection_name="standards",
                            query=query,
                            top_k=5,
                            latency_mode="fast",
                            temporal_mode="point_in_time",
                            at_time=query_date,
                            at_tx_time=receipt.committed_at,
                            historical_tree_boost=boost,
                        )
                        section_ranks = []
                        position_ranks = []
                        wrong_version = 0
                        for rank, hit in enumerate(response.hits, 1):
                            chunk = hit.chunk
                            if chunk.modality != "text":
                                continue
                            if chunk.version != receipt.version:
                                wrong_version += 1
                                continue
                            if matches_section(chunk.section_path, key):
                                section_ranks.append(rank)
                                if chunk.page_num is not None and start <= chunk.page_num <= end:
                                    position_ranks.append(rank)
                        row["on" if boost else "off"] = {
                            "rank": min(section_ranks, default=0),
                            "page_rank": min(position_ranks, default=0),
                            "ms": response.timings.total_ms,
                            "wrong_version": wrong_version,
                            "scored": sum(h.tree_prior_score is not None for h in response.hits),
                        }
                    rows.append(row)
        finally:
            await svc.stop()
    metrics = {}
    for arm in ("off", "on"):
        values = [row[arm] for row in rows]
        metrics[arm] = {
            "section_at_1": sum(v["rank"] == 1 for v in values),
            "section_at_5": sum(bool(v["rank"]) for v in values),
            "section_page_at_5": sum(bool(v["page_rank"]) for v in values),
            "section_mrr": mean(1 / v["rank"] if v["rank"] else 0 for v in values),
            "p95_ms": quantiles([v["ms"] for v in values], n=20, method="inclusive")[-1],
            "wrong_version": sum(v["wrong_version"] for v in values),
            "queries_with_prior": sum(bool(v["scored"]) for v in values),
        }
    result = {
        "pdf_sha256": {pdf.name: hashlib.sha256(pdf.read_bytes()).hexdigest() for pdf in pdfs},
        "cases": len(rows),
        "metrics": metrics,
        "rows": rows,
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdfs", type=Path)
    cli.add_argument("--model", type=Path, required=True)
    cli.add_argument("--tokenizer", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    asyncio.run(evaluate(cli.parse_args()))
