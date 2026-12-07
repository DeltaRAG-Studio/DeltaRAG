"""Encrypt provider credentials and rotate keys for one upstream endpoint/model."""

from __future__ import annotations

import time
from collections import defaultdict
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import httpx

from deltarag.security import SecretBox, mask_secret
from deltarag.storage.base import StorageBackend

SETTING = "provider_key_pool"


class ProviderKeysUnavailable(httpx.RequestError):
    pass


@dataclass
class KeyHealth:
    failures: int = 0
    until: float = 0
    probing: bool = False


@dataclass(frozen=True)
class KeyAttempt:
    id: str
    secret: str = field(repr=False)


class ProviderKeyPool:
    def __init__(self, storage: StorageBackend, secrets: SecretBox) -> None:
        self.storage = storage
        self.secrets = secrets
        self._items: list[dict[str, Any]] = []
        self._rounds: dict[tuple[str, str, str], int] = defaultdict(int)
        self._health: dict[str, KeyHealth] = {}

    async def refresh(self) -> None:
        row = await self.storage.get_setting(SETTING)
        self._items = row[0]["items"] if row else []

    async def save(self, key_id: str | None, fields: dict[str, Any] | None, *, require_existing: bool = False) -> None:
        key_id = key_id or uuid4().hex
        for _ in range(8):
            row = await self.storage.get_setting(SETTING)
            items, updated = (row[0]["items"], row[1]) if row else ([], None)
            previous = next((item for item in items if item["id"] == key_id), None)
            if require_existing and previous is None:
                raise KeyError(key_id)
            if fields is None:
                if previous is None:
                    raise KeyError(key_id)
                records = [item for item in items if item["id"] != key_id]
            else:
                record = {**(previous or {}), **fields, "id": key_id}
                if not record.get("encrypted"):
                    raise ValueError("A new key must include an API key.")
                if previous and "encrypted" not in fields and (
                    previous["provider"], previous["base_url"]
                ) != (record["provider"], record["base_url"]):
                    raise ValueError("Enter a new API key when changing its provider or endpoint.")
                records = [record if item["id"] == key_id else item for item in items]
                if previous is None:
                    if len(records) >= 100:
                        raise ValueError("The platform key pool supports up to 100 keys.")
                    records.append(record)
            if await self.storage.compare_and_put_setting(SETTING, {"items": records}, updated):
                self._items = records
                self._health.pop(key_id, None)
                return
        raise RuntimeError("The key pool changed concurrently. Reload and retry.")

    def views(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        return [
            {
                **{key: value for key, value in item.items() if key != "encrypted"},
                "masked_key": mask_secret(self.secrets.decrypt(item["encrypted"]) or ""),
                "cooldown_seconds": max(0, int(self._health.get(item["id"], KeyHealth()).until - now + 0.99)),
            }
            for item in self._items
        ]

    def _matching(self, cfg: Any, model: str) -> list[dict[str, Any]]:
        if getattr(cfg, "public_endpoint_only", False) or cfg.provider not in {
            "dashscope", "deepseek", "jina", "openai_compat", "vllm",
        }:
            return []
        return [
            item for item in self._items
            if item["enabled"] and item["provider"] == cfg.provider
            and item["base_url"] == cfg.base_url.rstrip("/")
            and (not item["models"] or model in item["models"])
        ]

    def managed(self, cfg: Any, model: str | None = None) -> bool:
        return bool(self._matching(cfg, model or cfg.model))

    def candidates(self, cfg: Any, model: str) -> list[KeyAttempt]:
        matching = self._matching(cfg, model)
        if not matching:
            return []
        identity = (cfg.provider, cfg.base_url, model)
        offset = self._rounds[identity] % len(matching)
        self._rounds[identity] = (offset + 1) % len(matching)
        now = time.monotonic()
        return [
            KeyAttempt(item["id"], secret)
            for item in matching[offset:] + matching[:offset]
            if (health := self._health.get(item["id"], KeyHealth())).until <= now
            and not health.probing and (secret := self.secrets.decrypt(item["encrypted"]))
        ]

    def _acquire(self, attempt: KeyAttempt) -> bool:
        health = self._health.setdefault(attempt.id, KeyHealth())
        if health.until > time.monotonic() or health.probing:
            return False
        if health.until:
            health.probing = True
        return True

    def _failed(self, attempt: KeyAttempt, status: int = 0, retry_after: str = "") -> None:
        health = self._health.setdefault(attempt.id, KeyHealth())
        health.probing = False
        health.failures += 1
        if status in {401, 403}:
            cooldown = 120
        elif status == 429:
            cooldown = min(300, max(15, int(retry_after))) if retry_after.isascii() and retry_after.isdecimal() and len(retry_after) < 8 else 30
        elif health.failures >= 2:
            cooldown = 20
        else:
            return
        health.until = time.monotonic() + cooldown

    @asynccontextmanager
    async def open(self, cfg: Any, model: str, headers: dict[str, str], opener):
        if not self.managed(cfg, model):
            async with opener(headers) as response:
                yield response
            return

        for attempt in self.candidates(cfg, model):
            if not self._acquire(attempt):
                continue
            ready = False
            context: AbstractAsyncContextManager = opener({**headers, "Authorization": f"Bearer {attempt.secret}"})
            try:
                async with context as response:
                    status = response.status_code
                    if status in {401, 403, 429} or status >= 500:
                        self._failed(attempt, status, response.headers.get("Retry-After", ""))
                        continue
                    self._health.pop(attempt.id, None)
                    ready = True
                    yield response
                    return
            except httpx.TransportError:
                if ready:
                    raise
                self._failed(attempt)
            finally:
                if health := self._health.get(attempt.id):
                    health.probing = False
        raise ProviderKeysUnavailable("No provider API key is available for this model. Check the key pool or retry.")

    async def post(self, cfg: Any, client: httpx.AsyncClient, url: str, **kwargs: Any) -> httpx.Response:
        if not self.managed(cfg):
            return await client.post(url, **kwargs)
        headers = kwargs.pop("headers", {})
        async with self.open(cfg, cfg.model, headers, lambda h: client.stream("POST", url, headers=h, **kwargs)) as response:
            await response.aread()
            return response
