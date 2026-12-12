"""Real provider replay on the unchanged Exp 10D questions; no access to labels."""

import asyncio
import getpass
import json
import math
import time
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from run_exp10d import ROOT, DeltaRAGService, config, run

from deltarag.config import EmbeddingModelConfig, RerankerModelConfig
from deltarag.providers.base import ModalInput
from deltarag.providers.factory import create_embedder, create_reranker
from deltarag.token_counts import reported_model_usage

BASE = ROOT / "datasets/exp10e"


def key(x):
    return sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()


async def replay(provider=None, cache=None, runner=run):
    calls = []
    missing = []
    with TemporaryDirectory() as tmp:
        cfg = config(Path(tmp) / "index", "incremental")
        if provider:
            cfg.models.embedding = EmbeddingModelConfig(provider=provider)
        svc = DeltaRAGService(cfg)
        await svc.start()
        try:
            emb = svc.embedder
            original = emb.embed_items

            async def resolve(items, role):
                names = [(role, i.text) for i in items]
                calls.extend(names)
                if provider is None:
                    return await original(items)
                if any(name not in cache for name in names):
                    missing.extend(name for name in names if name not in cache)
                    raise ValueError("unplanned embedding input")
                return [cache[name] for name in names]

            async def batch(items):
                return await resolve(items, "document")

            async def query(item):
                return (await resolve([item], "query"))[0]

            emb.embed_items = batch
            emb.embed_query = query
            result = await runner(svc)
            if missing or not calls:
                raise ValueError("incomplete replay")
            return calls, result
        finally:
            await svc.stop()


async def plan():
    BASE.mkdir(parents=True, exist_ok=True)
    calls, _ = await replay()
    unique = sorted(set(calls))
    print(
        "calls",
        len(calls),
        "unique",
        len(unique),
        "query",
        sum(x[0] == "query" for x in unique),
        flush=True,
    )
    (BASE / "plan.json").write_text(json.dumps(unique))
    return unique


async def live(provider, secret):
    unique = await plan()
    ec = EmbeddingModelConfig(provider=provider, api_key=secret, batch_size=128)
    rc = RerankerModelConfig(provider=provider, api_key=secret)
    embed = create_embedder(ec)
    rerank = create_reranker(rc)
    folder = BASE / provider
    folder.mkdir(exist_ok=True)
    sem = asyncio.Semaphore(2 if provider == "jina" else 6)
    resume = 0.0

    async def request(role, inputs, invoke):
        nonlocal resume
        path = folder / (key([ec.model, rc.model, ec.dimensions, role, inputs]) + ".json")
        if path.exists():
            return json.loads(path.read_bytes())["value"]
        async with sem:
            usage = []
            token = reported_model_usage.set(usage)
            start = time.monotonic()
            try:
                for attempt in range(6):
                    if time.monotonic() < resume:
                        await asyncio.sleep(resume - time.monotonic())
                    start = time.monotonic()
                    try:
                        value = await invoke()
                        break
                    except Exception as exc:
                        response = getattr(exc, "response", None)
                        if getattr(response, "status_code", 0) != 429 or attempt == 5:
                            raise
                        h = response.headers
                        delay = h.get("retry-after", "")
                        delay = float(delay) if delay.isdigit() else 61
                        print(
                            "rate limit",
                            role,
                            delay,
                            {k: v for k, v in h.items() if "ratelimit" in k},
                            flush=True,
                        )
                        resume = time.monotonic() + delay + 1
            finally:
                reported_model_usage.reset(token)
            data = {
                "role": role,
                "value": value,
                "seconds": time.monotonic() - start,
                "usage": usage,
            }
            path.with_suffix(".tmp").write_text(json.dumps(data, allow_nan=False))
            path.with_suffix(".tmp").replace(path)
            return value

    cache = {}

    async def group(names):
        role = names[0][0]
        items = [ModalInput(text=t) for _, t in names]

        async def invoke():
            if role == "query":
                if provider == "jina":
                    return await embed._embed(items, "retrieval.query")
                return [await embed.embed_query(items[0])]
            return await embed.embed_items(items)

        vectors = await request(role, names, invoke)
        for name, vec in zip(names, vectors, strict=True):
            if len(vec) != 1024 or not all(map(math.isfinite, vec)):
                raise ValueError("vector")
            cache[name] = vec

    async def execute(jobs):
        results = await asyncio.gather(*jobs, return_exceptions=True)
        failures = [x for x in results if isinstance(x, Exception)]
        if failures:
            print("failures", len(failures), flush=True)
            raise failures[0]

    try:
        for role in ("document", "query"):
            names = [n for n in unique if n[0] == role]
            size = 128 if provider == "jina" else 1
            if provider == "jina" and role == "document":
                remaining = []
                for i in range(0, len(names), 16):
                    chunk = names[i : i + 16]
                    if (
                        folder / (key([ec.model, rc.model, ec.dimensions, role, chunk]) + ".json")
                    ).exists():
                        await group(chunk)
                    else:
                        remaining.extend(chunk)
                names = remaining
            await execute([group(names[i : i + size]) for i in range(0, len(names), size)])
            print(provider, role, len(cache), flush=True)
        calls, raw = await replay(provider, cache)
        (folder / "embedding.out").write_text(json.dumps(raw))
        jobs = {}
        for row in raw["rows"]:
            pair = (row["query"], tuple(h["text"] for h in row["hits"]))
            jobs.setdefault(pair, []).append(row)

        async def rank(pair, rows):
            q, docs = pair

            async def invoke():
                results = await rerank.rerank(
                    ModalInput(text=q), [ModalInput(text=t) for t in docs], len(docs)
                )
                return [[r.index, r.score] for r in results]

            ranks = (
                await request("rerank", pair, invoke)
                if len(docs) > 1
                else [[i, None] for i in range(len(docs))]
            )
            if sorted(i for i, _ in ranks) != list(range(len(docs))):
                raise ValueError("partial ranking")
            for row in rows:
                row["reranked"] = [dict(row["hits"][i], rerank_score=s) for i, s in ranks]

        print("rerank groups", len(jobs), flush=True)
        await execute([rank(k, v) for k, v in jobs.items()])
        raw.update(
            provider=provider,
            embedding=ec.model,
            rerank=rc.model,
            embedding_inputs=len(calls),
            unique=len(cache),
        )
        (folder / "results.out").write_text(json.dumps(raw, allow_nan=False))
        print(provider, "done", flush=True)
    finally:
        await embed.close()
        await rerank.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("provider", choices=["plan", "dashscope", "jina"])
    p = parser.parse_args().provider
    asyncio.run(plan() if p == "plan" else live(p, getpass.getpass("Provider key: ")))
