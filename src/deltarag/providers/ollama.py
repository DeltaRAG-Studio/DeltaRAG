from __future__ import annotations

import math

from deltarag.config import EmbeddingModelConfig
from deltarag.providers.base import BaseEmbedder, ModalInput, mrl_truncate_and_normalize
from deltarag.providers.local_net import runtime_model_client
from deltarag.token_counts import capture_provider_usage


def ollama_base_url(base_url: str) -> str:
    """Accept the server root or a common Ollama API prefix."""
    url = base_url.rstrip("/")
    for suffix in ("/v1/chat/completions", "/api/embed", "/api/tags", "/v1", "/api"):
        if url.endswith(suffix):
            return url.removesuffix(suffix)
    return url


class OllamaEmbedder(BaseEmbedder):
    provider_name = "ollama"
    supports_vision = False

    def __init__(self, cfg: EmbeddingModelConfig, *, allow_local: bool = True) -> None:
        self.model_name = cfg.model
        self.dimensions = cfg.dimensions
        self._batch_size = max(1, cfg.batch_size)
        self._endpoint = f"{ollama_base_url(cfg.base_url)}/api/embed"
        self._client = runtime_model_client(
            self._endpoint, timeout=cfg.timeout_seconds, allow_local=allow_local,
        )

    def supports_input(self, item: ModalInput) -> bool:
        return bool(item.text.strip())

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        if any(not self.supports_input(item) for item in items):
            raise ValueError("Ollama embeddings require text input")

        vectors: list[list[float]] = []
        for start in range(0, len(items), self._batch_size):
            texts = [item.text for item in items[start : start + self._batch_size]]
            response = await self._client.post(
                self._endpoint,
                json={"model": self.model_name, "input": texts, "dimensions": self.dimensions},
            )
            response.raise_for_status()
            rows = capture_provider_usage(response.json()).get("embeddings")
            if not isinstance(rows, list) or len(rows) != len(texts):
                raise ValueError("Ollama returned a different number of embeddings than inputs")
            for row in rows:
                if (
                    not isinstance(row, list)
                    or len(row) < self.dimensions
                    or any(
                        not isinstance(value, int | float) or not math.isfinite(value)
                        for value in row
                    )
                ):
                    raise ValueError(
                        f"Ollama returned an invalid vector; expected {self.dimensions} dimensions"
                    )
                vectors.append(
                    mrl_truncate_and_normalize(row, self.dimensions)
                    if len(row) > self.dimensions else row
                )
        return vectors

    async def close(self) -> None:
        await self._client.aclose()
