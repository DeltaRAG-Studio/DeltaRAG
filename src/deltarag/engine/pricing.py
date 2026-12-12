"""Model token pricing resolution and multi-currency FX rates for Usage cost estimation.

Pricing sources are resolved in priority order:
1. Local / self-hosted providers (``vllm``, ``ollama``, ``mock``, ``local``, ``lmstudio``) -> ``$0.00``
2. Loaded Model Catalog entries (live ``models.dev`` / ``openrouter`` metadata + builtin catalog)
3. Curated public list-price fallback table (DashScope / DeepSeek / OpenAI / Anthropic / Gemini /
   Zhipu / Moonshot / xAI / Mistral / Cohere / Voyage / Jina)
4. Unpriced (explicitly flagged so unknown custom models never display fabricated numbers)

All internal calculations are performed in USD per 1M tokens and converted client-side (or on
demand) using cached public FX rates with built-in reference fallbacks for offline / demo runs.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from deltarag.models import ModelCatalogEntry

logger = logging.getLogger(__name__)


OPEN_ER_API_URL = "https://open.er-api.com/v6/latest/USD"
FRANKFURTER_API_URL = "https://api.frankfurter.app/latest?from=USD"

FX_CACHE_TTL = timedelta(hours=12)
FX_RETRY_BACKOFF = timedelta(minutes=30)
_FX_TIMEOUT = 3.0

SUPPORTED_CURRENCIES: tuple[str, ...] = (
    "USD",
    "CNY",
    "EUR",
    "GBP",
    "JPY",
    "HKD",
    "TWD",
    "SGD",
    "KRW",
    "CAD",
    "AUD",
)

# Built-in reference exchange rates (1 USD -> target currency) used when offline or in demo mode.
DEFAULT_FX_RATES: dict[str, float] = {
    "USD": 1.0,
    "CNY": 7.25,
    "EUR": 0.92,
    "GBP": 0.79,
    "JPY": 154.0,
    "HKD": 7.78,
    "TWD": 32.5,
    "SGD": 1.34,
    "KRW": 1390.0,
    "CAD": 1.39,
    "AUD": 1.53,
}

_LOCAL_ZERO_COST_PROVIDERS = frozenset({"vllm", "ollama", "mock", "local", "lmstudio"})

# Public list-price fallback table: canonical model prefix/id -> (input_usd_per_1m, output_usd_per_1m).
# Sorted during prefix matching by longest key first so specific variants (e.g. gpt-4o-mini) beat
# shorter prefixes (e.g. gpt-4o).
_FALLBACK_PRICES: dict[str, tuple[float, float]] = {
    # --- Alibaba Bailian / DashScope / Qwen ---
    "qwen3-vl-embedding": (0.07, 0.0),
    "qwen3-vl-rerank": (0.07, 0.0),
    "text-embedding-v4": (0.07, 0.0),
    "text-embedding-v3": (0.07, 0.0),
    "text-embedding-v2": (0.07, 0.0),
    "text-embedding-v1": (0.07, 0.0),
    "multimodal-embedding-v1": (0.07, 0.0),
    "gte-rerank-v2": (0.07, 0.0),
    "gte-rerank": (0.07, 0.0),
    "qwen3.8-max": (0.33, 1.32),
    "qwen3.5-plus": (0.11, 0.28),
    "qwen3.5-flash": (0.04, 0.11),
    "qwen3-max": (0.33, 1.32),
    "qwen3-plus": (0.11, 0.28),
    "qwen3-flash": (0.04, 0.11),
    "qwen3-coder-plus": (0.14, 0.55),
    "qwen3-coder-flash": (0.05, 0.20),
    "qwen3-235b": (0.28, 1.10),
    "qwen3-32b": (0.10, 0.30),
    "qwen3-14b": (0.06, 0.20),
    "qwen3-8b": (0.04, 0.12),
    "qwen-max": (0.33, 1.32),
    "qwen-plus": (0.11, 0.28),
    "qwen-turbo": (0.04, 0.11),
    "qwen-flash": (0.02, 0.08),
    "qwen-long": (0.07, 0.28),
    "qwen-vl-max": (0.41, 1.24),
    "qwen-vl-plus": (0.21, 0.62),
    "qwen2.5-vl-72b": (0.40, 1.20),
    "qwen2.5-72b": (0.25, 0.75),
    "qwen2.5-32b": (0.12, 0.36),
    "qwq-plus": (0.22, 0.66),
    "qwq-32b": (0.14, 0.42),
    # --- DeepSeek ---
    "deepseek-reasoner": (0.55, 2.19),
    "deepseek-r1": (0.55, 2.19),
    "deepseek-chat": (0.27, 1.10),
    "deepseek-v3": (0.27, 1.10),
    "deepseek-v4-pro": (0.55, 2.19),
    "deepseek-flash": (0.14, 0.55),
    # --- OpenAI ---
    "text-embedding-3-large": (0.13, 0.0),
    "text-embedding-3-small": (0.02, 0.0),
    "text-embedding-ada-002": (0.10, 0.0),
    "gpt-6.2-astra": (2.50, 10.0),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5-nano": (0.05, 0.40),
    "gpt-5": (1.25, 10.0),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.0),
    "gpt-4-turbo": (10.0, 30.0),
    "gpt-3.5-turbo": (0.50, 1.50),
    "o4-mini": (1.10, 4.40),
    "o3-mini": (1.10, 4.40),
    "o3": (2.00, 8.00),
    "o1-mini": (1.10, 4.40),
    "o1": (15.0, 60.0),
    # --- Anthropic ---
    "claude-opus-4": (15.0, 75.0),
    "claude-sonnet-4-6": (3.00, 15.0),
    "claude-sonnet-4": (3.00, 15.0),
    "claude-haiku-4": (0.80, 4.00),
    "claude-3-7-sonnet": (3.00, 15.0),
    "claude-3.7-sonnet": (3.00, 15.0),
    "claude-3-5-sonnet": (3.00, 15.0),
    "claude-3.5-sonnet": (3.00, 15.0),
    "claude-3-5-haiku": (0.80, 4.00),
    "claude-3.5-haiku": (0.80, 4.00),
    "claude-3-opus": (15.0, 75.0),
    # --- Google Gemini ---
    "gemini-embedding-001": (0.15, 0.0),
    "text-embedding-004": (0.025, 0.0),
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.0),
    "gemini-2.5-flash-lite": (0.075, 0.30),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash-lite": (0.075, 0.30),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-pro": (1.25, 5.00),
    "gemini-1.5-flash": (0.075, 0.30),
    # --- Zhipu / Moonshot / MiniMax / Doubao ---
    "glm-4.5-air": (0.11, 0.44),
    "glm-4.5": (0.55, 2.20),
    "glm-4-plus": (0.69, 0.69),
    "glm-4-flash": (0.014, 0.014),
    "glm-4": (0.14, 0.14),
    "kimi-k2": (0.55, 2.20),
    "moonshot-v1-128k": (1.65, 1.65),
    "moonshot-v1-32k": (0.33, 0.33),
    "moonshot-v1-8k": (0.17, 0.17),
    "minimax-m1": (0.40, 2.20),
    "doubao-1.5-pro": (0.11, 0.28),
    "doubao-1.5-lite": (0.04, 0.08),
    # --- xAI / Mistral / Meta / Cohere / Voyage / Jina / BGE ---
    "grok-3-mini": (0.30, 0.50),
    "grok-3": (3.00, 15.0),
    "mistral-large": (2.00, 6.00),
    "mistral-small": (0.10, 0.30),
    "llama-3.3-70b": (0.20, 0.60),
    "llama-3.1-8b": (0.05, 0.08),
    "voyage-3-large": (0.18, 0.0),
    "voyage-3-lite": (0.02, 0.0),
    "voyage-3": (0.06, 0.0),
    "rerank-2.5": (0.05, 0.0),
    "rerank-2": (0.05, 0.0),
    "rerank-v3.5": (0.20, 0.0),
    "embed-english-v3.0": (0.10, 0.0),
    "embed-multilingual-v3.0": (0.10, 0.0),
    "jina-embeddings-v4": (0.05, 0.0),
    "jina-embeddings-v3": (0.05, 0.0),
    "jina-reranker-m0": (0.05, 0.0),
    "jina-reranker-v3.5": (0.05, 0.0),
    "jina-reranker-v3": (0.05, 0.0),
    "jina-reranker-v2-base-multilingual": (0.05, 0.0),
    "jina-reranker-v2": (0.02, 0.0),
    "bge-m3": (0.02, 0.0),
    "bge-reranker-v2-m3": (0.02, 0.0),
}

_FALLBACK_KEYS_DESC: tuple[str, ...] = tuple(
    sorted(_FALLBACK_PRICES.keys(), key=len, reverse=True)
)

_DATE_SUFFIX_RE = re.compile(r"-(?:20\d{2}-?\d{2}-?\d{2}|latest)$", re.IGNORECASE)


@dataclass(frozen=True)
class PriceQuote:
    input_per_m: float | None
    output_per_m: float | None
    source: str
    priced: bool


def _clean_model_token(model: str) -> str:
    cleaned = model.strip().lower()
    if ":" in cleaned:
        # e.g. openrouter suffixes like ":free" or ollama tags
        base, tag = cleaned.rsplit(":", 1)
        if tag == "free":
            return cleaned
        cleaned = base
    return cleaned


def _strip_vendor_prefix(model: str) -> str:
    if "/" in model:
        return model.rsplit("/", 1)[-1]
    return model


class CatalogPriceIndex:
    """Fast lookup index built from a list of ``ModelCatalogEntry`` items."""

    def __init__(self, entries: list[ModelCatalogEntry]) -> None:
        self._by_provider_model: dict[tuple[str, str], PriceQuote] = {}
        self._by_model: dict[str, PriceQuote] = {}
        # Prefer live catalog sources (models.dev, openrouter) over builtin when both exist.
        ordered = sorted(entries, key=lambda e: 0 if e.source == "builtin" else 1)
        for entry in ordered:
            if entry.input_price_per_m is None and entry.output_price_per_m is None:
                continue
            in_p = float(entry.input_price_per_m or 0.0)
            out_p = float(entry.output_price_per_m or 0.0)
            quote = PriceQuote(
                input_per_m=in_p,
                output_per_m=out_p,
                source=entry.source,
                priced=True,
            )
            prov = (entry.provider or "").strip().lower()
            mid = _clean_model_token(entry.model_id or entry.name)
            if prov and mid:
                self._by_provider_model[(prov, mid)] = quote
            if mid:
                self._by_model[mid] = quote
                bare = _strip_vendor_prefix(mid)
                if bare and bare not in self._by_model:
                    self._by_model[bare] = quote

    def resolve(self, provider: str, model: str) -> PriceQuote:
        prov = (provider or "").strip().lower()
        raw_model = (model or "").strip()
        if prov in _LOCAL_ZERO_COST_PROVIDERS or raw_model.lower().endswith(":free"):
            return PriceQuote(0.0, 0.0, "local_free", True)
        if not raw_model:
            return PriceQuote(None, None, "unpriced", False)

        cleaned = _clean_model_token(raw_model)
        bare = _strip_vendor_prefix(cleaned)
        stripped_date = _DATE_SUFFIX_RE.sub("", bare)

        # 1. Exact provider + model match in Model Catalog
        for candidate in (cleaned, bare, stripped_date):
            if prov and (prov, candidate) in self._by_provider_model:
                return self._by_provider_model[(prov, candidate)]

        # 2. Cross-provider model id match in Model Catalog (e.g. openai_compat -> openai/gpt-4o)
        for candidate in (cleaned, bare, stripped_date):
            if candidate in self._by_model:
                return self._by_model[candidate]

        # 3. Curated fallback table (exact, then longest-prefix match)
        for candidate in (cleaned, bare, stripped_date):
            if candidate in _FALLBACK_PRICES:
                in_p, out_p = _FALLBACK_PRICES[candidate]
                return PriceQuote(in_p, out_p, "builtin", True)
        for key in _FALLBACK_KEYS_DESC:
            if bare.startswith(key) or stripped_date.startswith(key):
                in_p, out_p = _FALLBACK_PRICES[key]
                return PriceQuote(in_p, out_p, "builtin", True)

        return PriceQuote(None, None, "unpriced", False)


class FxRateService:
    """In-memory cached USD -> mainstream currency FX rate provider."""

    def __init__(self, *, offline: bool = False) -> None:
        self._offline = offline
        self._rates: dict[str, float] = dict(DEFAULT_FX_RATES)
        self._source: str = "builtin"
        self._updated_at: datetime | None = None
        self._last_attempt: datetime | None = None
        self._lock = asyncio.Lock()
        self._warmup_task: asyncio.Task[Any] | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "base": "USD",
            "rates": dict(self._rates),
            "source": self._source,
            "updated_at": self._updated_at.isoformat() if self._updated_at else None,
        }

    def _is_fresh(self) -> bool:
        if self._updated_at is None:
            return False
        return datetime.now(UTC) - self._updated_at < FX_CACHE_TTL

    def trigger_background_refresh(self) -> None:
        if self._offline or self._is_fresh():
            return
        if (
            self._last_attempt is not None
            and datetime.now(UTC) - self._last_attempt < FX_RETRY_BACKOFF
        ):
            return
        if self._warmup_task is not None and not self._warmup_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._warmup_task = loop.create_task(self.refresh())
        except RuntimeError:
            return

    async def refresh(self, *, force: bool = False) -> dict[str, Any]:
        if self._offline:
            return self.snapshot()
        async with self._lock:
            if not force and self._is_fresh():
                return self.snapshot()
            self._last_attempt = datetime.now(UTC)
            fetched = await self._fetch_remote()
            if fetched is not None:
                rates, source = fetched
                merged = dict(DEFAULT_FX_RATES)
                for code in SUPPORTED_CURRENCIES:
                    val = rates.get(code)
                    if isinstance(val, (int, float)) and val > 0:
                        merged[code] = round(float(val), 6)
                merged["USD"] = 1.0
                self._rates = merged
                self._source = source
                self._updated_at = datetime.now(UTC)
            return self.snapshot()

    async def _fetch_remote(self) -> tuple[dict[str, Any], str] | None:
        async with httpx.AsyncClient(
            timeout=_FX_TIMEOUT,
            follow_redirects=True,
            headers={"accept": "application/json"},
        ) as client:
            for source_name, url in (
                ("open.er-api.com", OPEN_ER_API_URL),
                ("frankfurter.app", FRANKFURTER_API_URL),
            ):
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    payload = resp.json()
                    rates = payload.get("rates") if isinstance(payload, dict) else None
                    if isinstance(rates, dict) and rates.get("CNY") and rates.get("EUR"):
                        return rates, source_name
                except Exception as exc:
                    logger.info("FX rate source %s unavailable: %s", source_name, exc)
        return None


_FX_SERVICE = FxRateService()
_OFFLINE_FX_SERVICE = FxRateService(offline=True)


def fx_service(*, offline: bool = False) -> FxRateService:
    return _OFFLINE_FX_SERVICE if offline else _FX_SERVICE
