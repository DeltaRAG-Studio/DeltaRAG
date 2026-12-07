"""Measure five isolated v1 → v2 runs through the asynchronous upload REST API."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from stage0_corpus import DOCUMENT, TITLE, controlled_revisions

from deltarag.config import DeltaRAGConfig
from deltarag.engine.ingest_jobs import ingest_percentiles
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.models import IngestJobRecord

MEASUREMENTS = (
    "enqueued_return_ms", "parse_ms", "commit_visible_ms", "vector_ready_ms", "not_ready_duration_ms",
)


async def upload(client: httpx.AsyncClient, payload: bytes) -> dict:
    start = time.perf_counter()
    response = await client.post(
        "/api/v1/collections/default/documents/upsert-file-async",
        files={"file": (DOCUMENT, payload, "application/pdf")},
        data={"external_id": DOCUMENT, "title": TITLE},
    )
    returned_ms = (time.perf_counter() - start) * 1000
    assert response.status_code == 202, response.text
    job = IngestJobRecord.model_validate(response.json())
    assert job.status == "QUEUED"
    async with asyncio.timeout(60):
        while True:
            response = await client.get(f"/api/v1/collections/default/ingest-jobs/{job.job_id}")
            response.raise_for_status()
            job = IngestJobRecord.model_validate(response.json())
            if job.status == "READY":
                break
            if job.status == "FAILED":
                raise RuntimeError(job.error_message)
            await asyncio.sleep(0.01)
    return {"enqueued_return_ms": returned_ms, **job.model_dump(mode="json")}


async def run(repeat: int) -> dict:
    samples = {"v1": [], "v2": []}
    with TemporaryDirectory(prefix="deltarag-async-ingest-bench-") as folder:
        root = Path(folder)
        revisions = controlled_revisions(root / "pdf")[:2]
        payloads = [revision.path.read_bytes() for revision in revisions]
        for index in range(repeat):
            run_dir = root / f"round-{index + 1}"
            cfg = DeltaRAGConfig()
            cfg.server.host = "127.0.0.1"
            cfg.storage.sqlite_path = str(run_dir / "benchmark.sqlite")
            cfg.storage.cas_dir = str(run_dir / "blobs")
            cfg.models.embedding.provider = "mock"
            cfg.models.embedding.dimensions = 384
            cfg.models.reranker.provider = "none"
            cfg.parser.ocr_fallback = "off"
            service = DeltaRAGService(cfg)
            app = create_app(service)
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://benchmark") as client,
            ):
                for number, payload in enumerate(payloads, 1):
                    result = await upload(client, payload)
                    assert result["version"] == number
                    assert result["reparsed_pages"] + result["skipped_pages"] == 50
                    samples[f"v{number}"].append({"run": index + 1, **result})
                assert samples["v1"][-1]["skipped_pages"] == 0
                assert samples["v2"][-1]["skipped_pages"] == 48
    return {
        "rounds": repeat,
        "pages": 50,
        "backend": "SQLite",
        "parser": "PyMuPDF",
        "embedding": "mock (384d)",
        "transport": "REST via local ASGI",
        "metrics": {
            revision: {
                field: ingest_percentiles([row[field] for row in results]).model_dump()
                for field in MEASUREMENTS
            }
            for revision, results in samples.items()
        },
        "samples": samples,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False):
        report = asyncio.run(run(args.repeat))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["metrics"], indent=2))


if __name__ == "__main__":
    main()
