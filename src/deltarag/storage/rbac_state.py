"""Optimistic transactions for the persisted RBAC document."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, TypeVar

from deltarag.storage.tenant_context import system_rls_bypass

if TYPE_CHECKING:
    from asyncio import Lock

    from deltarag.storage.base import StorageBackend


T = TypeVar("T")


class RbacStateStore:
    def __init__(
        self, storage: StorageBackend, key: str, empty: Callable[[], dict[str, Any]], lock: Lock,
    ) -> None:
        self.storage = storage
        self.key = key
        self.empty = empty
        self.lock = lock

    async def load(self) -> tuple[dict[str, Any], datetime | None]:
        with system_rls_bypass("Load platform RBAC identities and sessions"):
            row = await self.storage.get_setting(self.key)
        if row is None:
            return self.empty(), None
        state, version = row
        if not isinstance(state, dict) or "tenants" not in state:
            return self.empty(), version
        return state, version

    async def mutate(self, update: Callable[[dict[str, Any], Callable[[], None]], T]) -> T:
        """Replay an in-memory update against the latest state on conflicts."""
        async with self.lock:
            for _ in range(8):
                state, version = await self.load()
                changed = False

                def commit() -> None:
                    nonlocal changed
                    changed = True

                try:
                    result = update(state, commit)
                except ValueError:
                    # Invalid password reset attempts still update the attempt count.
                    if not changed or await self._compare_and_put(state, version):
                        raise
                else:
                    if not changed or await self._compare_and_put(state, version):
                        return result
        raise RuntimeError("RBAC state was updated concurrently. Retry the operation.")

    async def _compare_and_put(self, state: dict[str, Any], version: datetime | None) -> bool:
        with system_rls_bypass("Persist platform RBAC identities and sessions"):
            return await self.storage.compare_and_put_setting(self.key, state, version)
