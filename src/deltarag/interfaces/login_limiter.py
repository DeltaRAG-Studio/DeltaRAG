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
    def _key(peer: str, email: str) -> _Key:
        return email.strip().lower(), peer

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
        recent = self._recent(self._key(peer, email), now)
        if len(recent) >= self.limit:
            retry = recent[0] + self.window_seconds - now
            raise HTTPException(
                status_code=429, detail="Too many failed sign-in attempts.",
                headers={"Retry-After": str(ceil(retry))},
            )

    def fail(self, peer: str, email: str) -> None:
        now = monotonic()
        key = self._key(peer, email)
        bucket = self._recent(key, now)
        if len(bucket) < self.limit:
            bucket.append(now)
            self._failures[key] = bucket
            self._failures.move_to_end(key)
        while len(self._failures) > self.max_keys:
            self._failures.popitem(last=False)

    def reset(self, peer: str, email: str) -> None:
        self._failures.pop(self._key(peer, email), None)
