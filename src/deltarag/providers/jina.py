"""Jina Search Foundation API adapters for dense embedding and reranking."""

from __future__ import annotations

import math
from typing import Any

import httpx

from deltarag.config import (
    JINA_BASE_URL,
    EmbeddingModelConfig,
    RerankerModelConfig,
    jina_vision_capable,
)
from deltarag.providers.base import (
    BaseEmbedder,
    BaseReranker,
    ModalInput,
    RankedItem,
    mrl_truncate_and_normalize,
)
from deltarag.providers.key_pool import ProviderKeyPool
from deltarag.providers.local_net import runtime_model_http_options
from deltarag.token_counts import capture_provider_usage


class _JinaClient:
    def __init__(
        self,
        cfg: EmbeddingModelConfig | RerankerModelConfig,
        key_pool: ProviderKeyPool | None,
        resource: str,
        allow_local: bool,
    ) -> None:
        self.cfg = cfg
        self.key_pool = key_pool
        base = (cfg.base_url or JINA_BASE_URL).rstrip("/")
        self.endpoint = base if base.endswith(f"/{resource}") else (
            f"{base}/{resource}" if base.endswith("/v1") else f"{base}/v1/{resource}"
        )
        self.client = httpx.AsyncClient(timeout=cfg.timeout_seconds, **runtime_model_http_options(base, allow_local=allow_local))

    async def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.key_pool and self.key_pool.managed(self.cfg):
            response = await self.key_pool.post(self.cfg, self.client, self.endpoint, json=payload)
        else:
            key = self.cfg.resolved_api_key()
            if not key:
                raise RuntimeError("Jina API key is missing. Configure a key or set JINA_API_KEY.")
            response = await self.client.post(
                self.endpoint, headers={"Authorization": f"Bearer {key}"}, json=payload,
            )
        response.raise_for_status()
        return capture_provider_usage(response.json())

    async def close(self) -> None:
        await self.client.aclose()


def _visual_input(item: ModalInput) -> dict[str, str]:
    if uri := item.to_data_uri():
        return {"image": uri}
    return {"text": item.text or " "}


class JinaMultimodalEmbedder(BaseEmbedder):
    provider_name = "jina"

    def __init__(self, cfg: EmbeddingModelConfig, key_pool: ProviderKeyPool | None = None, *, allow_local: bool = True) -> None:
        self.model_name = cfg.model
        self.dimensions = cfg.dimensions
        self.supports_vision = cfg.supports_vision and jina_vision_capable("embedding", cfg.model)
        self._batch_size = max(1, cfg.batch_size)
        self._api = _JinaClient(cfg, key_pool, "embeddings", allow_local)

    def supports_input(self, item: ModalInput) -> bool:
        return self.supports_vision or bool(item.text.strip()) or not item.image_bytes

    async def _embed(self, items: list[ModalInput], task: str) -> list[list[float]]:
        if any(not self.supports_input(item) for item in items):
            raise ValueError(f"'{self.model_name}' supports text embeddings only.")

        vectors: list[list[float]] = []
        for offset in range(0, len(items), self._batch_size):
            batch = items[offset : offset + self._batch_size]
            inputs = (
                [_visual_input(item) for item in batch]
                if self.supports_vision
                else [item.text or " " for item in batch]
            )
            data = await self._api.post({
                "model": self.model_name,
                "task": task,
                "dimensions": self.dimensions,
                "embedding_type": "float",
                "input": inputs,
            })
            rows = sorted(data["data"], key=lambda row: row["index"])
            if [row["index"] for row in rows] != list(range(len(batch))):
                raise RuntimeError("Jina returned unexpected embedding indices.")
            for row in rows:
                vector = row["embedding"]
                if len(vector) != self.dimensions or any(not math.isfinite(v) for v in vector):
                    raise RuntimeError(f"Jina returned an invalid {self.dimensions}-dimension embedding.")
                vectors.append(mrl_truncate_and_normalize(vector, self.dimensions))
        return vectors

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        return await self._embed(items, "retrieval.passage")

    async def embed_query(self, query: ModalInput) -> list[float]:
        return (await self._embed([query], "retrieval.query"))[0]

    async def close(self) -> None:
        await self._api.close()


class JinaReranker(BaseReranker):
    provider_name = "jina"

    def __init__(self, cfg: RerankerModelConfig, key_pool: ProviderKeyPool | None = None, *, allow_local: bool = True) -> None:
        self.model_name = cfg.model
        self._multimodal_schema = jina_vision_capable("reranker", cfg.model)
        self.supports_vision = cfg.supports_vision and self._multimodal_schema
        self._api = _JinaClient(cfg, key_pool, "rerank", allow_local)

    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int,
    ) -> list[RankedItem]:
        if not documents or top_n <= 0:
            return []
        if self.supports_vision:
            inputs: list[dict[str, str]] | list[str] = [_visual_input(doc) for doc in documents]
        elif self._multimodal_schema:
            inputs = [{"text": doc.text or " "} for doc in documents]
        else:
            inputs = [doc.text or " " for doc in documents]
        image_query = query.to_data_uri() if self.supports_vision else None
        count = min(top_n, len(documents))
        data = await self._api.post({
            "model": self.model_name,
            "query": {"image": image_query} if image_query else query.text or " ",
            "documents": inputs,
            "top_n": count,
            "return_documents": False,
        })
        results = [RankedItem(index=row["index"], score=float(row["relevance_score"])) for row in data["results"]]
        indices = {result.index for result in results}
        if len(indices) != len(results) or any(not 0 <= index < len(documents) for index in indices):
            raise RuntimeError("Jina returned unexpected reranking indices.")
        if any(not math.isfinite(result.score) for result in results):
            raise RuntimeError("Jina returned a non-finite relevance score.")
        return results[:count]

    async def close(self) -> None:
        await self._api.close()
