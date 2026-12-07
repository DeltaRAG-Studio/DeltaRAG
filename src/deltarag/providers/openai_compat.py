from __future__ import annotations

import httpx

from deltarag.config import EmbeddingModelConfig, RerankerModelConfig
from deltarag.providers.base import (
    BaseEmbedder,
    BaseReranker,
    ModalInput,
    RankedItem,
    mrl_truncate_and_normalize,
)
from deltarag.providers.key_pool import ProviderKeyPool
from deltarag.providers.local_net import runtime_model_client
from deltarag.token_counts import capture_provider_usage


class OpenAICompatEmbedder(BaseEmbedder):
    """Standard OpenAI-compatible /v1/embeddings adapter (SiliconFlow, OpenAI, OneAPI, etc.)."""

    def __init__(
        self, cfg: EmbeddingModelConfig, key_pool: ProviderKeyPool | None = None,
        *, allow_local: bool = True,
    ) -> None:
        self.cfg = cfg
        self._key_pool = key_pool
        self.provider_name = "openai_compat"
        self.model_name = cfg.model
        self.dimensions = cfg.dimensions
        self.supports_vision = False
        self._base_url = cfg.base_url.rstrip("/")
        self._client = runtime_model_client(
            self._base_url, timeout=cfg.timeout_seconds, allow_local=allow_local,
        )

    async def _post(self, url: str, **kwargs) -> httpx.Response:
        if self._key_pool:
            return await self._key_pool.post(self.cfg, self._client, url, **kwargs)
        return await self._client.post(url, **kwargs)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if key := self.cfg.resolved_api_key():
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _endpoint_url(self, suffix: str) -> str:
        clean_suffix = suffix.lstrip("/")
        if self._base_url.endswith(f"/{clean_suffix}"):
            return self._base_url
        if self._base_url.endswith("/v1"):
            return f"{self._base_url}/{clean_suffix}"
        return f"{self._base_url}/v1/{clean_suffix}"

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        if not items:
            return []
        texts = [it.text.strip() or "[visual region]" for it in items]
        all_vecs: list[list[float]] = []
        bs = max(1, self.cfg.batch_size)
        for i in range(0, len(texts), bs):
            batch = texts[i : i + bs]
            payload: dict = {
                "model": self.model_name,
                "input": batch,
                "encoding_format": "float",
            }
            if self.dimensions:
                payload["dimensions"] = self.dimensions
            resp = await self._post(
                self._endpoint_url("/embeddings"),
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            rows = sorted(capture_provider_usage(resp.json())["data"], key=lambda r: r["index"])
            for r in rows:
                all_vecs.append(mrl_truncate_and_normalize(r["embedding"], self.dimensions))
        return all_vecs

    async def close(self) -> None:
        await self._client.aclose()


class OpenAICompatReranker(BaseReranker):
    """Standard Cohere / Jina / SiliconFlow /v1/rerank adapter."""

    def __init__(
        self, cfg: RerankerModelConfig, key_pool: ProviderKeyPool | None = None,
        *, allow_local: bool = True,
    ) -> None:
        self.cfg = cfg
        self._key_pool = key_pool
        self.provider_name = "openai_compat"
        self.model_name = cfg.model
        self.supports_vision = False
        self._base_url = cfg.base_url.rstrip("/")
        self._client = runtime_model_client(
            self._base_url, timeout=cfg.timeout_seconds, allow_local=allow_local,
        )

    async def _post(self, url: str, **kwargs) -> httpx.Response:
        if self._key_pool:
            return await self._key_pool.post(self.cfg, self._client, url, **kwargs)
        return await self._client.post(url, **kwargs)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if key := self.cfg.resolved_api_key():
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _endpoint_url(self, suffix: str) -> str:
        clean_suffix = suffix.lstrip("/")
        if self._base_url.endswith(f"/{clean_suffix}"):
            return self._base_url
        if self._base_url.endswith("/v1"):
            return f"{self._base_url}/{clean_suffix}"
        return f"{self._base_url}/v1/{clean_suffix}"

    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int
    ) -> list[RankedItem]:
        if not documents:
            return []
        payload = {
            "model": self.model_name,
            "query": query.text or " ",
            "documents": [d.text or "[visual region]" for d in documents],
            "top_n": min(top_n, len(documents)),
        }
        resp = await self._post(
            self._endpoint_url("/rerank"),
            headers=self._headers(),
            json=payload,
        )
        resp.raise_for_status()
        rows = capture_provider_usage(resp.json()).get("results", [])
        return [
            RankedItem(index=int(r["index"]), score=float(r["relevance_score"]))
            for r in rows
        ]

    async def close(self) -> None:
        await self._client.aclose()
