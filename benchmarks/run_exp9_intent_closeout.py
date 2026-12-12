"""Holdout comparison of product routing and a route forced by query-intent labels."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import tempfile
from dataclasses import replace
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from exp5_delta import overlap
from exp9_corpus import BENCH, TEXT_MODALITIES
from exp9_encoder import MODEL, REVISION, Encoder
from run_public_weak_layout import normalize
from run_qasper_holdout_parser_stages import load_inputs, source_has_anchor, source_pages

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.models import RoutedSearchRequest
from deltarag.providers.base import BaseEmbedder, ModalInput

FIXTURE = BENCH / "fixtures/exp9-intent-closeout-2026-12-12.json"
DATA = BENCH / "datasets/qasper-weak-holdout"
COLLECTION = "intent-closeout"
ROUTES = {"structure": "tree_drilldown", "content": "corpus_hybrid", "mixed": "blended"}
ARMS = ("auto", "intent", "oracle")
FAILURES = {
    "query_embedding_failed", "query_embedding_dimension_mismatch",
    "text_vectors_pending", "text_vectors_failed", "rerank_failed",
}


class LocalEmbedder(BaseEmbedder):
    provider_name = "local-benchmark"
    model_name = MODEL
    dimensions = 1024
    supports_vision = False

    def __init__(self) -> None:
        self.encoder = Encoder()
        self.cache: dict[str, list[float]] = {}
        self.encoded = 0

    async def embed_items(self, items: list[ModalInput]) -> list[list[float]]:
        if any(item.image_bytes for item in items):
            raise ValueError("The text benchmark does not index images")
        texts = list(dict.fromkeys(item.text for item in items if item.text not in self.cache))
        if texts:
            self.cache.update(zip(texts, self.encoder.encode(texts).tolist(), strict=True))
            self.encoded += len(texts)
        return [self.cache[item.text] for item in items]


def cases_from_sources(path: Path, pdfs: Path) -> tuple[dict, list[dict], dict]:
    raw = path.read_bytes()
    protocol = json.loads(raw)
    fixtures = BENCH / "fixtures"
    source_file = fixtures / protocol["source_fixture"]
    source, hashes = load_inputs(pdfs, source_file, fixtures / protocol["source_hashes"])
    selected_files = {
        source["cases"][index][0] for index, *_ in protocol["families"]
    }
    pages = source_pages(pdfs, {"documents": sorted(selected_files)})
    cases = []
    for index, heading_page, structure, mixed in protocol["families"]:
        source_case = source["cases"][index]
        name, body_page, section, content, anchor = source_case
        if not source_has_anchor(pages, source_case):
            raise ValueError(f"Body anchor mismatch for {name}:{body_page}")
        if not (1 <= heading_page <= len(pages[name])
                and normalize(section) in pages[name][heading_page - 1]):
            raise ValueError(f"Heading anchor mismatch for {name}:{heading_page}")
        for kind, query in zip(ROUTES, (structure, content, mixed), strict=True):
            cases.append({
                "id": f"{index:02}-{kind}", "kind": kind, "document": name,
                "section": section, "heading_page": heading_page, "body_page": body_page,
                "query": query, "body_anchor": anchor,
            })
    if len({case["document"] for case in cases}) != len(protocol["families"]):
        raise ValueError("Expected one question family per document")
    return {
        **protocol, "fixture_sha256": sha256(raw).hexdigest(),
        "source_fixture_sha256": sha256(source_file.read_bytes()).hexdigest(),
        "pdf_sha256": {name: hashes[name] for name in sorted(selected_files)},
    }, cases, source["documents"]


def key(chunk) -> tuple:
    return chunk.external_id, chunk.version, chunk.page_num, chunk.section_path


def unique(chunks, k: int) -> list:
    citations = {}
    for chunk in chunks:
        if chunk is not None and chunk.page_num is not None:
            citations.setdefault(key(chunk), chunk)
        if len(citations) == k:
            break
    return list(citations.values())


def ordered_citations(hybrid: list, drill: list, k: int, *, fuse: bool) -> list:
    if not fuse:
        return unique((x for row in zip_longest(hybrid, drill) for x in row), k)
    scores: dict[tuple, float] = {}
    chunks = {}
    for channel in (hybrid, drill):
        for rank, chunk in enumerate(unique(channel, k), 1):
            cid = key(chunk)
            chunks.setdefault(cid, chunk)
            scores[cid] = scores.get(cid, 0.0) + 1 / (60 + rank)
    return [chunks[cid] for cid in sorted(scores, key=scores.__getitem__, reverse=True)[:k]]


def heading_name(path: str) -> str:
    leaf = path.rsplit(" > ", 1)[-1].strip()
    return normalize(re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", leaf))


def score(case: dict, citations: list, version: int) -> dict:
    rows = []
    for chunk in citations:
        visible = chunk.external_id == case["document"] and chunk.version == version
        rows.append({
            "document": chunk.external_id, "version": chunk.version, "page": chunk.page_num,
            "section": chunk.section_path,
            "visible": visible,
            "heading_hit": visible and chunk.page_num == case["heading_page"]
            and heading_name(chunk.section_path) == normalize(case["section"]),
            "body_hit": visible and chunk.page_num == case["body_page"]
            and normalize(case["body_anchor"]) in normalize(chunk.text_content),
        })
    heading, body = (any(row[name] for row in rows) for name in ("heading_hit", "body_hit"))
    succeeded = {
        "structure": heading, "content": body, "mixed": heading and body,
    }[case["kind"]]
    return {
        "hit": succeeded, "heading_hit": heading, "body_hit": body,
        "wrong_revision": any(not row["visible"] for row in rows), "citations": rows,
    }


async def evaluate(service, case, arm, receipt, k):
    requested = ROUTES[case["kind"]] if arm == "oracle" else "auto"
    response = await service.routed_search(
        collection_name=COLLECTION,
        request=RoutedSearchRequest(
            external_id=case["document"], query=case["query"], route_mode=requested,
            intent_routing=arm == "intent", top_k=k, max_drilldown_sections=k,
            max_section_chunks=8, temporal_mode="point_in_time",
            at_time=receipt.valid_from, at_tx_time=receipt.committed_at, historical_tree_boost=True,
        ),
    )
    search = response.search
    degradations = [event.code for event in search.degradations] if search else []
    if FAILURES.intersection(degradations):
        raise RuntimeError(f"{case['id']} {arm} degraded: {degradations}")
    hybrid = [hit.chunk for hit in search.hits] if search else []
    branches = [
        sorted(section.chunks, key=lambda chunk: -overlap(case["query"], chunk.text_content))
        for section in response.drilldown
    ]
    drill = unique((x for row in zip_longest(*branches) for x in row), k)
    intent = response.routing_signals.get("query_intent")
    fuse = intent == "mixed" or (arm == "oracle" and case["kind"] == "mixed")
    citations = ordered_citations(hybrid, drill, k, fuse=fuse)
    return {
        **score(case, citations, receipt.version), "selected_route": response.selected_mode,
        "routing_reason": response.routing_reason, "predicted_intent": intent,
        "engine_latency_ms": response.latency_ms, "query_degradations": degradations,
    }


def summarize(rows: list[dict], protocol: dict) -> dict:
    generator = np.random.default_rng(protocol["bootstrap_seed"])
    docs = sorted({row["document"] for row in rows})
    sample = generator.integers(len(docs), size=(protocol["bootstrap_draws"], len(docs)))
    grouped = {}
    for kind in ("all", *ROUTES):
        group = [row for row in rows if kind == "all" or row["kind"] == kind]
        summary = {"n": len(group), "hits": {
            arm: sum(row["arms"][arm]["hit"] for row in group) for arm in ARMS
        }}
        for arm in ("intent", "oracle"):
            deltas = np.array([
                np.mean([int(row["arms"][arm]["hit"]) - int(row["arms"]["auto"]["hit"])
                         for row in group if row["document"] == doc])
                for doc in docs
            ])
            lower, upper = np.quantile(deltas[sample].mean(axis=1), [0.025, 0.975])
            summary[f"{arm}_vs_auto"] = {
                "delta": float(deltas.mean()), "ci95": [float(lower), float(upper)],
                "non_inferior": bool(lower > -protocol["non_inferiority_margin"]),
            }
        grouped[kind] = summary
    wrong = {arm: sum(row["arms"][arm]["wrong_revision"] for row in rows) for arm in ARMS}
    return {
        "groups": grouped, "wrong_revision_queries": wrong, "gate": {
            arm: wrong[arm] == 0 and all(item[f"{arm}_vs_auto"]["non_inferior"]
                                        for item in grouped.values())
            for arm in ("intent", "oracle")
        },
    }


async def run(protocol: dict, cases: list, titles: dict, pdfs: Path) -> dict:
    embedder = LocalEmbedder()
    print(f"loaded {MODEL} on {embedder.encoder.device}", flush=True)
    with tempfile.TemporaryDirectory(prefix="deltarag-exp9-intent-") as tmp:
        cfg = DeltaRAGConfig()
        cfg.storage.backend = "sqlite"
        cfg.storage.sqlite_path = str(Path(tmp) / "index.sqlite")
        cfg.storage.cas_dir = str(Path(tmp) / "blobs")
        cfg.storage.default_embedding_dim = cfg.models.embedding.dimensions = embedder.dimensions
        cfg.models.embedding.provider = "mock"
        cfg.models.embedding.batch_size = 8
        cfg.models.reranker.provider = cfg.models.llm.provider = "none"
        cfg.parser.ocr_fallback = "off"
        service = DeltaRAGService(cfg)
        await service.start()
        service.embedder = service.retrieval.embedder = service.diff_engine.embedder = embedder
        receipts = {}
        index = {}
        rows = []
        try:
            with (
                patch.object(service, "embedder_for_collection", return_value=embedder),
                patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False),
                patch("deltarag.parsers.docling_parser.docling_serve_url", return_value=""),
            ):
                for case in cases:
                    name = case["document"]
                    if name not in receipts:
                        parsed = service.parser.parse_file(pdfs / name, title=titles[name])
                        parsed = replace(parsed, units=[
                            u for u in parsed.units if u.modality in TEXT_MODALITIES and u.text_content
                        ])
                        receipts[name] = await service.upsert_parsed(
                            collection_name=COLLECTION, external_id=name, title=titles[name],
                            parsed=parsed,
                        )
                        receipt = receipts[name]
                        if receipt.summary.embed_status != "READY":
                            raise RuntimeError(f"{name} did not reach READY")
                        index[name] = {"chunks": len(parsed.units), "parser": parsed.parser_used}
                        print(f"indexed {name} ({len(parsed.units)} text units)", flush=True)
                    arms = {
                        arm: await evaluate(service, case, arm, receipts[name], protocol["top_k"])
                        for arm in ARMS
                    }
                    rows.append({**case, "arms": arms})
        finally:
            await service.stop()
    return {
        "protocol": protocol, "model": MODEL, "model_revision": REVISION,
        "device": embedder.encoder.device, "unique_encoded_inputs": embedder.encoded,
        "index": index, "summary": summarize(rows, protocol), "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--pdfs", type=Path, default=DATA)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    protocol, cases, titles = cases_from_sources(args.fixture, args.pdfs)
    print(f"verified {len(cases)} queries on {len(protocol['pdf_sha256'])} source PDFs", flush=True)
    if args.output:
        result = asyncio.run(run(protocol, cases, titles, args.pdfs))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps(result["summary"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
