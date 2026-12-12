"""Token accounting for every model call DeltaRAG makes.

Providers rarely report usage for embeddings, rerankers and streamed chat. Where they do
we store the real numbers; everywhere else we estimate from the payload and mark the
event `estimated`, so a usage page never pretends to be an invoice.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import nullcontext
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any

from deltarag.engine.pricing import CatalogPriceIndex, fx_service
from deltarag.model_catalog import catalog_service
from deltarag.storage.base import StorageBackend
from deltarag.storage.tenant_context import tenant_scope

logger = logging.getLogger(__name__)

_usage_actor: ContextVar[tuple[str, str]] = ContextVar("usage_actor", default=("", ""))


def bind_usage_actor(tenant_id: str, user_id: str) -> None:
    _usage_actor.set((tenant_id, user_id))


def usage_actor(tenant_id: str) -> str:
    actor_tenant, user_id = _usage_actor.get()
    return user_id if actor_tenant == tenant_id else ""


# Latin text averages ~4 characters per token; CJK is closer to 1.5 characters.
_LATIN_CHARS_PER_TOKEN = 4.0
_CJK_CHARS_PER_TOKEN = 1.55


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3040 <= code <= 0x30FF
        or 0xAC00 <= code <= 0xD7AF
        or 0xF900 <= code <= 0xFAFF
    )


def estimate_tokens(text: str | None) -> int:
    """Cheap, deterministic token estimate that does not need a tokenizer."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if _is_cjk(ch))
    other = len(text) - cjk
    total = cjk / _CJK_CHARS_PER_TOKEN + other / _LATIN_CHARS_PER_TOKEN
    return max(1, round(total))


def estimate_many(texts: list[str] | None) -> int:
    return sum(estimate_tokens(text or "") for text in (texts or []))


