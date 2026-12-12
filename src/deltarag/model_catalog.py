"""Model catalog: a curated baseline plus live metadata from public registries.

The catalog exists so operators do not have to remember embedding dimensions,
multimodal support, thinking behaviour, or context windows by hand. DeltaRAG
ships a small hand-verified baseline (embedding/rerank dimensions are not
published by generic chat registries), then enriches it with live data from
`models.dev` (and optionally OpenRouter) for context limits, input modalities,
and reasoning support.

Remote metadata is cached in memory for a few hours and always degrades to the
builtin baseline, so an offline deployment still gets a usable catalog.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from deltarag.config import JINA_BASE_URL
from deltarag.dashscope_endpoints import compatible_model_base, dashscope_compatible_url
from deltarag.models import ModelCatalogEntry, ModelCatalogResponse

logger = logging.getLogger(__name__)


MODELS_DEV_URL = "https://models.dev/api.json"
OPENROUTER_URL = "https://openrouter.ai/api/v1/models"

CACHE_TTL = timedelta(hours=6)
_REMOTE_TIMEOUT = 20.0
_MAX_REMOTE_ENTRIES = 4000

# Hand-maintained, because public catalogues rarely publish embedding widths and
# never publish reranker capabilities. ``dims`` mirrors the vendor documentation
# at the time of writing; users can always override a width in Settings.
_EMBEDDING_SPECS: list[dict[str, Any]] = [
    {
        "model": "qwen3-vl-embedding",
        "provider": "dashscope",
        "label": "Qwen3-VL Embedding",
        "dims": 1024,
        "vision": True,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-VL-Embedding-2B",
        "provider": "vllm",
        "label": "Qwen3-VL-Embedding-2B",
        "dims": 1024,
        "vision": True,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-VL-Embedding-8B",
        "provider": "vllm",
        "label": "Qwen3-VL-Embedding-8B",
        "dims": 4096,
        "vision": True,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-Embedding-8B",
        "provider": "vllm",
        "label": "Qwen3-Embedding-8B",
        "dims": 4096,
        "vision": False,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-Embedding-4B",
        "provider": "vllm",
        "label": "Qwen3-Embedding-4B",
        "dims": 2560,
        "vision": False,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-Embedding-0.6B",
        "provider": "vllm",
        "label": "Qwen3-Embedding-0.6B",
        "dims": 1024,
        "vision": False,
        "context": 32768,
    },
    {
        "model": "text-embedding-v4",
        "provider": "dashscope",
        "label": "Text Embedding v4",
        "dims": 1024,
        "vision": False,
        "context": 8192,
    },
    {
        "model": "text-embedding-v3",
        "provider": "dashscope",
        "label": "Text Embedding v3",
        "dims": 1024,
        "vision": False,
        "context": 8192,
    },
    {
        "model": "BAAI/bge-m3",
        "provider": "openai_compat",
        "label": "BGE-M3",
        "dims": 1024,
        "vision": False,
        "context": 8192,
    },
    {
        "model": "BAAI/bge-large-zh-v1.5",
        "provider": "vllm",
        "label": "BGE Large ZH",
        "dims": 1024,
        "vision": False,
        "context": 512,
    },
    {
        "model": "BAAI/bge-small-en-v1.5",
        "provider": "vllm",
        "label": "BGE Small EN",
        "dims": 384,
        "vision": False,
        "context": 512,
    },
    {
        "model": "intfloat/multilingual-e5-large-instruct",
        "provider": "vllm",
        "label": "Multilingual E5 Large",
        "dims": 1024,
        "vision": False,
        "context": 512,
    },
    {
        "model": "jina-embeddings-v4",
        "provider": "jina",
        "label": "Jina Embeddings v4",
        "dims": 1024,
        "vision": True,
        "context": 32768,
    },
    {
        "model": "jina-embeddings-v3",
        "provider": "jina",
        "label": "Jina Embeddings v3",
        "dims": 1024,
        "vision": False,
        "context": 8192,
    },
    {
        "model": "jinaai/jina-embeddings-v3",
        "provider": "openai_compat",
        "label": "Jina Embeddings v3",
        "dims": 1024,
        "vision": False,
        "context": 8192,
    },
    {
        "model": "nomic-embed-text",
        "provider": "ollama",
        "label": "Nomic Embed Text",
        "dims": 768,
        "vision": False,
        "context": 8192,
    },
    {
        "model": "mxbai-embed-large",
        "provider": "ollama",
        "label": "MixedBread Embed Large",
        "dims": 1024,
        "vision": False,
        "context": 512,
    },
    {
        "model": "all-minilm",
        "provider": "ollama",
        "label": "All-MiniLM",
        "dims": 384,
        "vision": False,
        "context": 512,
    },
    {
        "model": "text-embedding-3-large",
        "provider": "openai_compat",
        "label": "OpenAI Embedding 3 Large",
        "dims": 3072,
        "vision": False,
        "context": 8191,
    },
    {
        "model": "text-embedding-3-small",
        "provider": "openai_compat",
        "label": "OpenAI Embedding 3 Small",
        "dims": 1536,
        "vision": False,
        "context": 8191,
    },
    {
        "model": "text-embedding-ada-002",
        "provider": "openai_compat",
        "label": "OpenAI Ada 002",
        "dims": 1536,
        "vision": False,
        "context": 8191,
    },
    {
        "model": "gemini-embedding-001",
        "provider": "openai_compat",
        "label": "Gemini Embedding 001",
        "dims": 3072,
        "vision": False,
        "context": 2048,
    },
    {
        "model": "voyage-3-large",
        "provider": "openai_compat",
        "label": "Voyage 3 Large",
        "dims": 1024,
        "vision": False,
        "context": 32000,
    },
    {
        "model": "embed-english-v3.0",
        "provider": "openai_compat",
        "label": "Cohere Embed English v3",
        "dims": 1024,
        "vision": False,
        "context": 512,
    },
]

_RERANK_SPECS: list[dict[str, Any]] = [
    {
        "model": "jina-reranker-m0",
        "provider": "jina",
        "label": "Jina Reranker m0",
        "vision": True,
        "context": 10000,
    },
    {
        "model": "jina-reranker-v3.5",
        "provider": "jina",
        "label": "Jina Reranker v3.5",
        "vision": False,
        "context": 131072,
    },
    {
        "model": "jina-reranker-v3",
        "provider": "jina",
        "label": "Jina Reranker v3",
        "vision": False,
        "context": 131072,
    },
    {
        "model": "jina-reranker-v2-base-multilingual",
        "provider": "jina",
        "label": "Jina Reranker v2 Base Multilingual",
        "vision": False,
        "context": 1024,
    },
    {
        "model": "qwen3-vl-rerank",
        "provider": "dashscope",
        "label": "Qwen3-VL Rerank",
        "vision": True,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-VL-Reranker-2B",
        "provider": "vllm",
        "label": "Qwen3-VL-Reranker-2B",
        "vision": True,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-VL-Reranker-8B",
        "provider": "vllm",
        "label": "Qwen3-VL-Reranker-8B",
        "vision": True,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-Reranker-8B",
        "provider": "vllm",
        "label": "Qwen3-Reranker-8B",
        "vision": False,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-Reranker-4B",
        "provider": "vllm",
        "label": "Qwen3-Reranker-4B",
        "vision": False,
        "context": 32768,
    },
    {
        "model": "Qwen/Qwen3-Reranker-0.6B",
        "provider": "vllm",
        "label": "Qwen3-Reranker-0.6B",
        "vision": False,
        "context": 32768,
    },
    {
        "model": "gte-rerank-v2",
        "provider": "dashscope",
        "label": "GTE Rerank v2",
        "vision": False,
        "context": 8192,
    },
    {
        "model": "BAAI/bge-reranker-v2-m3",
        "provider": "vllm",
        "label": "BGE Reranker v2 M3",
        "vision": False,
        "context": 8192,
    },
    {
        "model": "BAAI/bge-reranker-large",
        "provider": "vllm",
        "label": "BGE Reranker Large",
        "vision": False,
        "context": 512,
    },
    {
        "model": "jinaai/jina-reranker-v2-base-multilingual",
        "provider": "openai_compat",
        "label": "Jina Reranker v2",
        "vision": False,
        "context": 1024,
    },
    {
        "model": "rerank-v3.5",
        "provider": "openai_compat",
        "label": "Cohere Rerank v3.5",
        "vision": False,
        "context": 4096,
    },
    {
        "model": "rerank-2.5",
        "provider": "openai_compat",
        "label": "Voyage Rerank 2.5",
        "vision": False,
        "context": 16000,
    },
]

_LLM_SPECS: list[dict[str, Any]] = [
    {
        "model": "qwen3.5-plus",
        "provider": "dashscope",
        "label": "Qwen3.5 Plus",
        "vision": True,
        "thinking": True,
        "context": 131072,
    },
    {
        "model": "qwen3.5-flash",
        "provider": "dashscope",
        "label": "Qwen3.5 Flash",
        "vision": True,
        "thinking": True,
        "context": 131072,
    },
    {
        "model": "qwen3.8-max",
        "provider": "dashscope",
        "label": "Qwen3.8 Max",
        "vision": True,
        "thinking": True,
        "context": 262144,
    },
    {
        "model": "deepseek-flash",
        "provider": "deepseek",
        "label": "DeepSeek Flash",
        "vision": False,
        "thinking": True,
        "context": 131072,
    },
    {
        "model": "deepseek-v4-pro",
        "provider": "deepseek",
        "label": "DeepSeek V4 Pro",
        "vision": False,
        "thinking": True,
        "context": 262144,
    },
    {
        "model": "deepseek-chat",
        "provider": "deepseek",
        "label": "DeepSeek Chat",
        "vision": False,
        "thinking": False,
        "context": 65536,
    },
    {
        "model": "deepseek-reasoner",
        "provider": "deepseek",
        "label": "DeepSeek Reasoner",
        "vision": False,
        "thinking": True,
        "context": 65536,
    },
    {
        "model": "gpt-6.2-astra",
        "provider": "openai_compat",
        "label": "GPT-6.2 Astra",
        "vision": True,
        "thinking": True,
        "context": 400000,
    },
    {
        "model": "claude-sonnet-4-6",
        "provider": "openai_compat",
        "label": "Claude Sonnet 4.6",
        "vision": True,
        "thinking": True,
        "context": 200000,
    },
    {
        "model": "gemini-3.8-flash",
        "provider": "openai_compat",
        "label": "Gemini 3.8 Flash",
        "vision": True,
        "thinking": True,
        "context": 1000000,
    },
]

# Provider API bases used when a catalog entry is added as an OpenAI-compatible profile.
PROVIDER_BASE_URLS: dict[str, str] = {
    "dashscope": dashscope_compatible_url(""),
    "deepseek": "https://api.deepseek.com",
    "jina": JINA_BASE_URL,
    "vllm": "http://127.0.0.1:8003/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "openai_compat": "",
}

_EMBED_HINTS = ("embed", "bge", "gte", "e5-", "minilm", "jina-embeddings", "voyage-3")
_RERANK_HINTS = ("rerank", "ranker")

# Reference public list prices (USD per 1M tokens: (input, output)) for builtin catalog models.
# Local/self-hosted providers (vllm, ollama, mock) always default to 0.0 / 0.0.
_BUILTIN_MODEL_PRICES: dict[str, tuple[float, float]] = {
    # Embeddings
    "qwen3-vl-embedding": (0.07, 0.0),
    "text-embedding-v4": (0.07, 0.0),
    "text-embedding-v3": (0.07, 0.0),
    "BAAI/bge-m3": (0.02, 0.0),
    "jinaai/jina-embeddings-v3": (0.02, 0.0),
    "text-embedding-3-large": (0.13, 0.0),
    "text-embedding-3-small": (0.02, 0.0),
    "text-embedding-ada-002": (0.10, 0.0),
    "gemini-embedding-001": (0.15, 0.0),
    "voyage-3-large": (0.18, 0.0),
    "embed-english-v3.0": (0.10, 0.0),
    # Rerankers
    "qwen3-vl-rerank": (0.07, 0.0),
    "gte-rerank-v2": (0.07, 0.0),
    "jinaai/jina-reranker-v2-base-multilingual": (0.02, 0.0),
    "rerank-v3.5": (0.20, 0.0),
    "rerank-2.5": (0.05, 0.0),
    # LLMs
    "qwen3.5-plus": (0.11, 0.28),
    "qwen3.5-flash": (0.04, 0.11),
    "qwen3.8-max": (0.33, 1.32),
    "deepseek-flash": (0.14, 0.55),
    "deepseek-v4-pro": (0.55, 2.19),
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "gpt-6.2-astra": (2.50, 10.0),
    "claude-sonnet-4-6": (3.00, 15.0),
    "gemini-3.8-flash": (0.15, 0.60),
}
_LOCAL_ZERO_COST_PROVIDERS = frozenset({"vllm", "ollama", "mock", "local", "lmstudio"})


def _builtin_price(provider: str, model: str) -> tuple[float | None, float | None]:
    if provider.lower() in _LOCAL_ZERO_COST_PROVIDERS:
        return (0.0, 0.0)
    if provider == "jina":
        # Reference price for the standard USD prepaid package, before tax and volume discounts.
        return (0.05, 0.0)
    hit = _BUILTIN_MODEL_PRICES.get(model)
    if hit is not None:
        return hit
    return (None, None)


def _parse_price_per_m(value: Any, *, scale: float = 1.0) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value) * scale
    except (TypeError, ValueError):
        return None
    if parsed < 0 or parsed > 10_000:
        return None
    return round(parsed, 6)


def _builtin_entries() -> list[ModelCatalogEntry]:
    entries: list[ModelCatalogEntry] = []
    for spec in _EMBEDDING_SPECS:
        in_p, out_p = _builtin_price(spec["provider"], spec["model"])
        entries.append(
            ModelCatalogEntry(
                id=f"{spec['provider']}/{spec['model']}",
                model_id=spec["model"],
                name=spec["label"],
                provider=spec["provider"],
                provider_label=_provider_label(spec["provider"]),
                role_hint="embedding",
                base_url=PROVIDER_BASE_URLS.get(spec["provider"], ""),
                dimensions=int(spec["dims"]),
                supports_vision=bool(spec["vision"]),
                context_window=spec.get("context"),
                input_modalities=["text", "image"] if spec["vision"] else ["text"],
                output_modalities=["embedding"],
                input_price_per_m=in_p,
                output_price_per_m=out_p,
                source="builtin",
            )
        )
    for spec in _RERANK_SPECS:
        in_p, out_p = _builtin_price(spec["provider"], spec["model"])
        entries.append(
            ModelCatalogEntry(
                id=f"{spec['provider']}/{spec['model']}",
                model_id=spec["model"],
                name=spec["label"],
                provider=spec["provider"],
                provider_label=_provider_label(spec["provider"]),
                role_hint="reranker",
                base_url=PROVIDER_BASE_URLS.get(spec["provider"], ""),
                supports_vision=bool(spec["vision"]),
                context_window=spec.get("context"),
                input_modalities=["text", "image"] if spec["vision"] else ["text"],
                output_modalities=["score"],
                input_price_per_m=in_p,
                output_price_per_m=out_p,
                source="builtin",
            )
        )
    for spec in _LLM_SPECS:
        in_p, out_p = _builtin_price(spec["provider"], spec["model"])
        entries.append(
            ModelCatalogEntry(
                id=f"{spec['provider']}/{spec['model']}",
                model_id=spec["model"],
                name=spec["label"],
                provider=spec["provider"],
                provider_label=_provider_label(spec["provider"]),
                role_hint="llm",
                base_url=PROVIDER_BASE_URLS.get(spec["provider"], ""),
                supports_vision=bool(spec["vision"]),
                supports_thinking=bool(spec["thinking"]),
                context_window=spec.get("context"),
                input_modalities=["text", "image"] if spec["vision"] else ["text"],
                output_modalities=["text"],
                input_price_per_m=in_p,
                output_price_per_m=out_p,
                source="builtin",
            )
        )
    return entries


def _provider_label(provider: str) -> str:
    return {
        "dashscope": "Alibaba Bailian (DashScope)",
        "openai_compat": "OpenAI-compatible",
        "deepseek": "DeepSeek",
        "jina": "Jina AI",
        "vllm": "Local vLLM",
        "ollama": "Ollama",
        "mock": "Local demo",
    }.get(provider, provider)


def _dims_for(model_id: str) -> int | None:
    low = model_id.lower()
    for spec in _EMBEDDING_SPECS:
        candidate = spec["model"].lower()
        if low == candidate or low.endswith(("/" + candidate, ":" + candidate)):
            return int(spec["dims"])
    # Common families that publish Matryoshka widths; default to 1024 when unknown.
    if "qwen3-embedding-8b" in low:
        return 4096
    if "qwen3-embedding-4b" in low:
        return 2560
    if "qwen3-embedding-0.6b" in low or "qwen3-embedding" in low:
        return 1024
    if "gemini-embedding" in low:
        return 3072
    if "text-embedding-3-large" in low:
        return 3072
    if "text-embedding-3-small" in low or "ada-002" in low:
        return 1536
    if "bge-m3" in low or "bge-large" in low or "e5-large" in low:
        return 1024
    if "bge-small" in low or "minilm" in low:
        return 384
    if "nomic-embed" in low:
        return 768
    return None


def _role_hint(model_id: str, name: str) -> str:
    low = f"{model_id} {name}".lower()
    if any(hint in low for hint in _RERANK_HINTS):
        return "reranker"
    if any(hint in low for hint in _EMBED_HINTS):
        return "embedding"
    return "llm"


def _normalise_models_dev(payload: dict[str, Any]) -> list[ModelCatalogEntry]:
    entries: list[ModelCatalogEntry] = []
    for provider_id, provider in payload.items():
        if not isinstance(provider, dict):
            continue
        provider_name = str(provider.get("name") or provider_id)
        api_base = compatible_model_base(str(provider.get("api") or ""))
        models = provider.get("models")
        if not isinstance(models, dict):
            continue
        for model_key, model in models.items():
            if not isinstance(model, dict):
                continue
            model_id = str(model.get("id") or model_key)
            name = str(model.get("name") or model_id)
            modalities = model.get("modalities") or {}
            inputs = [str(m) for m in (modalities.get("input") or [])]
            outputs = [str(m) for m in (modalities.get("output") or [])]
            limits = model.get("limit") or {}
            context = limits.get("context")
            max_output = limits.get("output")
            cost = model.get("cost") if isinstance(model.get("cost"), dict) else {}
            in_price = _parse_price_per_m(cost.get("input"))
            out_price = _parse_price_per_m(cost.get("output"))
            role = _role_hint(model_id, name)
            dims = _dims_for(model_id) if role == "embedding" else None
            entries.append(
                ModelCatalogEntry(
                    id=f"{provider_id}/{model_id}",
                    model_id=model_id,
                    name=name,
                    provider=provider_id,
                    provider_label=provider_name,
                    role_hint=role,  # type: ignore[arg-type]
                    base_url=api_base,
                    dimensions=dims,
                    supports_vision="image" in inputs,
                    supports_thinking=bool(model.get("reasoning")),
                    context_window=int(context) if isinstance(context, (int, float)) else None,
                    max_output=(
                        int(max_output) if isinstance(max_output, (int, float)) and max_output else None
                    ),
                    input_modalities=inputs,
                    output_modalities=outputs,
                    open_weights=bool(model.get("open_weights")),
                    release_date=str(model.get("release_date") or ""),
                    description=str(model.get("description") or "")[:280],
                    input_price_per_m=in_price,
                    output_price_per_m=out_price,
                    source="models.dev",
                )
            )
    return entries


def _normalise_openrouter(payload: dict[str, Any]) -> list[ModelCatalogEntry]:
    entries: list[ModelCatalogEntry] = []
    for model in payload.get("data") or []:
        if not isinstance(model, dict):
            continue
        model_id = str(model.get("id") or "")
        if not model_id:
            continue
        architecture = model.get("architecture") or {}
        inputs = [str(m) for m in (architecture.get("input_modalities") or [])]
        outputs = [str(m) for m in (architecture.get("output_modalities") or [])]
        role = _role_hint(model_id, str(model.get("name") or ""))
        context = model.get("context_length")
        pricing = model.get("pricing") if isinstance(model.get("pricing"), dict) else {}
        in_price = _parse_price_per_m(pricing.get("prompt"), scale=1_000_000.0)
        out_price = _parse_price_per_m(pricing.get("completion"), scale=1_000_000.0)
        entries.append(
            ModelCatalogEntry(
                id=f"openrouter/{model_id}",
                model_id=model_id,
                name=str(model.get("name") or model_id),
                provider="openrouter",
                provider_label="OpenRouter",
                role_hint=role,  # type: ignore[arg-type]
                base_url="https://openrouter.ai/api/v1",
                dimensions=_dims_for(model_id) if role == "embedding" else None,
                supports_vision="image" in inputs,
                supports_thinking="reasoning" in (model.get("supported_parameters") or []),
                context_window=int(context) if isinstance(context, (int, float)) else None,
                max_output=(
                    int(model["top_provider"]["max_completion_tokens"])
                    if isinstance(model.get("top_provider"), dict)
                    and isinstance(model["top_provider"].get("max_completion_tokens"), (int, float))
                    else None
                ),
                input_modalities=inputs,
                output_modalities=outputs,
                description=str(model.get("description") or "")[:280],
                input_price_per_m=in_price,
                output_price_per_m=out_price,
                source="openrouter",
            )
        )
    return entries


def _dedupe(entries: list[ModelCatalogEntry]) -> list[ModelCatalogEntry]:
    seen: dict[str, ModelCatalogEntry] = {}
    # Builtin wins for dimensions; live entries enrich everything else.
    for entry in entries:
        key = f"{entry.provider}:{entry.name if entry.source == 'builtin' else entry.name.lower()}"
        if entry.role_hint in {"embedding", "reranker"}:
            key = f"{entry.role_hint}:{entry.provider}:{entry.name.lower()}"
        current = seen.get(key)
        if current is None:
            seen[key] = entry
            continue
        merged = current.model_copy(
            update={
                "model_id": current.model_id or entry.model_id,
                "dimensions": current.dimensions or entry.dimensions,
                "supports_vision": current.supports_vision or entry.supports_vision,
                "supports_thinking": current.supports_thinking or entry.supports_thinking,
                "context_window": max(
                    [v for v in (current.context_window, entry.context_window) if v] or [0]
                )
                or None,
                "max_output": current.max_output or entry.max_output,
                "input_modalities": current.input_modalities or entry.input_modalities,
                "output_modalities": current.output_modalities or entry.output_modalities,
                "description": current.description or entry.description,
                "release_date": current.release_date or entry.release_date,
                "base_url": current.base_url or entry.base_url,
                "input_price_per_m": (
                    entry.input_price_per_m
                    if entry.source != "builtin" and entry.input_price_per_m is not None
                    else (
                        current.input_price_per_m
                        if current.input_price_per_m is not None
                        else entry.input_price_per_m
                    )
                ),
                "output_price_per_m": (
                    entry.output_price_per_m
                    if entry.source != "builtin" and entry.output_price_per_m is not None
                    else (
                        current.output_price_per_m
                        if current.output_price_per_m is not None
                        else entry.output_price_per_m
                    )
                ),
            }
        )
        seen[key] = merged
    return list(seen.values())


def _matches(entry: ModelCatalogEntry, query: str, role: str, provider: str) -> bool:
    if role and role != "all" and entry.role_hint != role:
        return False
    if provider and provider != "all" and entry.provider != provider:
        return False
    if not query:
        return True
    low = query.lower()
    haystack = (
        f"{entry.name} {entry.id} {entry.provider} {entry.provider_label} {entry.description}"
    ).lower()
    return low in haystack or all(token in haystack for token in re.split(r"\s+", low) if token)


class ModelCatalogService:
    """Process-wide catalog cache with background-safe refresh."""

    def __init__(self, *, offline: bool = False) -> None:
        self._offline = offline
        self._entries: list[ModelCatalogEntry] = []
        self._fetched_at: datetime | None = None
        self._sources: list[str] = []
        self._detail = ""
        self._lock = asyncio.Lock()
        self._warmup_task: asyncio.Task[Any] | None = None

    def cached_entries(self) -> tuple[list[ModelCatalogEntry], str]:
        """Return currently cached entries immediately (or builtin baseline without blocking)."""
        if self._entries:
            source = "live" if self._sources else "builtin"
            return self._entries, source
        return _builtin_entries(), "builtin"

    def trigger_background_refresh(self) -> None:
        """Warm remote catalog pricing in the background without blocking latency-sensitive endpoints."""
        if self._offline:
            return
        fresh = (
            self._fetched_at is not None
            and datetime.now(UTC) - self._fetched_at < CACHE_TTL
            and bool(self._entries)
        )
        if fresh:
            return
        if self._warmup_task is not None and not self._warmup_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._warmup_task = loop.create_task(self.load(refresh=False))
        except RuntimeError:
            return

    async def _fetch_remote(self) -> tuple[list[ModelCatalogEntry], list[str], str]:
        if self._offline:
            return [], [], "demo_mode"
        entries: list[ModelCatalogEntry] = []
        sources: list[str] = []
        problems: list[str] = []
        async with httpx.AsyncClient(
            timeout=_REMOTE_TIMEOUT, follow_redirects=True, headers={"accept": "application/json"}
        ) as client:
            for name, url, normaliser in (
                ("models.dev", MODELS_DEV_URL, _normalise_models_dev),
                ("openrouter", OPENROUTER_URL, _normalise_openrouter),
            ):
                try:
                    response = await client.get(url)
                    response.raise_for_status()
                    entries.extend(normaliser(response.json())[:_MAX_REMOTE_ENTRIES])
                    sources.append(name)
                except Exception as exc:
                    problems.append(f"{name}: {type(exc).__name__}")
                    logger.info("Model catalog source %s unavailable: %s", name, exc)
        return entries, sources, "; ".join(problems)

    async def load(self, *, refresh: bool = False) -> ModelCatalogResponse:
        async with self._lock:
            fresh = (
                self._fetched_at is not None
                and datetime.now(UTC) - self._fetched_at < CACHE_TTL
                and bool(self._entries)
            )
            if fresh and not refresh:
                status = "cache"
            else:
                remote, sources, detail = await self._fetch_remote()
                self._entries = _dedupe([*_builtin_entries(), *remote])
                self._sources = sources
                self._detail = detail
                self._fetched_at = datetime.now(UTC)
                status = "live" if sources else "builtin"
            entries = self._entries or _builtin_entries()
            return ModelCatalogResponse(
                models=entries,
                fetched_at=self._fetched_at,
                source=status,  # type: ignore[arg-type]
                remote_sources=self._sources,
                detail=self._detail,
            )

    def filter(
        self,
        response: ModelCatalogResponse,
        *,
        query: str = "",
        role: str = "",
        provider: str = "",
        limit: int = 200,
    ) -> list[ModelCatalogEntry]:
        matched = [e for e in response.models if _matches(e, query.strip(), role, provider)]
        matched.sort(
            key=lambda e: (
                0 if e.role_hint in {"embedding", "reranker"} else 1,
                0 if e.source == "builtin" else 1,
                0 if (e.role_hint != "embedding" or e.dimensions) else 1,
                e.provider,
                e.name.lower(),
            )
        )
        return matched[: max(1, limit)]


_CATALOG = ModelCatalogService()
_OFFLINE_CATALOG = ModelCatalogService(offline=True)


def catalog_service(*, offline: bool = False) -> ModelCatalogService:
    return _OFFLINE_CATALOG if offline else _CATALOG
