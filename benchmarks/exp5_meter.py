"""Persist request reservations and replay successful exact HTTP payloads on resume."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import httpx

LLM = "deepseek-v4.1-flash-1017"
EMBED = "qwen3-vl-embedding"
RERANK = "qwen3-vl-rerank"
PRICE_SOURCE = "https://help.aliyun.com/zh/model-studio/model-pricing"
RATES = {LLM: (2.0, 8.0), EMBED: (1.8, 0.0), RERANK: (0.5, 0.0)}
COST_SCALE = 1_000_000_000  # integer nano-CNY


class BudgetExceeded(RuntimeError):
    pass


class UsageUnavailable(RuntimeError):
    pass


@dataclass
class Operation:
    name: str
    requests: list[dict] = field(default_factory=list)
    simulated_prompt_tokens: int = 0
    simulated_completion_tokens: int = 0

    def stats(self) -> dict:
        rows = self.requests
        used = [r for r in rows if r["model"] == LLM and r.get("prompt_tokens") is not None]
        return {
            "llm_prompt_tokens": sum(r["prompt_tokens"] for r in used),
            "llm_completion_tokens": sum(r["completion_tokens"] for r in used),
            "simulated_prompt_tokens": self.simulated_prompt_tokens,
            "simulated_completion_tokens": self.simulated_completion_tokens,
            "estimated_cny": sum(r.get("estimated_cny", 0) for r in rows),
            "request_cache_hits": sum(r["cache_hit"] for r in rows),
            "provider_latency_ms": sum(r.get("latency_ms", 0) for r in rows),
            "cached_provider_latency_ms": sum(r.get("latency_ms", 0) for r in rows if r["cache_hit"]),
            "request_sequences": [r["sequence"] for r in rows],
        }


active_operation: ContextVar[Operation | None] = ContextVar("exp5_operation", default=None)


@contextmanager
def operation(name: str):
    state = Operation(name)
    token = active_operation.set(state)
    try:
        yield state
    finally:
        active_operation.reset(token)


class Cache:
    def __init__(self, path: Path) -> None:
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS artifacts (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS http_cache (
                key TEXT PRIMARY KEY, body BLOB NOT NULL, source_id INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ledger (
                id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, ceiling INTEGER NOT NULL,
                metadata TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ledger_run ON ledger (run_id);
        """)

    def get(self, key: str):
        row = self.db.execute("SELECT value FROM artifacts WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, value) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO artifacts VALUES (?, ?)", (key, json.dumps(value)))

    def close(self) -> None:
        self.db.close()


def _usage(value: dict, model: str, is_image: bool) -> tuple[int, int, float]:
    if not isinstance(value, dict):
        raise UsageUnavailable(f"{model} response did not include provider usage")
    prompt = value.get("prompt_tokens", value.get("input_tokens", value.get("total_tokens")))
    completion = value.get("completion_tokens", value.get("output_tokens", 0))
    if (
        type(prompt) is not int or prompt < 0 or type(completion) is not int or completion < 0
        or (model == LLM and any(k not in value for k in ("prompt_tokens", "completion_tokens")))
    ):
        raise UsageUnavailable(f"{model} response did not include usable token counts")
    inputs, outputs = RATES[model]
    if model == EMBED:
        image = value.get("image_tokens", prompt if is_image else 0)
        if type(image) is not int or image < 0:
            raise UsageUnavailable(f"{model} response returned an invalid image token count")
        total = value.get("total_tokens")
        if type(total) is int and total >= image and total >= prompt:
            # DashScope qwen3-vl-embedding reports text-only input_tokens separately from
            # image_tokens, with total_tokens = input_tokens + image_tokens.
            text_tokens = total - image
            return total, completion, (image * inputs + text_tokens * 0.7) / 1_000_000
        if image > prompt:
            raise UsageUnavailable(f"{model} response returned an invalid image token count")
        return prompt, completion, (image * inputs + (prompt - image) * 0.7) / 1_000_000
    return prompt, completion, (prompt * inputs + completion * outputs) / 1_000_000


