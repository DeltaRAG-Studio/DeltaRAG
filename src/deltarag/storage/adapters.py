from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from deltarag.config import (
    DEFAULT_QDRANT_DELETED_THRESHOLD,
    DEFAULT_QDRANT_VACUUM_MIN_VECTOR_NUMBER,
    StorageConfig,
)

# ==============================================================================
# 1. Pluggable Object Store Contract (Local CAS vs RustFS / S3-Compatible)
# ==============================================================================


class BlobStore(ABC):
    """Content-addressable blob storage interface (LocalCAS or RustFS S3)."""

    backend_name: str

    @abstractmethod
    def put_bytes(self, data: bytes, ext: str = ".png") -> tuple[str, str, int]:
        """Store bytes content-addressed; return (uri, sha256, size_bytes)."""

    @abstractmethod
    def read_bytes(self, uri: str) -> bytes | None:
        ...

    @abstractmethod
    def delete_blob(self, uri: str) -> bool:
        ...

    @abstractmethod
    def stats(self) -> tuple[int, int]:
        ...


class RustFSBlobStore(BlobStore):
    """S3-compatible CAS blob adapter targeting RustFS (pure AWS SigV4 over httpx).

    Uses path-style S3 URLs (`{endpoint}/{bucket}/{key}`) compatible with RustFS/MinIO
    without requiring heavy SDKs at import time.
    """

    backend_name = "rustfs_s3"

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        timeout: float = 15.0,
    ) -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.bucket = bucket.strip("/")
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self.timeout = timeout

    def _sigv4_headers(
        self, method: str, key: str, payload: bytes, content_type: str = "application/octet-stream"
    ) -> tuple[str, dict[str, str]]:
        parsed = urlparse(self.endpoint_url)
        host = parsed.netloc
        clean_key = key.lstrip("/")
        canonical_uri = quote(f"/{self.bucket}/{clean_key}" if clean_key else f"/{self.bucket}", safe="/-._~")
        url = f"{self.endpoint_url}{canonical_uri}"

        now = datetime.now(UTC)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(payload).hexdigest()

        headers = {
            "host": host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if method == "PUT":
            headers["content-type"] = content_type

        signed_keys = sorted(headers.keys())
        canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in signed_keys)
        signed_headers = ";".join(signed_keys)
        canonical_request = (
            f"{method}\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
        )

        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )

        def _sign(k: bytes, msg: str) -> bytes:
            return hmac.new(k, msg.encode("utf-8"), hashlib.sha256).digest()

        k_date = _sign(f"AWS4{self.secret_key}".encode(), date_stamp)
        k_region = _sign(k_date, self.region)
        k_service = _sign(k_region, "s3")
        k_signing = _sign(k_service, "aws4_request")
        signature = hmac.new(
            k_signing, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        req_headers = {
            "X-Amz-Date": amz_date,
            "X-Amz-Content-Sha256": payload_hash,
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={self.access_key}/{scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}"
            ),
        }
        if method == "PUT":
            req_headers["Content-Type"] = content_type
        return url, req_headers

    def ensure_bucket(self) -> None:
        url, headers = self._sigv4_headers("PUT", "", b"")
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            resp = client.put(url, headers=headers, content=b"")
            if resp.status_code not in {200, 204, 409}:
                resp.raise_for_status()

    def put_bytes(self, data: bytes, ext: str = ".png") -> tuple[str, str, int]:
        sha = hashlib.sha256(data).hexdigest()
        clean_ext = ext if ext.startswith(".") else f".{ext}"
        key = f"blobs/{sha[:2]}/{sha}{clean_ext}"
        self.put_at_uri(key, data)
        return key, sha, len(data)

    def put_at_uri(self, key: str, data: bytes) -> None:
        url, headers = self._sigv4_headers("PUT", key, data)
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            resp = client.put(url, headers=headers, content=data)
            if resp.status_code == 404:
                self.ensure_bucket()
                url, headers = self._sigv4_headers("PUT", key, data)
                resp = client.put(url, headers=headers, content=data)
            resp.raise_for_status()

    def read_bytes(self, uri: str) -> bytes | None:
        url, headers = self._sigv4_headers("GET", uri, b"")
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            resp = client.get(url, headers=headers)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.content

    def delete_blob(self, uri: str) -> bool:
        url, headers = self._sigv4_headers("DELETE", uri, b"")
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            resp = client.delete(url, headers=headers)
            return resp.status_code in {200, 204}

    def stats(self) -> tuple[int, int]:
        return (0, 0)

    async def ping(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
                for path in ("/health", "/minio/health/live"):
                    resp = await client.get(f"{self.endpoint_url}{path}")
                    if resp.status_code < 500:
                        return True, f"HTTP {resp.status_code}"
                return False, f"HTTP {resp.status_code}"
        except Exception as exc:
            return False, str(exc)[:160]


# ==============================================================================
# 2. Pluggable Vector Engine Adapter (Qdrant REST v1 with Bi-Temporal Filters)
# ==============================================================================


class VectorStoreAdapter(ABC):
    """Pluggable external vector search engine contract (Qdrant / pgvector / embedded)."""

    backend_name: str

    @abstractmethod
    async def ensure_collection(self, name: str, dimensions: int) -> None:
        ...

    @abstractmethod
    async def upsert_points(self, name: str, points: list[dict[str, Any]]) -> None:
        ...

    @abstractmethod
    async def search_points(
        self,
        name: str,
        vector: list[float],
        *,
        top_k: int = 20,
        filters: dict[str, Any] | None = None,
    ) -> list[tuple[str, float, dict[str, Any]]]:
        ...

    @abstractmethod
    async def delete_points(self, name: str, point_ids: list[str]) -> None:
        ...

    @abstractmethod
    async def ping(self) -> tuple[bool, str]:
        ...


class QdrantVectorAdapter(VectorStoreAdapter):
    """Async Qdrant HTTP adapter supporting tenant + modality + bi-temporal payload filters."""

    backend_name = "qdrant"

    def __init__(
        self,
        *,
        url: str,
        api_key: str = "",
        collection_prefix: str = "deltarag_",
        timeout: float = 15.0,
        deleted_threshold: float = DEFAULT_QDRANT_DELETED_THRESHOLD,
        vacuum_min_vector_number: int = DEFAULT_QDRANT_VACUUM_MIN_VECTOR_NUMBER,
    ) -> None:
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.collection_prefix = collection_prefix
        self.timeout = timeout
        self.optimizers_config = {
            "deleted_threshold": deleted_threshold,
            "vacuum_min_vector_number": vacuum_min_vector_number,
        }

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["api-key"] = self.api_key
        return h

    def _col(self, name: str) -> str:
        if re.fullmatch(r"[a-zA-Z0-9._-]+", name):
            return f"{self.collection_prefix}{name}"
        slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", name).strip("_")[:24]
        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
        suffix = f"{slug}_{digest}" if slug else digest
        return f"{self.collection_prefix}{suffix}"

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        url = f"{self.url}/collections/{self._col(name)}"
        headers = self._headers()
        optimizer_payload = {"optimizers_config": self.optimizers_config}
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            check = await client.get(url, headers=headers)
            if check.status_code == 404:
                response = await client.put(
                    url,
                    headers=headers,
                    json={
                        "vectors": {"size": dimensions, "distance": "Cosine"},
                        **optimizer_payload,
                    },
                )
                if response.status_code != 409:
                    response.raise_for_status()
                    return
                # Another worker created the collection after the initial GET.
                check = await client.get(url, headers=headers)

            check.raise_for_status()
            existing = check.json()["result"]["config"]["optimizer_config"]
            if any(existing.get(key) != value for key, value in self.optimizers_config.items()):
                response = await client.patch(url, headers=headers, json=optimizer_payload)
                response.raise_for_status()

    async def upsert_points(self, name: str, points: list[dict[str, Any]]) -> None:
        if not points:
            return
        col = self._col(name)
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            resp = await client.put(
                f"{self.url}/collections/{col}/points?wait=true",
                headers=self._headers(),
                json={"points": points},
            )
            resp.raise_for_status()

    async def scroll_ids(self, name: str) -> list[str]:
        col = self._col(name)
        point_ids: list[str] = []
        offset = None
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            while True:
                body = {"limit": 256, "with_payload": False, "with_vector": False}
                if offset is not None:
                    body["offset"] = offset
                response = await client.post(
                    f"{self.url}/collections/{col}/points/scroll", headers=self._headers(), json=body,
                )
                response.raise_for_status()
                result = response.json()["result"]
                point_ids.extend(str(point["id"]) for point in result["points"])
                offset = result.get("next_page_offset")
                if offset is None:
                    return point_ids

    async def search_points(
        self,
        name: str,
        vector: list[float],
        *,
        top_k: int = 20,
        filters: dict[str, Any] | None = None,
    ) -> list[tuple[str, float, dict[str, Any]]]:
        col = self._col(name)
        must: list[dict[str, Any]] = []
        for k, v in (filters or {}).items():
            if v is None:
                continue
            if isinstance(v, dict) and ("lte" in v or "gt" in v or "gte" in v or "lt" in v):
                must.append({"key": k, "range": v})
            else:
                must.append({"key": k, "match": {"value": v}})
        body: dict[str, Any] = {"query": vector, "limit": top_k, "with_payload": True}
        if must:
            body["filter"] = {"must": must}

        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            resp = await client.post(
                f"{self.url}/collections/{col}/points/query",
                headers=self._headers(),
                json=body,
            )
            resp.raise_for_status()
            rows = (resp.json().get("result") or {}).get("points", [])
            return [
                (str(r["id"]), float(r["score"]), dict(r.get("payload") or {}))
                for r in rows
            ]

    async def delete_points(self, name: str, point_ids: list[str]) -> None:
        if not point_ids:
            return
        col = self._col(name)
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            resp = await client.post(
                f"{self.url}/collections/{col}/points/delete?wait=true",
                headers=self._headers(),
                json={"points": point_ids},
            )
            resp.raise_for_status()

    async def ping(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
                resp = await client.get(f"{self.url}/healthz", headers=self._headers())
                return resp.status_code == 200, f"HTTP {resp.status_code}"
        except Exception as exc:
            return False, str(exc)[:160]


# ==============================================================================
# 3. Pluggable Event & Cache Bus (In-Memory vs Redis for Background Streams)
# ==============================================================================


class EventCacheBus(ABC):
    """Pub/Sub + Stream replay buffer interface (In-Memory today, Redis for multi-worker)."""

    backend_name: str

    @abstractmethod
    async def publish_event(self, stream_id: str, event: dict[str, Any]) -> None:
        ...

    @abstractmethod
    async def finish_stream(self, stream_id: str) -> None:
        ...

    @abstractmethod
    async def subscribe(
        self, stream_id: str, *, from_index: int = 0
    ) -> AsyncIterator[dict[str, Any]]:
        ...

    @abstractmethod
    async def is_active(self, stream_id: str) -> bool:
        ...

    @abstractmethod
    async def snapshot(self, stream_id: str) -> dict[str, Any] | None:
        ...


class InMemoryEventBus(EventCacheBus):
    """Zero-dependency in-process event replay & fan-out bus powering background LLM streams."""

    backend_name = "memory"

    def __init__(self, max_retained_streams: int = 100) -> None:
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._done: dict[str, bool] = {}
        self._conds: dict[str, asyncio.Condition] = {}
        self._max_retained = max_retained_streams

    def begin_stream(self, stream_id: str) -> None:
        # Evict oldest completed streams if exceeding retention limit
        if len(self._events) >= self._max_retained:
            for sid in list(self._events.keys()):
                if self._done.get(sid):
                    self._events.pop(sid, None)
                    self._done.pop(sid, None)
                    self._conds.pop(sid, None)
                    if len(self._events) < self._max_retained:
                        break
        self._events[stream_id] = []
        self._done[stream_id] = False
        self._conds[stream_id] = asyncio.Condition()

    async def publish_event(self, stream_id: str, event: dict[str, Any]) -> None:
        if stream_id not in self._events:
            self.begin_stream(stream_id)
        cond = self._conds[stream_id]
        async with cond:
            self._events[stream_id].append(event)
            cond.notify_all()

    async def finish_stream(self, stream_id: str) -> None:
        if stream_id not in self._conds:
            return
        cond = self._conds[stream_id]
        async with cond:
            self._done[stream_id] = True
            cond.notify_all()

    async def subscribe(
        self, stream_id: str, *, from_index: int = 0
    ) -> AsyncIterator[dict[str, Any]]:
        if stream_id not in self._conds:
            return
        cond = self._conds[stream_id]
        idx = from_index
        while True:
            async with cond:
                while idx >= len(self._events.get(stream_id, [])) and not self._done.get(
                    stream_id, True
                ):
                    await cond.wait()
                batch = list(self._events.get(stream_id, [])[idx:])
                done = self._done.get(stream_id, True)
            for ev in batch:
                idx += 1
                yield ev
            if done and idx >= len(self._events.get(stream_id, [])):
                break

    async def is_active(self, stream_id: str) -> bool:
        return stream_id in self._done and not self._done[stream_id]

    async def snapshot(self, stream_id: str) -> dict[str, Any] | None:
        if stream_id not in self._events:
            return None
        return {
            "stream_id": stream_id,
            "active": not self._done.get(stream_id, True),
            "event_count": len(self._events[stream_id]),
            "events": list(self._events[stream_id]),
        }


class RedisEventBus(InMemoryEventBus):
    """Redis-backed event bus adapter (uses redis.asyncio when installed, graceful fallback)."""

    backend_name = "redis"

    def __init__(self, redis_url: str, prefix: str = "deltarag:") -> None:
        super().__init__()
        self.redis_url = redis_url
        self.prefix = prefix
        self._redis: Any = None

    async def _client(self) -> Any:
        if self._redis is not None:
            return self._redis
        import redis.asyncio as aioredis  # type: ignore[import-not-found]

        self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
        return self._redis

    async def publish_event(self, stream_id: str, event: dict[str, Any]) -> None:
        await super().publish_event(stream_id, event)
        try:
            r = await self._client()
            key = f"{self.prefix}stream:{stream_id}"
            await r.rpush(key, json.dumps(event, ensure_ascii=False))
            await r.expire(key, 3600)
        except Exception:
            # Keep local replay buffer working even if Redis is temporarily unreachable
            return

    async def read_redis_events(self, stream_id: str) -> list[dict[str, Any]]:
        r = await self._client()
        key = f"{self.prefix}stream:{stream_id}"
        raw_items = await r.lrange(key, 0, -1)
        return [json.loads(x) for x in raw_items]

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def ping(self) -> tuple[bool, str]:
        try:
            r = await self._client()
            pong = await r.ping()
            return bool(pong), "PONG" if pong else "No response"
        except Exception as exc:
            return False, str(exc)[:160]


def _public_endpoint(value: str) -> str:
    try:
        parsed = urlparse(value)
        if parsed.scheme in {"postgres", "postgresql", "redis", "rediss", "http", "https"} and parsed.hostname:
            authority = parsed.netloc.rsplit("@", 1)[-1]
            return f"{parsed.scheme}://{authority}"
    except ValueError:
        pass
    return ""


def inspect_infrastructure_readiness(
    cfg: StorageConfig,
    *,
    parser_backend: str = "",
    mineru_endpoint: str = "",
    demo_enabled: bool = False,
    demo_workspace: str = "",
) -> list[dict[str, Any]]:
    """Summarize pluggable infra connectors for the engine settings page.

    MinerU and demo mode appear only while this process is actually using them.
    """
    items = [
        {
            "id": "postgresql",
            "name": "PostgreSQL + ParadeDB",
            "active": cfg.backend == "postgres",
            "mode": "pgvector + BM25" if cfg.backend == "postgres" else "SQLite local (switch via DELTARAG_STORAGE_BACKEND=postgres)",
            "endpoint": _public_endpoint(cfg.postgres_dsn),
        },
        {
            "id": "rustfs",
            "name": "RustFS (S3 CAS)",
            "active": cfg.object_store_backend == "rustfs_s3",
            "mode": f"Bucket: {cfg.s3_bucket}" if cfg.object_store_backend == "rustfs_s3" else "Local filesystem CAS (switch via DELTARAG_OBJECT_STORE=rustfs_s3)",
            "endpoint": _public_endpoint(cfg.s3_endpoint_url),
        },
        {
            "id": "qdrant",
            "name": "Qdrant Vector DB",
            "active": cfg.vector_backend == "qdrant",
            "mode": f"Prefix: {cfg.qdrant_collection_prefix}" if cfg.vector_backend == "qdrant" else "Embedded cosine / pgvector (switch via DELTARAG_VECTOR_BACKEND=qdrant)",
            "endpoint": _public_endpoint(cfg.qdrant_url),
        },
        {
            "id": "redis",
            "name": "Redis Stream & Cache Bus",
            "active": cfg.cache_backend == "redis",
            "mode": f"Prefix: {cfg.redis_prefix}" if cfg.cache_backend == "redis" else "In-memory replay bus (switch via DELTARAG_CACHE_BACKEND=redis)",
            "endpoint": _public_endpoint(cfg.redis_url),
        },
    ]
    mineru = mineru_endpoint.strip()
    if parser_backend == "mineru" or mineru:
        host = (urlparse(mineru).hostname or "").lower() if mineru else ""
        if host == "mineru.net" or host.endswith(".mineru.net"):
            mode = "Official cloud"
        elif mineru:
            mode = "Remote parser"
        else:
            mode = "Parser backend"
        items.append({
            "id": "mineru",
            "name": "MinerU",
            "active": True,
            "mode": mode,
            "endpoint": _public_endpoint(mineru),
        })
    if demo_enabled:
        items.append({
            "id": "demo",
            "name": "Demo mode",
            "active": True,
            "mode": demo_workspace.strip() or "Sandbox workspace",
            "endpoint": "",
        })
    return items
