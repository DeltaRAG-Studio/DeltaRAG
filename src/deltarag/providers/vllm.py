from __future__ import annotations

import asyncio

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


class VLLMMultimodalEmbedder(BaseEmbedder):
    """Local vLLM pooling/chat embeddings adapter for Qwen3-VL-Embedding-2B/8B.

    Uses vLLM's Chat Embeddings API: POST {base_url}/v1/embeddings with `messages`.
    """

    def __init__(
        self, cfg: EmbeddingModelConfig, key_pool: ProviderKeyPool | None = None,
        *, allow_local: bool = True,
    ) -> None:
        self.cfg = cfg
        self._key_pool = key_pool
        self.provider_name = "vllm"
        self.model_name = cfg.model
        self.dimensions = cfg.dimensions
        self.supports_vision = cfg.supports_vision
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

    def _chat_embedding_payload(self, item: ModalInput) -> dict:
        """vLLM Chat Embeddings body used by Qwen3-VL-Embedding.

        Official servers expect a system instruction, the user content, and an empty
        assistant turn, plus continue_final_message / add_special_tokens.
        """
        content_parts: list[dict] = []
        if self.supports_vision and item.image_bytes:
            uri = item.to_data_uri()
            if uri:
                content_parts.append({"type": "image_url", "image_url": {"url": uri}})
        text = item.text if item.text else ("" if content_parts else " ")
        if text or not content_parts:
            content_parts.append({"type": "text", "text": text or " "})
        return {
            "model": self.model_name,
            "encoding_format": "float",
            "continue_final_message": True,
            "add_special_tokens": True,
            "messages": [
                {
                    "role": "system",
                    "content": [{"type": "text", "text": "Represent the user's input."}],
                },
                {"role": "user", "content": content_parts},
                {"role": "assistant", "content": [{"type": "text", "text": ""}]},
            ],
        }

    def _text_input_payload(self, item: ModalInput) -> dict:
        """OpenAI-style body accepted by text-only pooling servers."""
        return {
            "model": self.model_name,
            "input": item.text.strip() or " ",
            "encoding_format": "float",
        }

    async def _embed_single(self, item: ModalInput) -> list[float]:
        url = self._endpoint_url("/embeddings")
        headers = self._headers()
        has_image = bool(self.supports_vision and item.image_bytes)
        resp = await self._post(
            url, headers=headers, json=self._chat_embedding_payload(item)
        )
        # Text-only Metal / older pooling servers reject the chat-embeddings extension.
        if resp.status_code in {400, 404, 422} and not has_image:
            resp = await self._post(
                url, headers=headers, json=self._text_input_payload(item)
            )
        resp.raise_for_status()
        data = capture_provider_usage(resp.json())
        raw_vec = data["data"][0]["embedding"]
        return mrl_truncate_and_normalize(raw_vec, self.dimensions)

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        if not items:
            return []
        sem = asyncio.Semaphore(max(1, self.cfg.batch_size))

        async def _run(item: ModalInput) -> list[float]:
            async with sem:
                return await self._embed_single(item)

        return list(await asyncio.gather(*(_run(it) for it in items)))

    async def close(self) -> None:
        await self._client.aclose()


class VLLMMultimodalReranker(BaseReranker):
    """Local vLLM multimodal reranker via /score or /rerank endpoint."""

    def __init__(
        self, cfg: RerankerModelConfig, key_pool: ProviderKeyPool | None = None,
        *, allow_local: bool = True,
    ) -> None:
        self.cfg = cfg
        self._key_pool = key_pool
        self.provider_name = "vllm"
        self.model_name = cfg.model
        self.supports_vision = cfg.supports_vision
        self._base_url = cfg.base_url.rstrip("/")
        self._client = runtime_model_client(
            self._base_url, timeout=cfg.timeout_seconds, allow_local=allow_local,
        )

    def _endpoint_url(self, suffix: str) -> str:
        clean_suffix = suffix.lstrip("/")
        if self._base_url.endswith(f"/{clean_suffix}"):
            return self._base_url
        return f"{self._base_url}/{clean_suffix}"

    async def _post(self, url: str, **kwargs) -> httpx.Response:
        if self._key_pool:
            return await self._key_pool.post(self.cfg, self._client, url, **kwargs)
        return await self._client.post(url, **kwargs)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if key := self.cfg.resolved_api_key():
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _encode_doc(self, doc: ModalInput) -> dict | str:
        if self.supports_vision and doc.image_bytes:
            uri = doc.to_data_uri()
            if uri:
                return {"type": "image_url", "image_url": {"url": uri}}
        return doc.text or " "

    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int
    ) -> list[RankedItem]:
        if not documents:
            return []

        has_visual = self.supports_vision and (
            query.image_bytes is not None or any(d.image_bytes is not None for d in documents)
        )
        if has_visual:
            payload = {
                "model": self.model_name,
                "text": query.text or "Represent this query",
                "documents": [self._encode_doc(d) for d in documents],
            }
            resp = await self._post(
                self._endpoint_url("/score"), headers=self._headers(), json=payload
            )
            resp.raise_for_status()
            rows = capture_provider_usage(resp.json()).get("data", [])
            scored = [
                RankedItem(index=int(r.get("index", idx)), score=float(r["score"]))
                for idx, r in enumerate(rows)
            ]
            scored.sort(key=lambda x: x.score, reverse=True)
            return scored[:top_n]

        payload = {
            "model": self.model_name,
            "query": query.text or " ",
            "documents": [d.text or " " for d in documents],
            "top_n": min(top_n, len(documents)),
        }
        resp = await self._post(
            self._endpoint_url("/rerank"), headers=self._headers(), json=payload
        )
        resp.raise_for_status()
        rows = capture_provider_usage(resp.json()).get("results", [])
        return [
            RankedItem(index=int(r["index"]), score=float(r["relevance_score"]))
            for r in rows
        ]

    async def close(self) -> None:
        await self._client.aclose()
