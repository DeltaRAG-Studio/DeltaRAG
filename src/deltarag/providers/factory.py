from __future__ import annotations

import time

from deltarag.config import (
    DeltaRAGConfig,
    EmbeddingModelConfig,
    RerankerModelConfig,
    jina_vision_capable,
)
from deltarag.models import ProviderHealth
from deltarag.providers.base import BaseEmbedder, BaseReranker, ModalInput, NoOpReranker
from deltarag.providers.dashscope import DashScopeMultimodalEmbedder, DashScopeMultimodalReranker
from deltarag.providers.jina import JinaMultimodalEmbedder, JinaReranker
from deltarag.providers.key_pool import ProviderKeyPool
from deltarag.providers.mock import MockMultimodalEmbedder, MockMultimodalReranker
from deltarag.providers.ollama import OllamaEmbedder
from deltarag.providers.openai_compat import OpenAICompatEmbedder, OpenAICompatReranker
from deltarag.providers.vllm import VLLMMultimodalEmbedder, VLLMMultimodalReranker


def create_embedder(
    cfg: EmbeddingModelConfig, key_pool: ProviderKeyPool | None = None, *, allow_local: bool = True,
) -> BaseEmbedder:
    if cfg.provider == "dashscope":
        return DashScopeMultimodalEmbedder(cfg, key_pool, allow_local=allow_local)
    if cfg.provider == "jina":
        return JinaMultimodalEmbedder(cfg, key_pool, allow_local=allow_local)
    if cfg.provider == "vllm":
        return VLLMMultimodalEmbedder(cfg, key_pool, allow_local=allow_local)
    if cfg.provider == "ollama":
        return OllamaEmbedder(cfg, allow_local=allow_local)
    if cfg.provider == "openai_compat":
        return OpenAICompatEmbedder(cfg, key_pool, allow_local=allow_local)
    if cfg.provider == "mock":
        return MockMultimodalEmbedder(dimensions=cfg.dimensions, model_name=cfg.model)
    raise ValueError(f"Unsupported embedding provider: {cfg.provider}")


def create_reranker(
    cfg: RerankerModelConfig, key_pool: ProviderKeyPool | None = None, *, allow_local: bool = True,
) -> BaseReranker:
    if cfg.provider == "dashscope":
        return DashScopeMultimodalReranker(cfg, key_pool, allow_local=allow_local)
    if cfg.provider == "jina":
        return JinaReranker(cfg, key_pool, allow_local=allow_local)
    if cfg.provider == "vllm":
        return VLLMMultimodalReranker(cfg, key_pool, allow_local=allow_local)
    if cfg.provider == "openai_compat":
        return OpenAICompatReranker(cfg, key_pool, allow_local=allow_local)
    if cfg.provider == "mock":
        return MockMultimodalReranker(model_name=cfg.model)
    if cfg.provider == "none":
        return NoOpReranker()
    raise ValueError(f"Unsupported reranker provider: {cfg.provider}")


def inspect_providers_config(cfg: DeltaRAGConfig, key_pool: ProviderKeyPool | None = None) -> list[ProviderHealth]:
    """Static configuration health report (does not make network calls)."""
    results: list[ProviderHealth] = []

    emb = cfg.models.embedding
    emb_needs_key = emb.provider in {"dashscope", "jina", "openai_compat"}
    emb_configured = (not emb_needs_key) or (bool(emb.resolved_api_key()) or bool(key_pool and key_pool.managed(emb)))
    emb_vision = emb.supports_vision and emb.provider not in {"ollama", "openai_compat"}
    if emb.provider == "jina":
        emb_vision = emb_vision and jina_vision_capable("embedding", emb.model)
    results.append(
        ProviderHealth(
            role="embedding",
            provider=emb.provider,
            model=emb.model,
            base_url=emb.base_url if emb.provider != "mock" else "local://mock",
            dimensions=emb.dimensions,
            supports_vision=emb_vision,
            configured=emb_configured,
            status="ready" if emb_configured else "unconfigured",
            detail="" if emb_configured else "API key not set (configure in Settings UI or ENV)",
        )
    )

    rr = cfg.models.reranker
    rr_needs_key = rr.provider in {"dashscope", "jina", "openai_compat"}
    rr_configured = (not rr_needs_key) or (bool(rr.resolved_api_key()) or bool(key_pool and key_pool.managed(rr)))
    rr_vision = rr.supports_vision and rr.provider in {"dashscope", "jina", "vllm", "mock"}
    if rr.provider == "jina":
        rr_vision = rr_vision and jina_vision_capable("reranker", rr.model)
    results.append(
        ProviderHealth(
            role="reranker",
            provider=rr.provider,
            model=rr.model if rr.provider != "none" else "disabled",
            base_url=rr.base_url if rr.provider not in {"mock", "none"} else f"local://{rr.provider}",
            supports_vision=rr_vision,
            configured=rr_configured,
            status="ready" if rr_configured else "unconfigured",
            detail="" if rr_configured else "API key not set (configure in Settings UI or ENV)",
        )
    )

    llm = cfg.models.llm
    llm_needs_key = llm.provider in {"openai_compat", "deepseek"}
    llm_configured = llm.provider != "none" and ((not llm_needs_key) or (bool(llm.resolved_api_key()) or bool(key_pool and key_pool.managed(llm))))
    results.append(
        ProviderHealth(
            role="llm",
            provider=llm.provider,
            model=llm.model,
            base_url=llm.base_url,
            supports_vision=False,
            configured=llm_configured,
            status="ready" if llm_configured else "unconfigured",
            detail="Optional (never used during ingestion)"
            if llm_configured
            else "Optional — configure in Settings UI if needed",
        )
    )
    return results


async def ping_embedder(embedder: BaseEmbedder) -> tuple[bool, float, str]:
    t0 = time.perf_counter()
    try:
        vec = await embedder.embed_query(ModalInput(text="DeltaRAG health ping"))
        ms = (time.perf_counter() - t0) * 1000.0
        return True, round(ms, 2), f"OK ({len(vec)}d vector)"
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        return False, round(ms, 2), str(exc)
