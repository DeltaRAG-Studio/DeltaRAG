"""Fault-injection and version-isolation checks outside the funded quality runs."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf
from multimodal_e2e_corpus import render

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ParsedUnit
from deltarag.parsers.base import ParseResult


async def probes(root: Path, image: bytes) -> list[dict]:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(root / "health.db")
    cfg.storage.cas_dir = str(root / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "mock"
    cfg.models.llm.provider = "none"
    service = DeltaRAGService(cfg)
    await service.start()
    results = []
    try:

        async def insert(collection, text="", valid=None):
            return await service.upsert_parsed(
                collection_name=collection,
                external_id="probe.pdf",
                title="Probe",
                parsed=ParseResult(
                    units=[
                        ParsedUnit(
                            modality="visual_region",
                            section_path="Probe",
                            page_num=1,
                            text_content=text,
                            image_bytes=image,
                        )
                    ],
                    source_format="pdf",
                    pages_total=1,
                ),
                valid_from=valid,
            )

        async def search(name, text="", mode="accurate"):
            return await service.search(
                collection_name=name,
                query=text,
                image_bytes=image,
                latency_mode=mode,
                tree_boost_enabled=False,
            )

        def record(label, response, status, code, *, hits):
            codes = [item.code for item in response.degradations]
            results.append(
                {
                    "case": label,
                    "status": response.result_status,
                    "expected_status": status,
                    "vector_readiness": response.vector_readiness,
                    "codes": codes,
                    "hit_count": len(response.hits),
                    "rerank_scores": [hit.rerank_score for hit in response.hits],
                    "passed": (
                        response.result_status == status
                        and code in codes
                        and bool(response.hits) == hits
                    ),
                }
            )

        await insert("visual")
        engine = service.retrieval
        with patch.object(
            engine.embedder, "embed_query", side_effect=TimeoutError("injected vision timeout")
        ):
            response = await search("visual")
            record(
                "image_embedding_timeout",
                response,
                "degraded_empty",
                "query_embedding_failed",
                hits=False,
            )
        with (
            patch.object(engine.embedder, "supports_vision", False),
            patch.object(
                engine.embedder,
                "embed_query",
                side_effect=TimeoutError("no compatible visual input"),
            ),
        ):
            response = await search("visual")
            record(
                "vision_unsupported",
                response,
                "degraded_empty",
                "query_image_unsupported",
                hits=False,
            )
        fast = await search("visual", mode="fast")
        with patch.object(
            engine.reranker, "rerank", side_effect=TimeoutError("injected rerank timeout")
        ):
            response = await search("visual")
            record("reranker_timeout", response, "ok", "rerank_failed", hits=True)
            results[-1]["retained_fusion_order"] = [
                hit.chunk.chunk_id for hit in response.hits
            ] == [hit.chunk.chunk_id for hit in fast.hits]
            results[-1]["passed"] &= results[-1]["retained_fusion_order"] and all(
                score is None for score in results[-1]["rerank_scores"]
            )
        for state in ("PENDING", "FAILED"):
            await service.storage.conn.execute(
                "UPDATE chunks_active SET embedding = NULL, embed_status = ?", (state,)
            )
            await service.storage.conn.commit()
            response = await search("visual")
            record(
                f"pure_image_{state.lower()}",
                response,
                "not_ready",
                f"visual_vectors_{state.lower()}",
                hits=False,
            )

        now = datetime.now(UTC)
        before, current, future = [
            await insert("temporal", marker, now + timedelta(days=days))
            for marker, days in (
                ("obsolete diagram zebra", -2),
                ("active diagram owl", -1),
                ("future diagram fox", 2),
            )
        ]
        for marker in ("obsolete diagram zebra", "active diagram owl", "future diagram fox"):
            response = await search("temporal", marker, mode="fast")
            versions = [hit.chunk.version for hit in response.hits]
            results.append(
                {
                    "case": "latest_" + marker.split()[0],
                    "versions": versions,
                    "obsolete_hits": versions.count(before.version),
                    "future_hits": versions.count(future.version),
                    "passed": bool(versions)
                    and all(version == current.version for version in versions),
                }
            )
        return results
    finally:
        await service.stop()


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    with pymupdf.open(args.source) as document:
        image = render(document[1])
    with TemporaryDirectory(prefix="deltarag-exp3-health-") as directory:
        rows = asyncio.run(probes(Path(directory), image))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"faults_injected": True, "checks": rows}, indent=2) + "\n")
    print(f"{sum(row['passed'] for row in rows)}/{len(rows)} checks passed; {args.output}")
    return int(not all(row["passed"] for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
