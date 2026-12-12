"""Official Graphiti OSS SEC excerpt baseline on an isolated embedded Kuzu store."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import tempfile
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from time import perf_counter

from exp5_meter import (
    EMBED,
    LLM,
    PRICE_SOURCE,
    RATES,
    BudgetExceeded,
    Cache,
    Meter,
    MeteredTransport,
    operation,
)
from research_closeout_evidence import digest, manifest, write_json

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "benchmarks/fixtures/livingdocbench-v2-sec-admitted-2026-12-09.json"
OUT = ROOT / "benchmarks/evidence/exp-baselines-graphiti-2026-12-09"


def source_excerpt(filing: dict, anchor: str) -> dict:
    from sec_filing_text import filing_paragraphs

    path = ROOT / "benchmarks" / filing["path"]
    if digest(path) != filing["sha256"]:
        raise ValueError(f"Source hash mismatch: {path.name}")
    paragraphs = filing_paragraphs(path.read_text()).splitlines()
    hits = [i for i, line in enumerate(paragraphs) if anchor in line]
    if not hits:
        hits = [i for i in range(len(paragraphs)) if anchor in " ".join(paragraphs[i:i + 3])]
    if not hits:
        raise ValueError(f"Anchor absent in {path.name}")
    # Favor the restatement/reconciliation table over unrelated repeats of the amount.
    def rank(i: int) -> tuple[int, int]:
        nearby = " ".join(paragraphs[max(0, i - 20):i + 21]).lower()
        return sum(word in nearby for word in ("restated", "adjustment", "previously reported")), -i

    index = max(hits, key=rank)
    return {"text": "\n".join(paragraphs[max(0, index - 3):index + 4]),
            "paragraph_index": index, "sha256": filing["sha256"],
            "acceptance_utc": filing["acceptance_utc"]}


def native_visible(edge, valid: datetime, tx: datetime) -> bool:
    # Kuzu TIMESTAMP loses offset metadata. Graphiti writes UTC.
    def utc(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    return (utc(edge.created_at) <= tx
            and (edge.expired_at is None or tx < utc(edge.expired_at))
            and (edge.valid_at is None or utc(edge.valid_at) <= valid)
            and (edge.invalid_at is None or valid < utc(edge.invalid_at)))


def contains(edges: list, value: str) -> bool:
    from decimal import Decimal

    pattern = r"(?<!\d)\d[\d,]*(?:\.\d+)?(?:\s+million)?"

    def numbers(text: str) -> list[Decimal]:
        values = []
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            token = match.group().lower().replace(",", "").split()
            values.append(Decimal(token[0]) * (1_000_000 if len(token) == 2 else 1))
        return values

    target = numbers(value)[-1]
    return any(target in numbers(edge.fact) for edge in edges)


async def evaluate(args, record: dict) -> None:
    os.environ.setdefault("GRAPHITI_TELEMETRY_ENABLED", "false")
    os.environ.setdefault("SEMAPHORE_LIMIT", "1")

    import httpx
    from graphiti_core import Graphiti
    from graphiti_core.cross_encoder.client import CrossEncoderClient
    from graphiti_core.driver.kuzu_driver import KuzuDriver
    from graphiti_core.edges import EntityEdge
    from graphiti_core.embedder.client import EmbedderClient
    from graphiti_core.graph_queries import get_fulltext_indices
    from graphiti_core.llm_client.config import LLMConfig
    from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
    from graphiti_core.nodes import EpisodeType
    from openai import APIConnectionError, AsyncOpenAI
    from pydantic import ValidationError
    from run_lightrag_dry import CHAT_ENDPOINT, EMBED_URL, _embed_texts, _role_keys

    if args.probe:
        with tempfile.TemporaryDirectory() as directory:
            driver = KuzuDriver(db=str(Path(directory) / "graph"))
            try:
                await driver.build_indices_and_constraints()
                record["backend_initialized"] = True
            finally:
                await driver.close()
        return

    keys = _role_keys(args.settings)
    semaphore = asyncio.Semaphore(1)
    work = args.work
    work.mkdir(parents=True, exist_ok=True)
    cache = Cache(work / "provider.sqlite")
    class LiveMeter(Meter):
        def _replay(self, key: str) -> None:
            return None

    meter = LiveMeter(cache, "graphiti-sec-2026-12-09", args.budget)
    previous_count = len(meter.rows())
    try:
        meter.check_prior_spend()
        async with httpx.AsyncClient(transport=MeteredTransport(meter), timeout=120) as http:
            openai = AsyncOpenAI(api_key=keys["llm"], base_url=CHAT_ENDPOINT, http_client=http, max_retries=0)

            class DashScopeCompletion:
                async def create(self, **kwargs):
                    return await openai.chat.completions.create(
                        **kwargs, extra_body={"enable_thinking": False},
                    )

            class DashScopeEmbedder(EmbedderClient):
                async def create(self, input_data):
                    texts = [input_data] if isinstance(input_data, str) else input_data
                    async with semaphore:
                        vectors = await _embed_texts(http, texts, keys["embedding"],
                                                     {"calls": 0, "input_tokens": 0})
                    return vectors[0].tolist()

                async def create_batch(self, input_data_list):
                    return [await self.create(text) for text in input_data_list]

            class CheckedLLM(OpenAIGenericClient):
                async def _generate_response(self, messages, response_model=None, *args, **kwargs):
                    for attempt in range(3):
                        try:
                            result = await super()._generate_response(messages, response_model, *args, **kwargs)
                            if response_model is not None:
                                response_model.model_validate(result)
                            return result
                        except (ValidationError, APIConnectionError):
                            if attempt == 2:
                                raise
                            await asyncio.sleep(0.5 * (attempt + 1))

            class NoSearchReranker(CrossEncoderClient):
                async def rank(self, query, passages):
                    raise RuntimeError("This baseline only evaluates temporal edge visibility")

            from types import SimpleNamespace

            client = SimpleNamespace(chat=SimpleNamespace(completions=DashScopeCompletion()))
            config = LLMConfig(model=LLM, small_model=LLM, temperature=0, max_tokens=4096)
            pairs = json.loads(FIXTURE.read_text())["pairs"]
            for pair in pairs[:1] if args.dry_run else pairs:
                with tempfile.TemporaryDirectory(dir=work) as directory:
                    driver = KuzuDriver(db=str(Path(directory) / "graph"))
                    graph = Graphiti(
                        graph_driver=driver,
                        llm_client=CheckedLLM(
                            config=config, client=client, structured_output_mode="json_object",
                        ),
                        cross_encoder=NoSearchReranker(),
                        embedder=DashScopeEmbedder(),
                    )
                    await graph.build_indices_and_constraints()
                    record["embedding_endpoint"] = EMBED_URL
                    try:
                        await run_pair(graph, EntityEdge, EpisodeType.text, pair, record,
                                           get_fulltext_indices(driver.provider))
                    except (BudgetExceeded, AssertionError):
                        raise
                    except Exception as exc:
                        record["pairs"][-1].update(error_type=type(exc).__name__, error=str(exc))
                        if args.dry_run:
                            raise
                    finally:
                        await graph.close()
            meter.check()
    finally:
        rows = meter.rows()
        record["provider_requests"] = rows[previous_count:]
        record["estimated_cny"] = sum(row.get("estimated_cny", 0) for row in record["provider_requests"])
        record["cumulative_estimated_cny"] = sum(row.get("estimated_cny", 0) for row in rows)
        record["cumulative_held_cny"] = sum(row["held_cny"] for row in rows)
        cache.close()


async def run_pair(graph, edge_type, episode_type, pair: dict, record: dict, indexes: list[str]) -> None:
    group = pair["doc_id"]
    fact = pair["fact"]
    row = {"doc_id": group, "fact": fact, "phases": []}
    record["pairs"].append(row)
    valid = datetime.fromisoformat(pair["report_date"]).replace(tzinfo=UTC)
    snapshots = []
    previous = []
    from graphiti_core.errors import GroupsEdgesNotFoundError

    async def read_edges() -> list:
        try:
            return await edge_type.get_by_group_ids(graph.driver, [""])
        except GroupsEdgesNotFoundError:
            return []

    observed_original = []
    for statement in indexes:
        await graph.driver.execute_query(statement)
    for phase, anchor in (("original", fact["previous"]), ("amendment", fact["restated"])):
        snippet = source_excerpt(pair[phase], anchor)
        evidence = {"phase": phase, "excerpt": snippet}
        row["phases"].append(evidence)
        with operation(f"{group}:{phase}") as op:
            started = perf_counter()
            try:
                result = await graph.add_episode(name=phase, episode_body=(
                                                f"{pair['registrant']} {pair[phase]['form']}; fiscal year ended "
                                                f"{pair['report_date']}. Financial statement excerpt:\n"
                                                + snippet["text"]
                                            ),
                                        source_description=pair["registrant"], reference_time=valid,
                                        source=episode_type, previous_episode_uuids=previous)
                previous.append(result.episode.uuid)
            finally:
                evidence.update(op.stats(), wall_s=perf_counter() - started, requests=len(op.requests),
                                requests_by_model={
                                    model: {"count": len(group_rows),
                                            "prompt_tokens": sum(x.get("prompt_tokens") or 0 for x in group_rows),
                                            "completion_tokens": sum(x.get("completion_tokens") or 0 for x in group_rows)}
                                    for model in (LLM, EMBED)
                                    if (group_rows := [x for x in op.requests if x["model"] == model])
                                })
        snapshots.append(datetime.now(UTC))
        if phase == "original":
            observed_original = await read_edges()
            # Kuzu FTS is a snapshot. Rebuild the SDK's indexes to include the original.
            for statement in indexes:
                table, index = re.findall(r"'([^']+)'", statement)[:2]
                await graph.driver.execute_query(f"CALL DROP_FTS_INDEX('{table}', '{index}');")
                await graph.driver.execute_query(statement)
    edges = await read_edges()
    before, after = ([edge for edge in edges if native_visible(edge, valid, tx)] for tx in snapshots)
    row.update(
        valid_time=valid, observed_transaction_cutoffs=snapshots,
        edges=[edge.model_dump(exclude={"fact_embedding"}) for edge in edges],
        historical_edge_ids=[edge.uuid for edge in before],
        current_edge_ids=[edge.uuid for edge in after],
        original_at_ingestion=contains(observed_original, fact["previous"]),
        historical_original=contains(before, fact["previous"]),
        historical_future=contains(before, fact["restated"]),
        current_amendment=contains(after, fact["restated"]),
        current_original_only=any(contains([edge], fact["previous"])
                                  and not contains([edge], fact["restated"]) for edge in after),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--probe", action="store_true")
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--execute", action="store_true")
    parser.add_argument("--budget", type=float, default=25)
    parser.add_argument("--settings", type=Path, default=ROOT / "data/deltarag.db")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    if not 0 <= args.budget <= 25:
        parser.error("--budget must be between 0 and 25 CNY")
    mode = "probe" if args.probe else "dry-run" if args.dry_run else "execute"
    record = {"mode": mode, "pairs": [], "price_source": PRICE_SOURCE,
              "rates": {model: RATES[model] for model in (LLM, EMBED)}, "text_embed_cny_per_million": 0.7,
              "account_invoice_verified": False, "versions": {}}
    for name in ("graphiti-core", "kuzu", "openai", "httpx"):
        try:
            record["versions"][name] = version(name)
        except PackageNotFoundError:
            record["versions"][name] = None
    try:
        asyncio.run(evaluate(args, record))
        record["status"] = "partial" if any("error" in row for row in record["pairs"]) else "completed"
    except Exception as exc:
        record.update(status="blocked", error_type=type(exc).__name__, error=str(exc))
        if hasattr(exc, "status_code"):
            record["http_status"] = exc.status_code
        raise
    finally:
        write_json(args.output / f"{mode}.json", record)
        manifest(args.output, [Path(__file__).resolve(), FIXTURE])


if __name__ == "__main__":
    main()
