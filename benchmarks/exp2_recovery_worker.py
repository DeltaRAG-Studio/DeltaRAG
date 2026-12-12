"""Crash target for the DeltaRAG embedding job recovery benchmark."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService


def suppress_mock_usage(service: DeltaRAGService) -> None:
    # Mock-token telemetry is unrelated to the durability workload.
    async def discard(events: list[dict]) -> None:
        return None

    service.storage.record_usage = discard


async def main() -> None:
    request = json.loads(sys.stdin.readline())
    service = DeltaRAGService(DeltaRAGConfig.model_validate(request["config"]))
    suppress_mock_usage(service)
    target = asyncio.get_running_loop().create_future()
    checkpoint = asyncio.Event()
    killed = asyncio.Event()
    claim = service.storage.claim_due_embedding_jobs
    async def controlled_claim(*args, **kwargs):
        if kwargs.get("job_kind") != "chunk":
            return []
        if request["kind"] == "unclaimed":
            await killed.wait()
        kwargs["chunk_ids"] = [await target]
        kwargs["lease_seconds"] = request["lease_seconds"]
        while True:
            try:
                jobs = await claim(*args, **kwargs)
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc):
                    raise
                await asyncio.sleep(0.02)
                continue
            if jobs:
                checkpoint.set()
                await killed.wait()
            return jobs

    service.storage.claim_due_embedding_jobs = controlled_claim
    await service.storage.init()
    receipt = await service.upsert_text(
        collection_name="default", external_id=request["target"],
        text_content=f"# Recovery\n\ncalibration original sentinel {request['target']}", async_embed=True,
    )
    chunk, = await service.storage.get_active_chunks_for_lineage(receipt.lineage_id)
    target.set_result(chunk.chunk_id)
    if request["kind"] != "unclaimed":
        await checkpoint.wait()
    print(json.dumps({"receipt": receipt.model_dump(mode="json"), "chunk": chunk.model_dump(mode="json")}),
          flush=True)
    await killed.wait()


if __name__ == "__main__":
    asyncio.run(main())
