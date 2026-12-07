"""Track consecutive password failures in a rolling window per account and peer."""

from __future__ import annotations

from asyncio import Lock
from collections import OrderedDict, deque
from math import ceil
from time import monotonic

from fastapi import HTTPException

_Key = tuple[str, ...]


class LoginRateLimiter:
    window_seconds = 300
    limit = 5
    max_keys = 20_000

    def __init__(self) -> None:
        self._failures: OrderedDict[_Key, deque[float]] = OrderedDict()
        self._locks = tuple(Lock() for _ in range(128))

    def account_lock(self, email: str) -> Lock:
        return self._locks[hash(email.strip().lower()) % len(self._locks)]

    @staticmethod
    def _keys(peer: str, email: str) -> tuple[_Key, _Key]:
        normalized = email.strip().lower()
        return (normalized,), (normalized, peer)

    def _recent(self, key: _Key, now: float) -> deque[float]:
        bucket = self._failures.get(key)
        if bucket is None:
            return deque(maxlen=self.limit)
        while bucket and bucket[0] <= now - self.window_seconds:
            bucket.popleft()
        if not bucket:
            self._failures.pop(key, None)
        return bucket

    def check(self, peer: str, email: str) -> None:
        now = monotonic()
        retry = 0.0
        for key in self._keys(peer, email):
            recent = self._recent(key, now)
            if len(recent) >= self.limit:
                retry = max(retry, recent[0] + self.window_seconds - now)
        if retry > 0:
            raise HTTPException(
                status_code=429, detail="Too many failed sign-in attempts.",
                headers={"Retry-After": str(ceil(retry))},
            )

    def fail(self, peer: str, email: str) -> None:
        now = monotonic()
        for key in self._keys(peer, email):
            bucket = self._recent(key, now)
            if len(bucket) < self.limit:
                bucket.append(now)
                self._failures[key] = bucket
                self._failures.move_to_end(key)
        while len(self._failures) > self.max_keys:
            self._failures.popitem(last=False)

    def reset(self, email: str) -> None:
        normalized = email.strip().lower()
        for key in tuple(self._failures):
            if key[0] == normalized:
                del self._failures[key]
