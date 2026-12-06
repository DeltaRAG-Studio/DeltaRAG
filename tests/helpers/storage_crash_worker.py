"""Subprocess for the storage contract's abrupt-exit tests (no graceful shutdown)."""

import asyncio
import json
import sys

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService


async def main() -> None:
    config = json.loads(sys.stdin.readline())
    service = DeltaRAGService(DeltaRAGConfig(**config))
    checkpoint = sys.argv[1]
    paused = asyncio.Event()
    resume = asyncio.Event()
    claim = service.storage.claim_due_embedding_jobs

    async def controlled_claim(*args, **kwargs):
        if checkpoint == "unclaimed":
            paused.set()
            await resume.wait()
        # Exercise actual expiration/reclaim without waiting the production 60 seconds.
        if kwargs.get("job_kind") == "chunk":
            kwargs["lease_seconds"] = 2.0
        return await claim(*args, **kwargs)

    service.storage.claim_due_embedding_jobs = controlled_claim
    if checkpoint == "claimed":

        async def pause_before_write(**kwargs):
            # The real claim transaction has committed, but no chunk result has landed.
            paused.set()
            await resume.wait()

        service.storage.cas_write_embedding = pause_before_write

    await service.start()
    receipt = await service.upsert_text(
        collection_name="default",
        external_id="manual",
        text_content="# Manual\n\ncalibration original limit",
        async_embed=True,
    )
    assert receipt.summary.embed_status == "PENDING"
    await paused.wait()
    print(receipt.model_dump_json(), flush=True)
    await resume.wait()


if __name__ == "__main__":
    asyncio.run(main())