def _ceiling(payload: dict, size: int) -> int:
    model = payload["model"]
    if model == LLM:
        prompt, completion = size + 1024, payload["max_tokens"]
    elif model == EMBED:
        prompt, completion = 32_000, 0
    elif model == RERANK:
        prompt, completion = 120_000, 0
    else:
        raise ValueError(f"Unpriced model {model}")
    a, b = RATES[model]
    return math.ceil((prompt * a + completion * b) * (COST_SCALE // 1_000_000))


class Meter:
    def __init__(self, db: Cache, run_id: str, limit_cny: float) -> None:
        if not math.isfinite(limit_cny) or limit_cny < 0:
            raise ValueError("Budget must be finite and nonnegative")
        self.cache = db
        self.run_id = run_id
        self.limit = math.floor(limit_cny * COST_SCALE)
        self.blocked: BudgetExceeded | None = None
        self.fatal: Exception | None = None

    def check_prior_spend(self) -> None:
        (spent,) = self.cache.db.execute(
            "SELECT COALESCE(SUM(ceiling), 0) FROM ledger WHERE run_id=?", (self.run_id,),
        ).fetchone()
        if spent > self.limit:
            raise BudgetExceeded("Budget is below this run's previously committed reservations")

    def discard_response(self, key: str) -> None:
        with self.cache.db:
            self.cache.db.execute("DELETE FROM http_cache WHERE key=?", (key,))

    def _reserve(self, row: dict, cap: int) -> int:
        db = self.cache.db
        db.execute("BEGIN IMMEDIATE")
        with db:
            (spent,) = db.execute(
                "SELECT COALESCE(SUM(ceiling), 0) FROM ledger WHERE run_id=?", (self.run_id,)
            ).fetchone()
            if spent + cap > self.limit:
                self.blocked = BudgetExceeded(
                    f"Budget reached: held {spent / COST_SCALE:.6f} CNY, "
                    f"next request reserves {cap / COST_SCALE:.6f} CNY"
                )
                raise self.blocked
            cursor = db.execute(
                "INSERT INTO ledger(run_id, ceiling, metadata) VALUES (?, ?, ?)",
                (self.run_id, cap, json.dumps(row)),
            )
            return cursor.lastrowid

    def check(self) -> None:
        if self.blocked:
            raise self.blocked
        if self.fatal:
            raise self.fatal

    def rows(self) -> list[dict]:
        return [
            {"sequence": seq, **json.loads(metadata), "held_cny": cap / COST_SCALE}
            for seq, cap, metadata in self.cache.db.execute(
                "SELECT id, ceiling, metadata FROM ledger WHERE run_id=? ORDER BY id", (self.run_id,)
            )
        ]

    def _replay(self, key: str) -> tuple[bytes, dict] | None:
        row = self.cache.db.execute(
            """SELECT h.body, l.id, l.metadata FROM http_cache h
               JOIN ledger l ON h.source_id=l.id WHERE h.key=?""", (key,),
        ).fetchone()
        if row:
            return row[0], {"sequence": row[1], **json.loads(row[2]), "cache_hit": True}
        return None

    def _reconcile(self, request_id: int, key: str, row: dict, held: int, body: bytes | None) -> None:
        with self.cache.db:
            self.cache.db.execute(
                "UPDATE ledger SET ceiling=?, metadata=? WHERE id=?", (held, json.dumps(row), request_id)
            )
            if body is not None:
                self.cache.db.execute(
                    "INSERT OR REPLACE INTO http_cache VALUES (?, ?, ?)", (key, body, request_id)
                )

    async def send(
        self, transport: httpx.AsyncBaseTransport, request: httpx.Request,
    ) -> httpx.Response:
        self.check()
        scope = active_operation.get()
        if scope is None:
            raise RuntimeError("Provider request outside an Exp 5 operation")
        body = await request.aread()
        model = json.loads(body)["model"]
        # Keep scale/arm invocations independent for LLM query timing; share dense/rerank payloads.
        namespace = scope.name if model == LLM else ""
        key = sha256(str(request.url).encode() + b"\0" + namespace.encode() + b"\0" + body).hexdigest()
        replay = self._replay(key)
        if replay:
            content, row = replay
            scope.requests.append(row)
            return httpx.Response(200, content=content, request=request)
        reserve = _ceiling(json.loads(body), len(body))
        row = {
            "model": model, "scope": scope.name, "request_key": key, "cache_hit": False,
            "reserved_cny": reserve / COST_SCALE, "state": "reserved",
            "prompt_tokens": None, "completion_tokens": None, "latency_ms": None,
        }
        seq = self._reserve(row, reserve)
        started = perf_counter()
        stored = None
        held = reserve
        try:
            response = await transport.handle_async_request(request)
            try:
                content = await response.aread()
            finally:
                await response.aclose()
            row.update(status=response.status_code, state="http_error")
            if response.is_success:
                data = json.loads(content)
                prompt, completion, cost = _usage(data.get("usage"), model, b"data:image" in body)
                held = math.ceil(cost * COST_SCALE)
                row.update(
                    prompt_tokens=prompt, completion_tokens=completion,
                    estimated_cny=cost, provider_request_id=data.get("request_id") or data.get("id"),
                    usage=data["usage"], state="metered",
                )
                if held > reserve:
                    self.fatal = UsageUnavailable(f"{model} usage exceeded the preflight reservation")
                    raise self.fatal
                stored = content
            elif response.status_code in {400, 401, 403, 404, 413, 422, 429}:
                held = 0
            # Re-wrap the fully read content without transport-specific encodings.
            return httpx.Response(response.status_code, headers={
                k: v for k, v in response.headers.items() if k.lower() == "retry-after"
            }, content=content, request=request)
        except (UsageUnavailable, json.JSONDecodeError) as exc:
            self.fatal = exc
            row["state"] = "invalid_usage"
            raise
        except BaseException:
            row["state"] = "unconfirmed"
            raise
        finally:
            row["latency_ms"] = round((perf_counter() - started) * 1000, 3)
            self._reconcile(seq, key, row, held, stored)
            scope.requests.append({"sequence": seq, **row})


class MeteredTransport(httpx.AsyncBaseTransport):
    def __init__(self, meter: Meter, underlying: httpx.AsyncBaseTransport | None = None) -> None:
        self.meter = meter
        self.underlying = underlying or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self.meter.send(self.underlying, request)

    async def aclose(self) -> None:
        await self.underlying.aclose()
