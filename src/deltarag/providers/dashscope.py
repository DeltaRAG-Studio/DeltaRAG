from __future__ import annotations

import asyncio
import random

import httpx

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


async def _post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    json_payload: dict[str, object],
    max_retries: int = 6,
) -> httpx.Response:
    """POST with exponential backoff on HTTP 429/5xx rate-limit or transient errors."""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.post(url, headers=headers, json=json_payload)
            if resp.status_code not in _RETRYABLE_STATUS_CODES or attempt == max_retries:
                resp.raise_for_status()
                return resp
            retry_after = resp.headers.get("retry-after")
            if retry_after:
                try:
                    delay = float(retry_after)
                except ValueError:
                    delay = min(12.0, 0.7 * (2**attempt))
            else:
                delay = min(12.0, 0.7 * (2**attempt)) + random.uniform(0.05, 0.35)
            await asyncio.sleep(delay)
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt == max_retries:
                raise
            await asyncio.sleep(min(10.0, 0.6 * (2**attempt)) + random.uniform(0.05, 0.25))
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("DashScope request failed after retries")

from deltarag.config import EmbeddingModelConfig, RerankerModelConfig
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


class DashScopeMultimodalEmbedder(BaseEmbedder):
    """Alibaba Cloud Bailian (DashScope) native qwen3-vl-embedding adapter.

    Endpoint: POST {base_url}/services/embeddings/multimodal-embedding/multimodal-embedding
    Supports direct local PNG Base64 Data URI + enable_fusion + MRL dimension (1024/512/...).
    """

    def __init__(self, cfg: EmbeddingModelConfig, key_pool: ProviderKeyPool | None = None, *, allow_local: bool = True) -> None:
        self.cfg = cfg
        self._key_pool = key_pool
        self.provider_name = "dashscope"
        self.model_name = cfg.model
        self.dimensions = cfg.dimensions
        self.supports_vision = cfg.supports_vision
        self._base_url = cfg.base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=cfg.timeout_seconds, **runtime_model_http_options(cfg.base_url, allow_local=allow_local),
        )

    def _endpoint_url(self) -> str:
        if "/services/embeddings/" in self._base_url:
            return self._base_url
        return f"{self._base_url}/services/embeddings/multimodal-embedding/multimodal-embedding"

    def _headers(self) -> dict[str, str]:
        api_key = self.cfg.resolved_api_key()
        if self._key_pool and self._key_pool.managed(self.cfg):
            return {"Content-Type": "application/json"}
        if not api_key:
            env = self.cfg.key_env_name()
            hint = f" or set {env}" if env else ""
            raise RuntimeError(f"DashScope API key is missing. Configure it in Settings{hint}.")
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    async def _embed_single(self, item: ModalInput) -> list[float]:
        contents: list[dict[str, str]] = []
        if item.text:
            contents.append({"text": item.text})
        if self.supports_vision and item.image_bytes:
            uri = item.to_data_uri()
            if uri:
                contents.append({"image": uri})
        if not contents:
            contents.append({"text": " "})

        params: dict[str, object] = {"dimension": self.dimensions}
        if len(contents) > 1:
            params["enable_fusion"] = True

        payload = {
            "model": self.model_name,
            "input": {"contents": contents},
            "parameters": params,
        }
        if self._key_pool and self._key_pool.managed(self.cfg):
            resp = await self._key_pool.post(
                self.cfg, self._client, self._endpoint_url(), headers=self._headers(), json=payload,
            )
            resp.raise_for_status()
        else:
            resp = await _post_with_retry(
                self._client, self._endpoint_url(), headers=self._headers(), json_payload=payload,
            )
        data = capture_provider_usage(resp.json())
        embeddings = data.get("output", {}).get("embeddings", [])
        if not embeddings:
            raise RuntimeError(f"DashScope returned empty embeddings: {data}")
        raw_vec = embeddings[0]["embedding"]
        return mrl_truncate_and_normalize(raw_vec, self.dimensions)

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        if not items:
            return []
        sem = asyncio.Semaphore(min(4, max(1, self.cfg.batch_size)))

        async def _run(item: ModalInput) -> list[float]:
            async with sem:
                return await self._embed_single(item)

        return list(await asyncio.gather(*(_run(it) for it in items)))

    async def close(self) -> None:
        await self._client.aclose()


class DashScopeMultimodalReranker(BaseReranker):
    """Alibaba Cloud Bailian (DashScope) native qwen3-vl-rerank adapter.

    Endpoint: POST {base_url}/services/rerank/text-rerank/text-rerank
    """

    def __init__(self, cfg: RerankerModelConfig, key_pool: ProviderKeyPool | None = None, *, allow_local: bool = True) -> None:
        self.cfg = cfg
        self._key_pool = key_pool
        self.provider_name = "dashscope"
        self.model_name = cfg.model
        self.supports_vision = cfg.supports_vision
        self._base_url = cfg.base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=cfg.timeout_seconds, **runtime_model_http_options(cfg.base_url, allow_local=allow_local),
        )

    def _endpoint_url(self) -> str:
        if "/services/rerank/" in self._base_url:
            return self._base_url
        return f"{self._base_url}/services/rerank/text-rerank/text-rerank"

    def _headers(self) -> dict[str, str]:
        api_key = self.cfg.resolved_api_key()
        if self._key_pool and self._key_pool.managed(self.cfg):
            return {"Content-Type": "application/json"}
        if not api_key:
            env = self.cfg.key_env_name()
            hint = f" or set {env}" if env else ""
            raise RuntimeError(f"DashScope API key is missing. Configure it in Settings{hint}.")
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _encode_modal_obj(self, item: ModalInput) -> dict[str, str]:
        if self.supports_vision and item.image_bytes:
            uri = item.to_data_uri()
            if uri:
                return {"image": uri}
        return {"text": item.text or " "}

    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int
    ) -> list[RankedItem]:
        if not documents:
            return []

        use_multimodal_schema = self.supports_vision or "vl" in self.model_name.lower()
        if use_multimodal_schema:
            q_obj: dict[str, str] = {}
            if query.text:
                q_obj["text"] = query.text
            if self.supports_vision and query.image_bytes:
                uri = query.to_data_uri()
                if uri:
                    q_obj["image"] = uri
            if not q_obj:
                q_obj["text"] = " "
            input_payload: dict[str, object] = {
                "query": q_obj,
                "documents": [self._encode_modal_obj(d) for d in documents],
            }
        else:
            input_payload = {
                "query": query.text or " ",
                "documents": [d.text or " " for d in documents],
            }

        payload = {
            "model": self.model_name,
            "input": input_payload,
            "parameters": {
                "top_n": min(top_n, len(documents)),
                "return_documents": False,
            },
        }
        if self._key_pool and self._key_pool.managed(self.cfg):
            resp = await self._key_pool.post(
                self.cfg, self._client, self._endpoint_url(), headers=self._headers(), json=payload,
            )
            resp.raise_for_status()
        else:
            resp = await _post_with_retry(
                self._client, self._endpoint_url(), headers=self._headers(), json_payload=payload,
            )
        data = capture_provider_usage(resp.json())
        results = data.get("output", {}).get("results", [])
        return [
            RankedItem(index=int(r["index"]), score=float(r["relevance_score"]))
            for r in results
        ]

    async def close(self) -> None:
        await self._client.aclose()
