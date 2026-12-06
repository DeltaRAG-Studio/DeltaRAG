"""Read-only provider configuration and conservative per-request spend guard."""

from __future__ import annotations

import json
import sqlite3
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter

import httpx

from deltarag.config import DeltaRAGConfig
from deltarag.security import SecretBox

ENDPOINT = "https://dashscope.aliyuncs.com/api/v1"
CEILINGS = {"qwen3-vl-embedding": 32_000, "qwen3-vl-rerank": 120_000}
meter_scope: ContextVar[str] = ContextVar("multimodal_eval_meter_scope", default="pilot")


def benchmark_config(root: Path, settings_db: Path) -> DeltaRAGConfig:
    keyfile = settings_db.parent / ".master.key"
    if not settings_db.is_file() or not keyfile.is_file():
        raise FileNotFoundError("Benchmark provider settings or master key unavailable")
    with sqlite3.connect(settings_db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as conn:
        (serialized,) = conn.execute(
            "SELECT value_json FROM system_settings WHERE key = 'runtime_config'"
        ).fetchone()
    settings = json.loads(serialized)
    box = SecretBox(key_path=keyfile)
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(root / "benchmark.db")
    cfg.storage.cas_dir = str(root / "blobs")
    cfg.storage.default_embedding_dim = 1024
    cfg.parser.ocr_fallback = "off"
    cfg.models.llm.provider = "none"
    for name, model in (("embedding", "qwen3-vl-embedding"), ("reranker", "qwen3-vl-rerank")):
        provider = getattr(cfg.models, name)
        provider.provider = "dashscope"
        provider.model = model
        provider.base_url = ENDPOINT
        provider.api_key = box.decrypt(settings[name].get("api_key_enc"))
        if not provider.api_key:
            raise RuntimeError(f"No configured DashScope credential for {name}")
        provider.supports_vision = True
        provider.timeout_seconds = 30
    cfg.models.embedding.dimensions = 1024
    cfg.models.embedding.batch_size = 1
    return cfg


@dataclass
class BudgetMeter:
    limit_cny: float
    rows: list[dict] = field(default_factory=list)
    charged_cny_upper: float = 0.0
    reserved_cny: float = 0.0
    rate_ceiling: float = 1.8 / 1_000_000
    ledger: Path | None = None

    def attach(self, model) -> None:
        model._client.event_hooks["request"].append(self.before)
        model._client.event_hooks["response"].append(self.after)

    def archive(self, event: str, row: dict) -> None:
        if self.ledger:
            with self.ledger.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"event": event, **row}, ensure_ascii=False) + "\n")

    async def before(self, request: httpx.Request) -> None:
        payload = json.loads(request.content)
        model = payload["model"]
        reserve = CEILINGS[model] * self.rate_ceiling
        if self.charged_cny_upper + self.reserved_cny + reserve > self.limit_cny:
            raise RuntimeError("Multimodal benchmark spend ceiling reached")
        input_data = payload["input"]
        query = input_data.get("query")
        row = {
            "model": model,
            "sequence": len(self.rows),
            "scope": meter_scope.get(),
            "rerank_documents": len(input_data.get("documents", [])),
            "query_modalities": sorted(query) if isinstance(query, dict) else [],
            "reserved_cny": round(reserve, 9),
        }
        self.rows.append(row)
        self.archive("request", row)
        self.reserved_cny += reserve
        request.extensions["deltarag_eval_meter"] = (row, reserve, perf_counter())

    async def after(self, response: httpx.Response) -> None:
        row, reserve, started = response.request.extensions["deltarag_eval_meter"]
        row.update(
            status=response.status_code, elapsed_ms=round((perf_counter() - started) * 1000, 3)
        )
        if response.is_success:
            await response.aread()
            payload = response.json()
            usage = payload.get("usage") or {}
            row["request_id"] = payload.get("request_id")
            row["usage"] = {key: value for key, value in usage.items() if type(value) is int}
            for key in ("total_tokens", "input_tokens", "prompt_tokens"):
                tokens = usage.get(key)
                if type(tokens) is int and tokens >= 0:
                    self.reserved_cny -= reserve
                    self.charged_cny_upper += tokens * self.rate_ceiling
                    self.archive("response", row)
                    return
        # Lost/failed responses and responses without metering retain their reservation.
        self.archive("response", row)

    def report(self) -> dict:
        estimate = 0.0
        for row in self.rows:
            usage = row.get("usage") or {}
            total = usage.get("total_tokens")
            if total is None:
                continue
            image = usage.get("image_tokens", 0)
            if row["model"] == "qwen3-vl-rerank":
                estimate += total * 0.5 / 1_000_000
            else:
                estimate += (image * 1.8 + max(0, total - image) * 0.7) / 1_000_000
        return {
            "limit_cny": self.limit_cny,
            "charged_cny_upper_from_usage": round(self.charged_cny_upper, 9),
            "unreconciled_reservations_cny": round(self.reserved_cny, 9),
            "account_invoice_verified": False,
            "estimated_cny_at_published_beijing_rates": round(estimate, 9),
            "requests": self.rows,
        }
