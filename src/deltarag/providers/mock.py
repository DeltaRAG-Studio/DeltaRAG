from __future__ import annotations

import io
import re

import numpy as np
import xxhash
from PIL import Image

from deltarag.providers.base import BaseEmbedder, BaseReranker, ModalInput, RankedItem

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+")


def _extract_features(text: str) -> list[str]:
    lowered = text.lower()
    tokens = _TOKEN_RE.findall(lowered)
    feats: list[str] = []
    feats.extend(tokens)
    # Add bigrams for Chinese/English phrases
    for i in range(len(tokens) - 1):
        feats.append(f"{tokens[i]}_{tokens[i + 1]}")
    # Add char 3-grams for fuzzy matching
    compact = re.sub(r"\s+", "", lowered)
    for i in range(max(0, len(compact) - 2)):
        feats.append(f"3g:{compact[i : i + 3]}")
    return feats


class MockMultimodalEmbedder(BaseEmbedder):
    """Deterministic zero-key local multimodal embedder for offline tests & instant demos.

    Projects text n-grams + downsampled image spatial/color features into a `dimensions`-D
    L2-normalized space so similar text/images genuinely yield high cosine similarity.
    """

    def __init__(self, dimensions: int = 1024, model_name: str = "mock-vl-1024") -> None:
        self.provider_name = "mock"
        self.model_name = model_name
        self.dimensions = dimensions
        self.supports_vision = True

    def _embed_one(self, item: ModalInput) -> list[float]:
        vec = np.zeros(self.dimensions, dtype=np.float32)

        if item.text:
            for feat in _extract_features(item.text):
                h = xxhash.xxh64(feat.encode("utf-8")).intdigest()
                idx = h % self.dimensions
                sign = 1.0 if ((h >> 32) & 1) == 0 else -1.0
                weight = 1.6 if not feat.startswith("3g:") else 0.5
                vec[idx] += sign * weight

        if item.image_bytes:
            try:
                with Image.open(io.BytesIO(item.image_bytes)) as img:
                    small = img.convert("RGB").resize((16, 16))
                    pixels = np.asarray(small, dtype=np.float32).flatten() / 255.0
                    # Center pixels to remove pure-white dominance and scatter deterministically
                    pixels = pixels - float(np.mean(pixels))
                    n = min(len(pixels), self.dimensions)
                    vec[:n] += pixels[:n] * 2.5
                    # Also add color histogram summary
                    hist = np.histogram(pixels, bins=32, range=(-1.0, 1.0))[0].astype(np.float32)
                    offset = self.dimensions - 32
                    if offset >= 0:
                        vec[offset:] += hist * 0.15
            except Exception:
                h = xxhash.xxh64(item.image_bytes).intdigest()
                vec[h % self.dimensions] += 1.0

        norm = float(np.linalg.norm(vec))
        if norm > 1e-12:
            vec /= norm
        else:
            vec[0] = 1.0
        return vec.tolist()

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        return [self._embed_one(it) for it in items]


class MockMultimodalReranker(BaseReranker):
    """Fast deterministic cross-scorer for offline tests & instant demos."""

    def __init__(self, model_name: str = "mock-vl-rerank") -> None:
        self.provider_name = "mock"
        self.model_name = model_name
        self.supports_vision = True
        self._embedder = MockMultimodalEmbedder(dimensions=256)

    async def rerank(
        self, query: ModalInput, documents: list[ModalInput], top_n: int
    ) -> list[RankedItem]:
        if not documents:
            return []
        q_tokens = set(_extract_features(query.text))
        q_vec = np.asarray(self._embedder._embed_one(query), dtype=np.float32)

        scored: list[RankedItem] = []
        for idx, doc in enumerate(documents):
            d_tokens = set(_extract_features(doc.text))
            lexical = (
                len(q_tokens & d_tokens) / max(1, len(q_tokens))
                if q_tokens
                else 0.0
            )
            d_vec = np.asarray(self._embedder._embed_one(doc), dtype=np.float32)
            semantic = float(np.dot(q_vec, d_vec))
            # Map to (0, 1) confidence-like score
            score = max(0.0, min(1.0, 0.55 * lexical + 0.45 * max(0.0, semantic)))
            scored.append(RankedItem(index=idx, score=round(score, 6)))

        scored.sort(key=lambda x: x.score, reverse=True)
        return scored[:top_n]
