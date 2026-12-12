"""Short-lived model results only. Never cache retrieved evidence or permissions."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any


def memo_key(scope: tuple, model: Any, operation: str, texts: list[str], top_n: int = 0) -> bytes:
    payload = [
        scope,
        model.provider_name,
        model.model_name,
        getattr(model, "dimensions", None),
        operation,
        top_n,
        texts,
    ]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).digest()


class SearchMemo:
    def __init__(self, capacity: int = 256, ttl: float = 120):
        self.capacity = capacity
        self.ttl = ttl
        self.values: OrderedDict[bytes, tuple[float, Any]] = OrderedDict()
        self.pending: dict[bytes, asyncio.Future] = {}

    async def get(self, key: bytes, create: Callable[[], Awaitable[Any]]):
        cached = self.values.get(key)
        if cached and cached[0] > time.monotonic():
            self.values.move_to_end(key)
            return cached[1]
        while key in self.pending:
            pending = self.pending[key]
            try:
                return await asyncio.shield(pending)
            except asyncio.CancelledError:
                # If the owner disconnected, another live caller can retry.
                task = asyncio.current_task()
                if not pending.cancelled() or (task is not None and task.cancelling()):
                    raise
                cached = self.values.get(key)
                if cached and cached[0] > time.monotonic():
                    return cached[1]
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = future
        try:
            value = await create()
            if value:
                self.values[key] = (time.monotonic() + self.ttl, value)
                self.values.move_to_end(key)
                if len(self.values) > self.capacity:
                    self.values.popitem(last=False)
            future.set_result(value)
            return value
        except asyncio.CancelledError:
            future.cancel()
            raise
        except Exception as exc:
            future.set_exception(exc)
            future.exception()
            raise
        finally:
            self.pending.pop(key, None)
