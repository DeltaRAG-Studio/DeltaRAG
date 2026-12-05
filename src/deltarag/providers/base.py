from __future__ import annotations

import base64
from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np


@dataclass
class ModalInput:
    """Unified multimodal payload for embedding and reranking."""

    text: str = ""
    image_bytes: bytes | None = None
    image_mime: str = "image/png"

    def to_data_uri(self) -> str | None:
        if not self.image_bytes:
            return None
        b64 = base64.b64encode(self.image_bytes).decode("ascii")
        return f"data:{self.image_mime};base64,{b64}"


@dataclass
class RankedItem:
    index: int
    score: float


def mrl_truncate_and_normalize(vec: list[float], target_dim: int) -> list[float]:
    """Matryoshka Representation Learning (MRL) truncation + L2 normalization."""
    arr = np.asarray(vec, dtype=np.float32)
    if arr.shape[0] > target_dim:
        arr = arr[:target_dim]
    elif arr.shape[0] < target_dim:
        padded = np.zeros(target_dim, dtype=np.float32)
        padded[: arr.shape[0]] = arr
        arr = padded
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        arr = arr / norm
    return arr.tolist()


class BaseEmbedder(ABC):
    provider_name: str
    model_name: str
    dimensions: int
    supports_vision: bool

    def supports_input(self, item: ModalInput) -> bool:
        return True

    @abstractmethod
    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        """Embed a batch of text or multimodal inputs into unit vectors of `self.dimensions`."""

    async def embed_query(self, query: ModalInput) -> list[float]:
        vecs = await self.embed_items([query])
        return vecs[0]

    async def close(self) -> None:
        return None


class BaseReranker(ABC):
    provider_name: str
    model_name: str
    supports_vision: bool

    @abstractmethod
    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int
    ) -> list[RankedItem]:
        """Score and rank candidate documents against query."""

    async def close(self) -> None:
        return None


class NoOpReranker(BaseReranker):
    provider_name = "none"
    model_name = "disabled"
    supports_vision = False

    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int
    ) -> list[RankedItem]:
        return [
            RankedItem(index=i, score=1.0 / (i + 1))
            for i in range(min(top_n, len(documents)))
        ]
