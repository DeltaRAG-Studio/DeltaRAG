"""Execute the fixed Exp 3 arms and retain every query outcome."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import perf_counter

from multimodal_e2e_corpus import create_views, image_hash, image_input, load_manifest
from multimodal_e2e_meter import BudgetMeter, benchmark_config, meter_scope
from multimodal_e2e_prepare import cache_key, load_views

from deltarag.engine.service import DeltaRAGService
from deltarag.providers.base import ModalInput

BUDGETS = (4, 8, 12, 20)
TOP_K = 4
MODES = ("text_to_image", "image_to_image", "image_and_text")


def citation(item: dict) -> dict:
    chunk = item["chunk"]
    return {
        "chunk_id": chunk.chunk_id,
        "document": chunk.external_id,
        "version": chunk.version,
        "page": chunk.page_num,
        "modality": chunk.modality,
        "section": chunk.section_path,
        "bbox": None if chunk.bbox is None else chunk.bbox.model_dump(),
        "hash": chunk.exact_hash,
        "score": item.get("final_score"),
    }


async def rerank(service, query: ModalInput, pool: list[dict]) -> list[dict]:
    if not pool:
        return []
    docs = []
    for item in pool:
        chunk = item["chunk"]
        data = (
            service.cas.read_bytes(chunk.blob_uri)
            if chunk.modality == "visual_region" and chunk.blob_uri
            else None
        )
        docs.append(ModalInput(text=chunk.text_content, image_bytes=data))
    queries = ([ModalInput(text=query.text)] if query.text else []) + (
        [ModalInput(image_bytes=query.image_bytes)] if query.image_bytes else []
    )
    scores = [0.0] * len(pool)
    for modal in queries:
        result = await service.reranker.rerank(modal, docs, top_n=len(docs))
        if sorted(row.index for row in result) != list(range(len(docs))):
            raise RuntimeError("Incomplete or invalid reranker candidate permutation")
        for rank, item in enumerate(result, 1):
            scores[item.index] += item.score if len(queries) == 1 else 1 / (60 + rank)
    ranked = sorted(range(len(pool)), key=lambda index: (-scores[index], index))
    return [pool[index] | {"final_score": scores[index]} for index in ranked]


def specs(variant: str) -> list[tuple[int, bool, bool]]:
    if variant == "text":
        return [(8, False, False)]
    arms = [(budget, True, rerank_on) for budget in BUDGETS for rerank_on in (False, True)]
    if variant == "region":
        arms.append((8, False, False))
    return arms


async def evaluate(
    service,
    collection,
    variant: str,
    group: dict,
    mode: str,
    image: bytes,
    *,
    timing_budget: int | None = None,
) -> list[dict]:
    prefix = "timing:" if timing_budget is not None else ""
    token = meter_scope.set(f"{prefix}{group['id']}:{mode}:{variant}:recall")
    shared_started = perf_counter()
    selected_image = image if mode != "text_to_image" else None
    query = (
        "" if mode == "image_to_image" else group["joint" if mode == "image_and_text" else "text"]
    )
    modal = ModalInput(text=query, image_bytes=selected_image if variant != "text" else None)
    degradations = []
    ranked = []
    error = ""
    engine = service.retrieval_for_collection(collection)
    try:
        if variant == "text" and not query:
            error = "vision_not_supported_by_text_arm"
        else:
            q_vec = await engine.embedder.embed_query(modal)
            if len(q_vec) != collection.embedding_dim:
                raise ValueError("query_embedding_dimension_mismatch")
            ranked, _, _ = await engine._recall_and_fuse_collection(
                collection=collection,
                query=query,
                q_vec=q_vec,
                temporal_mode="latest",
                fusion_mode="potas",
                tree_boost_enabled=False,
                at_time=None,
                at_tx_time=None,
                top_k=20,
                lineage_ids=None,
                now=datetime.now(UTC),
                skip_staged_activation=True,
                degradations=degradations,
            )
    except Exception as exc:
        error = type(exc).__name__
    finally:
        meter_scope.reset(token)
    shared_ms = (perf_counter() - shared_started) * 1000

    results = []
    requested = specs(variant) if timing_budget is None else [(timing_budget, True, True)]
    for budget, stratified, rerank_on in requested:
        label = f"{variant}:n{budget}:{int(stratified)}:{int(rerank_on)}"
        token = meter_scope.set(f"{prefix}{group['id']}:{mode}:{label}")
        started = perf_counter()
        pool = engine._reserve_visual_candidates(ranked, budget) if stratified else ranked[:budget]
        arm_failure = error
        hits = pool
        try:
            if rerank_on and not error:
                hits = await rerank(service, modal, pool)
        except Exception as exc:
            arm_failure = type(exc).__name__
        finally:
            meter_scope.reset(token)
        end = perf_counter()
        results.append(
            {
                "query_id": f"{group['id']}:{mode}",
                "group_id": group["id"],
                "mode": mode,
                "arm": label,
                "requested_budget": budget,
                "candidates": [citation(item) for item in pool],
                "hits": [citation(item) for item in hits[:TOP_K]],
                "wall_ms_shared_recall": round(shared_ms, 3),
                "wall_ms_arm_stage": round((end - started) * 1000, 3),
                "wall_ms_independent_query": round((end - shared_started) * 1000, 3)
                if timing_budget is not None
                else None,
                "query_image_sha256": image_hash(image) if selected_image else None,
                "failure": arm_failure or None,
                "degradations": [item.code for item in degradations],
            }
        )
    return results


async def collect(service, manifest: dict, args, directory: Path) -> None:
    receipts = []
    collections = {}
    for spec in manifest["documents"]:
        token = meter_scope.set("ingest:" + spec["id"])
        try:
            source = args.data / spec.get("pdf", f"{spec['id']}.pdf")
            cached = args.cache / f"{cache_key(spec, args.backend)}.json.gz" if args.cache else None
            if cached and cached.is_file():
                views = await asyncio.to_thread(load_views, cached)
            else:
                views = await asyncio.to_thread(
                    create_views, service, source, spec, args.backend, directory
                )
            for name, parsed in views.items():
                receipt = await service.upsert_parsed(
                    collection_name=f"exp3-{name}",
                    external_id=spec["id"],
                    title=spec["id"],
                    parsed=parsed,
                )
                if receipt.summary.llm_tokens_used:
                    raise RuntimeError("Generative model usage during ingestion")
                receipts.append(
                    {
                        "document": spec["id"],
                        "view": name,
                        "parser": parsed.parser_used,
                        "unit_count": len(parsed.units),
                        "visual_units": sum(
                            unit.modality == "visual_region" for unit in parsed.units
                        ),
                        "receipt": receipt.summary.model_dump(mode="json"),
                    }
                )
            print(f"Indexed {spec['id']} with {args.backend}", flush=True)
        finally:
            meter_scope.reset(token)
    (args.output / "ingest.json").write_text(json.dumps(receipts, indent=2) + "\n")
    for name in ("text", "page", "region"):
        collections[name] = await service.storage.get_collection(f"exp3-{name}")

    async def group_queries(group: dict) -> list[dict]:
        async with limiter:
            image = await asyncio.to_thread(image_input, args.data, group["image"])
            return [
                row
                for mode in MODES
                for variant, collection in collections.items()
                for row in await evaluate(service, collection, variant, group, mode, image)
            ]

    limiter = asyncio.Semaphore(args.concurrency)
    with (args.output / "per_query.jsonl").open("x", encoding="utf-8") as out:
        for work in asyncio.as_completed([group_queries(group) for group in manifest["groups"]]):
            for row in await work:
                out.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()
    if args.mode == "formal":
        await time_independent_queries(service, collections, manifest, args, limiter)


async def time_independent_queries(service, collections, manifest, args, limiter) -> None:
    sampled = sorted(
        manifest["groups"],
        key=lambda row: sha256(f"20261206-timing:{row['id']}".encode()).hexdigest(),
    )
    counts: dict[str, int] = {}
    selected = []
    for group in sampled:
        doc = group["document"]
        if counts.get(doc, 0) < 2:
            selected.append(group)
            counts[doc] = counts.get(doc, 0) + 1

    async def run_group(group):
        async with limiter:
            image = await asyncio.to_thread(image_input, args.data, group["image"])
            return [
                row
                for mode in MODES
                for variant in ("page", "region")
                for budget in BUDGETS
                for row in await evaluate(
                    service,
                    collections[variant],
                    variant,
                    group,
                    mode,
                    image,
                    timing_budget=budget,
                )
            ]

    with (args.output / "timed_queries.jsonl").open("x", encoding="utf-8") as out:
        for work in asyncio.as_completed([run_group(group) for group in selected]):
            for row in await work:
                out.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()


async def run_sweep(args, directory: Path) -> None:
    manifest = load_manifest(args.manifest, args.data, args.mode)
    if args.output.exists():
        raise FileExistsError("A new run requires a new evidence directory")
    args.output.mkdir(parents=True)
    (args.output / "manifest.json").write_bytes(args.manifest.read_bytes())
    meter = BudgetMeter(args.budget_cny, ledger=args.output / "provider_requests.jsonl")
    service = DeltaRAGService(benchmark_config(directory, args.settings_db))
    await service.start()
    try:
        meter.attach(service.embedder)
        meter.attach(service.reranker)
        await collect(service, manifest, args, directory)
    finally:
        (args.output / "billing.json").write_text(json.dumps(meter.report(), indent=2) + "\n")
        await service.stop()