class UsageRecorder:
    """Write-side helper shared by chat, retrieval, ingestion and the editor."""

    def __init__(self, storage: StorageBackend, *, offline: bool = False) -> None:
        self.storage = storage
        self.offline = offline

    async def record(
        self,
        *,
        source: str,
        provider: str = "",
        model: str = "",
        operation: str = "",
        tenant_id: str = "default",
        user_id: str | None = None,
        prompt_tokens: int = 0,
        output_tokens: int = 0,
        estimated: bool = True,
        ref_id: str = "",
        collection: str = "",
        metadata: dict[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> None:
        if prompt_tokens <= 0 and output_tokens <= 0:
            return
        event = {
            "event_id": uuid.uuid4().hex,
            "tenant_id": tenant_id or "default",
            "user_id": usage_actor(tenant_id) if user_id is None else user_id,
            "source": source,
            "provider": provider or "",
            "model": model or "",
            "operation": operation or "",
            "prompt_tokens": int(prompt_tokens),
            "output_tokens": int(output_tokens),
            "total_tokens": int(prompt_tokens) + int(output_tokens),
            "estimated": estimated,
            "ref_id": ref_id or "",
            "collection": collection or "",
            "metadata": metadata or {},
            "created_at": (created_at or datetime.now(UTC)).isoformat(),
        }
        try:
            # Benchmark accounting uses the request actor even when data is in a scratch workspace.
            with tenant_scope(event["tenant_id"]) if source.startswith("benchmark.") else nullcontext():
                await self.storage.record_usage([event])
        except Exception as exc:  # accounting must never break a request
            logger.warning("Failed to record usage event: %s", exc)

    async def summary(
        self,
        tenant_id: str,
        *,
        days: int = 30,
        user_id: str = "",
        refresh_pricing: bool = False,
    ) -> dict[str, Any]:
        days = max(1, min(days, 365))
        midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        since = (midnight - timedelta(days=days - 1)).isoformat()
        rows = await self.storage.usage_rows(tenant_id, since=since, user_id=user_id)

        cat = catalog_service(offline=self.offline)
        fx = fx_service(offline=self.offline)
        if refresh_pricing:
            await fx.refresh(force=True)
            entries, catalog_source = cat.cached_entries()
            cat.trigger_background_refresh()
        else:
            entries, catalog_source = cat.cached_entries()
            cat.trigger_background_refresh()
            fx.trigger_background_refresh()

        price_index = CatalogPriceIndex(entries)
        fx_snap = fx.snapshot()

        totals: dict[str, Any] = {
            "prompt_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "events": 0,
            "input_cost_usd": 0.0,
            "output_cost_usd": 0.0,
            "cost_usd": 0.0,
            "priced_tokens": 0,
            "unpriced_tokens": 0,
        }
        estimated_events = 0
        by_source: dict[str, dict[str, Any]] = {}
        by_model: dict[str, dict[str, Any]] = {}
        by_user: dict[str, dict[str, Any]] = {}
        by_day: dict[str, dict[str, Any]] = {}
        unpriced_models: set[str] = set()

        for row in rows:
            total = int(row.get("total_tokens") or 0)
            prompt = int(row.get("prompt_tokens") or 0)
            output = int(row.get("output_tokens") or 0)
            events = int(row.get("events") or 0)
            est = int(row.get("estimated_events") or 0)
            provider = str(row.get("provider") or "")
            model_name = str(row.get("model") or "")
            quote = price_index.resolve(provider, model_name)

            if quote.priced:
                in_cost = (prompt / 1_000_000.0) * float(quote.input_per_m or 0.0)
                out_cost = (output / 1_000_000.0) * float(quote.output_per_m or 0.0)
                row_cost = in_cost + out_cost
                totals["priced_tokens"] += total
            else:
                in_cost = 0.0
                out_cost = 0.0
                row_cost = 0.0
                totals["unpriced_tokens"] += total

            totals["prompt_tokens"] += prompt
            totals["output_tokens"] += output
            totals["total_tokens"] += total
            totals["events"] += events
            totals["input_cost_usd"] += in_cost
            totals["output_cost_usd"] += out_cost
            totals["cost_usd"] += row_cost
            estimated_events += est

            source = str(row.get("source") or "unknown")
            bucket = by_source.setdefault(
                source,
                {
                    "source": source,
                    "total_tokens": 0,
                    "prompt_tokens": 0,
                    "output_tokens": 0,
                    "events": 0,
                    "input_cost_usd": 0.0,
                    "output_cost_usd": 0.0,
                    "cost_usd": 0.0,
                },
            )
            bucket["total_tokens"] += total
            bucket["prompt_tokens"] += prompt
            bucket["output_tokens"] += output
            bucket["events"] += events
            bucket["input_cost_usd"] += in_cost
            bucket["output_cost_usd"] += out_cost
            bucket["cost_usd"] += row_cost

            model_key = f"{provider}/{model_name}".strip("/")
            if model_key:
                if not quote.priced:
                    unpriced_models.add(model_key)
                model_bucket = by_model.setdefault(
                    model_key,
                    {
                        "model": model_key,
                        "provider": provider,
                        "model_id": model_name,
                        "prompt_tokens": 0,
                        "output_tokens": 0,
                        "total_tokens": 0,
                        "events": 0,
                        "sources": set(),
                        "input_cost_usd": 0.0,
                        "output_cost_usd": 0.0,
                        "cost_usd": 0.0,
                        "input_price_per_m": quote.input_per_m,
                        "output_price_per_m": quote.output_per_m,
                        "price_source": quote.source,
                        "priced": quote.priced,
                    },
                )
                model_bucket["prompt_tokens"] += prompt
                model_bucket["output_tokens"] += output
                model_bucket["total_tokens"] += total
                model_bucket["events"] += events
                model_bucket["input_cost_usd"] += in_cost
                model_bucket["output_cost_usd"] += out_cost
                model_bucket["cost_usd"] += row_cost
                model_bucket["sources"].add(source)

            user_key = str(row.get("user_id") or "")
            user_bucket = by_user.setdefault(
                user_key,
                {
                    "user_id": user_key,
                    "total_tokens": 0,
                    "prompt_tokens": 0,
                    "output_tokens": 0,
                    "events": 0,
                    "input_cost_usd": 0.0,
                    "output_cost_usd": 0.0,
                    "cost_usd": 0.0,
                },
            )
            user_bucket["total_tokens"] += total
            user_bucket["prompt_tokens"] += prompt
            user_bucket["output_tokens"] += output
            user_bucket["events"] += events
            user_bucket["input_cost_usd"] += in_cost
            user_bucket["output_cost_usd"] += out_cost
            user_bucket["cost_usd"] += row_cost

            day = str(row.get("day") or "")
            if day:
                day_bucket = by_day.setdefault(
                    day,
                    {
                        "day": day,
                        "prompt_tokens": 0,
                        "output_tokens": 0,
                        "total_tokens": 0,
                        "events": 0,
                        "cost_usd": 0.0,
                    },
                )
                day_bucket["prompt_tokens"] += prompt
                day_bucket["output_tokens"] += output
                day_bucket["total_tokens"] += total
                day_bucket["events"] += events
                day_bucket["cost_usd"] += row_cost

        for key in ("input_cost_usd", "output_cost_usd", "cost_usd"):
            totals[key] = round(totals[key], 6)
        for bucket in by_source.values():
            for key in ("input_cost_usd", "output_cost_usd", "cost_usd"):
                bucket[key] = round(bucket[key], 6)
        for bucket in by_model.values():
            bucket["sources"] = sorted(bucket["sources"])
            for key in ("input_cost_usd", "output_cost_usd", "cost_usd"):
                bucket[key] = round(bucket[key], 6)
        for bucket in by_user.values():
            for key in ("input_cost_usd", "output_cost_usd", "cost_usd"):
                bucket[key] = round(bucket[key], 6)
        for bucket in by_day.values():
            bucket["cost_usd"] = round(bucket["cost_usd"], 6)

        priced_share = (
            round(totals["priced_tokens"] / totals["total_tokens"], 4)
            if totals["total_tokens"]
            else 1.0
        )

        return {
            "tenant_id": tenant_id,
            "days": days,
            "totals": totals,
            "estimated_events": estimated_events,
            "estimated_share": round(estimated_events / totals["events"], 4)
            if totals["events"]
            else 0.0,
            "pricing": {
                "base_currency": "USD",
                "priced_token_share": priced_share,
                "unpriced_models": sorted(unpriced_models),
                "fx_rates": fx_snap["rates"],
                "fx_source": fx_snap["source"],
                "fx_updated_at": fx_snap["updated_at"],
                "catalog_source": catalog_source,
            },
            "by_source": sorted(by_source.values(), key=lambda x: x["total_tokens"], reverse=True),
            "by_model": sorted(by_model.values(), key=lambda x: x["total_tokens"], reverse=True),
            "by_user": sorted(by_user.values(), key=lambda x: x["total_tokens"], reverse=True),
            "by_day": sorted(by_day.values(), key=lambda x: x["day"]),
        }
