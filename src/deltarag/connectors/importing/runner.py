"""One claim holder drains queued imports and due watchers."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any
from uuid import uuid4

from deltarag.connectors.importing.jobs import step_job, step_watch
from deltarag.connectors.importing.store import (
    LEASE_SECONDS,
    load_index,
    release_claim,
    renew_claim,
    try_claim,
)

logger = logging.getLogger(__name__)
class ConnectorImportRunner:
    def __init__(self, service: Any) -> None:
        self.svc = service
        self.holder = uuid4().hex
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def notify(self) -> None:
        self._wake.set()

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        with contextlib.suppress(Exception):
            await release_claim(self.svc.storage, self.holder)

    async def run_until_idle(self, rounds: int = 40) -> None:
        for _ in range(rounds):
            if await self.drain() == 0:
                return

    async def drain(self) -> int:
        storage = self.svc.storage
        if not await try_claim(storage, self.holder):
            return 0
        work = asyncio.create_task(self._drain_index())
        lease = asyncio.create_task(self._keep_claim())
        try:
            done, _ = await asyncio.wait({work, lease}, return_when=asyncio.FIRST_COMPLETED)
            return work.result() if work in done else 0
        finally:
            for task in (work, lease):
                task.cancel()
            await asyncio.gather(work, lease, return_exceptions=True)
            await release_claim(storage, self.holder)

    async def _keep_claim(self) -> None:
        while True:
            await asyncio.sleep(LEASE_SECONDS / 4)
            if not await renew_claim(self.svc.storage, self.holder):
                return

    async def _drain_index(self) -> int:
        processed = 0
        index = await load_index(self.svc.storage)
        for job_id in index["jobs"]:
            if await step_job(self.svc, job_id):
                processed += 1
        for watch_id in index["watches"]:
            if await step_watch(self.svc, watch_id):
                processed += 1
        return processed

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self.drain()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Connector import worker failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), 0.75)
