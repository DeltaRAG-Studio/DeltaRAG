"""Replay frozen weak-layout cases and capture the actual pre-ranking evidence pool."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf

from deltarag.engine.retrieval import TemporalRetrievalEngine
from deltarag.parsers.docling_parser import DoclingParser


def load_gold(fixture, source):
    if source is None:
        return {}
    from run_qasper_mixed import normalized_evidence

    gold = json.loads(source.read_text())
    details = {}
    for filename, _, _, question, anchor in fixture["cases"]:
        item = gold[Path(filename).stem]
        for qa in item["qas"]:
            if qa["question"].strip() != question:
                continue
            evidence = {
                normalized_evidence(span)
                for answer in qa["answers"]
                if not answer["answer"]["unanswerable"]
                for span in answer["answer"]["evidence"]
            }
            details[filename, question] = sorted(span for span in evidence if anchor in span)
    return details


def index_positions(entries, match):
    return [rank for rank, chunk in enumerate(entries, 1) if match(chunk)]


async def evaluate(args):
    from public_text_embeddings import MiniLMEmbedder
    from public_text_reranker import MiniLMCrossEncoder
    from run_public_weak_layout import is_evidence, is_section, normalize, run_arm, summarize

    fixture = json.loads(args.fixture.read_text())
    gold = load_gold(fixture, args.gold)
    embedder = MiniLMEmbedder(args.model, args.tokenizer)
    current = iter(fixture["cases"])
    parsed = {}
    traces = []
    parse_document = DoclingParser.parse_file
    recall = TemporalRetrievalEngine._recall_and_fuse_collection
    search = TemporalRetrievalEngine.search
    reranker = (
        MiniLMCrossEncoder(args.reranker_model, args.reranker_tokenizer)
        if args.reranker_model
        else None
    )
    baseline_rows = []
    cases = iter(fixture["cases"])

    def record_parse(parser, file_path, **kwargs):
        result = parse_document(parser, file_path, **kwargs)
        if args.diagnose:
            pages = defaultdict(list)
            for unit in result.units:
                if unit.modality == "text":
                    pages[unit.page_num].append(normalize(unit.text_content))
            with pymupdf.open(file_path) as document:
                raw = [normalize(page.get_text("text")) for page in document]
            parsed[file_path.name] = (raw, pages)
        return result

    async def record_recall(engine, **kwargs):
        ranked, tree_ms, recall_ms = await recall(engine, **kwargs)
        if not args.diagnose:
            return ranked, tree_ms, recall_ms
        file, page, _, question, anchor = next(current)
        assert question == kwargs["query"]
        match = lambda chunk: is_evidence(chunk, file, page, normalize(anchor))
        raw, pages = parsed[file]
        units = pages[page]
        evidence = gold.get((file, question), [])
        candidates = index_positions([entry["chunk"] for entry in ranked], match)
        cutoff = max(kwargs["top_k"], engine.rerank_candidates)
        rerank_pool = engine._reserve_visual_candidates(ranked, cutoff)
        store = engine.storage
        collection_id = kwargs["collection"].collection_id
        now = kwargs["now"]
        vector = await store.vector_search_active(
            collection_id, kwargs["q_vec"], top_k=100, modality="text", as_of_valid=now
        )
        lexical = await store.bm25_search_active(
            collection_id, question, top_k=100, as_of_valid=now
        )
        channels = {
            "dense": "vector_score",
            "lexical": "bm25_score",
            "directory": "tree_prior_score",
        }
        traces.append(
            {
                "document": file,
                "page": page,
                "question": question,
                "anchor": anchor,
                "raw_pdf_anchor": anchor in raw[page - 1],
                "parsed_page_anchor": anchor in " ".join(units),
                "parsed_unit_anchor": any(anchor in unit for unit in units),
                "aligned_qasper_paragraphs": len(evidence),
                "full_paragraph_in_parsed_page": any(span in " ".join(units) for span in evidence),
                "full_paragraph_in_parse_unit": any(
                    span in unit for span in evidence for unit in units
                ),
                "fused_pool_size": len(ranked),
                "fused_evidence_ranks": candidates,
                "actual_channel_evidence": {
                    label: any(
                        match(entry["chunk"]) and entry[field] is not None for entry in ranked
                    )
                    for label, field in channels.items()
                },
                "rank_input_evidence": any(match(entry["chunk"]) for entry in rerank_pool),
                "dense_evidence_collection_ranks": index_positions(
                    [chunk for chunk, _ in vector], match
                ),
                "lexical_evidence_collection_ranks": index_positions(
                    [chunk for chunk, _ in lexical], match
                ),
            }
        )
        return ranked, tree_ms, recall_ms

    query_ms = []

    async def timed_search(engine, **kwargs):
        filename, page, section, question, anchor = next(cases)
        assert question == kwargs["query"]
        begin = perf_counter()
        baseline = await search(engine, **kwargs)
        baseline_ms = round((perf_counter() - begin) * 1000, 3)
        if reranker is None:
            query_ms.append(baseline_ms)
            return baseline

        hits = [hit.chunk for hit in baseline.hits]
        matched = index_positions(
            hits, lambda chunk: is_evidence(chunk, filename, page, normalize(anchor))
        )
        located = [rank for rank in matched if is_section(hits[rank - 1], section)]
        baseline_rows.append(
            {
                "document": filename,
                "page": page,
                "query": question,
                "evidence_rank": min(matched, default=0),
                "located_rank": min(located, default=0),
                "query_ms": baseline_ms,
            }
        )
        begin = perf_counter()
        with (
            patch.object(engine, "reranker", reranker),
            patch.object(engine, "rerank_candidates", args.rerank_candidates),
        ):
            result = await search(engine, **{**kwargs, "latency_mode": "accurate"})
        query_ms.append(round((perf_counter() - begin) * 1000, 3))
        assert all(hit.rerank_score is not None for hit in result.hits)
        return result

    with (
        patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False),
        patch.object(DoclingParser, "parse_file", record_parse),
        patch.object(TemporalRetrievalEngine, "_recall_and_fuse_collection", record_recall),
        patch.object(TemporalRetrievalEngine, "search", timed_search),
    ):
        rows = await run_arm(
            SimpleNamespace(pdfs=args.pdfs),
            fixture,
            embedder,
            form_layout=True,
            known_document=args.known_document,
        )
    if args.diagnose:
        for row, trace in zip(rows, traces, strict=True):
            assert (row["document"], row["query"]) == (trace["document"], trace["question"])
            row.update(trace)
    for index, row in enumerate(rows):
        row["query_ms"] = query_ms[index]
    for row, baseline in zip(rows, baseline_rows, strict=bool(reranker)):
        for field in ("evidence_in_index", "section_located"):
            baseline[field] = row[field]
    output = {
        "metrics": summarize(rows),
        "sha256": {
            name: hashlib.sha256((args.pdfs / name).read_bytes()).hexdigest()
            for name in fixture["documents"]
        },
        "cases": rows,
    }
    if reranker:
        output["baseline"] = {"metrics": summarize(baseline_rows), "cases": baseline_rows}
    args.output.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n")
    print(args.output, output["metrics"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("pdfs", "fixture", "model", "tokenizer", "output"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    parser.add_argument("--gold", type=Path)
    parser.add_argument("--known-document", action="store_true")
    parser.add_argument("--diagnose", action="store_true")
    parser.add_argument("--reranker-model", type=Path)
    parser.add_argument("--reranker-tokenizer", type=Path)
    parser.add_argument("--rerank-candidates", type=int, default=20)
    args = parser.parse_args()
    if bool(args.reranker_model) != bool(args.reranker_tokenizer):
        parser.error("provide both reranker files")
    if args.diagnose and args.reranker_model:
        parser.error("run the baseline diagnosis separately from the candidate comparison")
    if args.rerank_candidates < 1:
        parser.error("rerank candidate budget must be positive")
    asyncio.run(evaluate(args))
