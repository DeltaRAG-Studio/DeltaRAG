"""Run the actual DeltaRAG service in an isolated benchmark workspace."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing
from datetime import datetime
from itertools import zip_longest
from pathlib import Path

import httpx
from cryptography.fernet import Fernet
from exp5_corpus import Source
from exp5_meter import EMBED, LLM, RERANK, Meter, MeteredTransport
from exp5_pageindex import LiveCompletion

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord, DiffReceipt, RoutedSearchRequest, TocDiffNode
from deltarag.security import ENC_PREFIX

ARMS = {
    "flat_hybrid": ("corpus_hybrid", False),
    "deltarag_toc_hybrid": ("corpus_hybrid", True),
    "deltarag_routed_auto": ("auto", True),
    "deltarag_routed_blended": ("blended", True),
}
INTENT_ARM = "deltarag_intent_routing"
CANDIDATES = 8
TOP_K = 5
NATIVE_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1"
CHAT_ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1"
STOP = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "can", "did", "do", "does", "for", "from", "how", "in", "is", "it", "of", "on", "or", "that", "the", "their", "these", "they", "this", "to", "was", "what", "when", "where", "which", "who", "why", "with", "between", "document", "standard"]
)


def overlap(a: str, b: str) -> int:
    left, right = (set(re.findall(r"[a-z0-9]+", s.casefold())) - STOP for s in (a, b))
    return len(left & right)


def read_settings(path: Path) -> dict[str, str]:
    """Use the immutable runtime settings row; the key file is opened only for reading."""
    keyfile = path.parent / ".master.key"
    if not path.is_file() or not keyfile.is_file():
        raise FileNotFoundError("Settings DB or .master.key is absent")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        row = conn.execute(
            "SELECT value_json FROM system_settings WHERE key='runtime_config'"
        ).fetchone()
    if row is None:
        raise ValueError("No persisted runtime_config in settings DB")
    settings = json.loads(row[0])
    box = Fernet(keyfile.read_bytes().strip())
    required = {
        "embedding": ("dashscope", EMBED, NATIVE_ENDPOINT),
        "reranker": ("dashscope", RERANK, NATIVE_ENDPOINT),
        "llm": ("openai_compat", LLM, CHAT_ENDPOINT),
    }
    keys = {}
    for role, expected in required.items():
        obj = settings[role]
        actual = (obj.get("provider"), obj.get("model"), str(obj.get("base_url")).rstrip("/"))
        if actual != expected:
            raise ValueError(f"Persisted {role} must use {expected}")
        encrypted = (obj.get("api_key_enc") or "").strip()
        if not encrypted.startswith(ENC_PREFIX):
            raise ValueError(f"Missing encrypted {role} credential")
        keys[role] = box.decrypt(encrypted.removeprefix(ENC_PREFIX).encode()).decode()
        if not keys[role]:
            raise ValueError(f"Missing {role} credential")
    return keys


def client(meter: Meter) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=MeteredTransport(meter), timeout=90, trust_env=False)


async def open_service(
    root: Path, meter: Meter, settings: Path | None,
) -> tuple[DeltaRAGService, LiveCompletion | None]:
    cfg = DeltaRAGConfig()
    dims = 1024 if settings else 128
    cfg.storage.backend = "sqlite"
    cfg.storage.cache_backend = "memory"
    cfg.storage.sqlite_path = str(root / "index.sqlite")
    cfg.storage.cas_dir = str(root / "blobs")
    cfg.storage.default_embedding_dim = dims
    cfg.models.embedding.dimensions = dims
    cfg.models.embedding.batch_size = 4
    cfg.models.reranker.top_n_candidates = CANDIDATES
    cfg.models.llm.provider = "none"
    cfg.parser.ocr_fallback = "off"
    keys = read_settings(settings) if settings else {}
    for role, model in (("embedding", EMBED), ("reranker", RERANK)):
        entry = getattr(cfg.models, role)
        entry.provider = "dashscope" if settings else "mock"
        entry.model = model if settings else f"mock-{model}"
        entry.base_url = NATIVE_ENDPOINT
        entry.api_key = keys.get(role)
        entry.supports_vision = True
    svc = DeltaRAGService(cfg)
    completion = None
    try:
        if settings:
            for provider in (svc.embedder, svc.reranker):
                await provider._client.aclose()
                provider._client = client(meter)
            completion = LiveCompletion(client(meter), CHAT_ENDPOINT, keys["llm"], meter)
        await svc.start()
    except BaseException:
        await svc.stop()
        if completion:
            await completion.client.aclose()
        raise
    return svc, completion


async def ingest(svc: DeltaRAGService, collection: str, source: Source, meter: Meter) -> DiffReceipt:
    receipt = await svc.upsert_parsed(
        collection_name=collection, external_id=source.doc_id, title=source.title,
        parsed=source.parsed(), valid_from=source.valid_from,
    )
    meter.check()
    if receipt.summary.embed_status != "READY" or receipt.staged:
        raise RuntimeError(f"Unexpected ingest status for {source.identifier}: {receipt.summary}")
    return receipt


def _cite(chunk: ChunkRecord, origin: str) -> dict:
    return {
        "doc_id": chunk.external_id, "version": chunk.version, "page": chunk.page_num,
        "section": chunk.section_path, "chunk_id": chunk.chunk_id,
        "modality": chunk.modality, "origin": origin,
    }


def _unique(citations: Iterable[dict]) -> list[dict]:
    rows = []
    seen = set()
    for cite in citations:
        k = _citation_key(cite)
        if cite["page"] is not None and k not in seen:
            seen.add(k)
            rows.append(cite)
        if len(rows) == TOP_K:
            break
    return rows


def _citation_key(cite: dict) -> tuple:
    return tuple(cite[field] for field in ("doc_id", "version", "page", "section"))


def _fuse_citations(hybrid: list[dict], drilldown: list[dict]) -> list[dict]:
    candidates = {}
    scores = {}
    for channel in (hybrid, drilldown):
        for rank, cite in enumerate(_unique(channel), start=1):
            key = _citation_key(cite)
            candidates.setdefault(key, cite)
            scores[key] = scores.get(key, 0.0) + 1 / (60 + rank)
    ranked = sorted(candidates, key=scores.__getitem__, reverse=True)
    return [candidates[key] for key in ranked[:TOP_K]]


async def retrieve(
    svc: DeltaRAGService, collection: str, arm: str, question: str, meter: Meter, *,
    target: str | None = None, valid: datetime | None = None, known: datetime | None = None,
) -> tuple[list[dict], dict]:
    experimental = arm == INTENT_ARM
    mode, boost = ARMS["deltarag_routed_auto" if experimental else arm]
    request = RoutedSearchRequest(
        query=question, external_id=target, route_mode=mode, tree_boost_enabled=boost,
        intent_routing=experimental,
        historical_tree_boost=boost, top_k=TOP_K, max_drilldown_sections=TOP_K,
        max_section_chunks=CANDIDATES, at_time=valid, at_tx_time=known,
        temporal_mode="point_in_time" if valid is not None or known is not None else "latest",
    )
    result = await svc.routed_search(collection_name=collection, request=request)
    meter.check()
    search = result.search
    statuses = [d.code for d in search.degradations] if search else []
    failures = {
        "query_embedding_failed", "query_embedding_dimension_mismatch", "rerank_failed",
        "visual_vectors_pending", "visual_vectors_failed", "text_vectors_pending", "text_vectors_failed",
    }
    if failures.intersection(statuses):
        raise RuntimeError(f"DeltaRAG provider/index degradation in {arm}: {statuses}")
    hybrid = [_cite(hit.chunk, "hybrid") for hit in search.hits] if search else []
    branches = [
        [
            _cite(chunk, "drilldown") for chunk in sorted(
                section.chunks, key=lambda ch: -overlap(question, ch.text_content),
            )
        ]
        for section in result.drilldown
    ]
    # Round-robin across branches prevents an entire top five from coming from the first branch.
    drill = _unique(c for group in zip_longest(*branches) for c in group if c is not None)
    intent = result.routing_signals.get("query_intent")
    combined = (
        _fuse_citations(hybrid, drill) if intent == "mixed"
        else _unique(c for group in zip_longest(hybrid, drill) for c in group if c is not None)
    )
    return combined, {
        "route": result.selected_mode, "routing_reason": result.routing_reason,
        **({"query_intent": intent} if experimental else {}),
        "degradations": statuses, "engine_latency_ms": result.latency_ms,
    }


def _diff_nodes(roots: list[TocDiffNode]) -> Iterator[TocDiffNode]:
    for node in roots:
        yield node
        yield from _diff_nodes(node.children)


def _side(cites: list[dict], doc: str, version: int, page: int, path: str) -> dict:
    for candidate in cites:
        if candidate["section"] == path or candidate["section"].startswith(path + " > "):
            return {"doc_id": doc, "version": version, "section": path, "page": candidate["page"]}
    return {"doc_id": doc, "version": version, "section": path, "page": page}


def changes_from_toc(
    roots: list[TocDiffNode], question: str, doc: str, old: list[dict], new: list[dict],
) -> list[dict]:
    candidates = []
    for node in _diff_nodes(roots):
        if node.renamed_from:
            kind = "renamed"
        elif node.status in {"added", "removed"}:
            kind = node.status
        elif node.page_a is not None and node.page_b is not None and node.page_a != node.page_b:
            kind = "moved"
        else:
            continue
        path = node.section_path
        before = _side(old, doc, 1, node.page_a, node.renamed_from or path) if node.page_a else None
        after = _side(new, doc, 2, node.page_b, path) if node.page_b else None
        if kind == "moved" and before["page"] == after["page"]:
            before["page"], after["page"] = node.page_a, node.page_b
        ranked = sum(
            (TOP_K + 1 - i) for cites in (old, new)
            for i, cite in enumerate(cites, 1) if cite["section"] == path
        )
        lexical = overlap(question, node.title)
        if ranked or lexical:
            candidates.append((ranked + 2 * lexical, {"kind": kind, "before": before, "after": after}))
    return [value for _, value in sorted(candidates, key=lambda item: -item[0])[:1]]


async def retrieve_section_changes(
    svc: DeltaRAGService, collection: str, question: str, target: str,
) -> tuple[list[dict], dict]:
    result = await svc.routed_search(collection_name=collection, request=RoutedSearchRequest(
        query=question, external_id=target, version_a=1, version_b=2, top_k=TOP_K,
    ))
    changes = result.section_changes
    if result.selected_mode != "tree_diff" or changes is None:
        raise RuntimeError("Expected the Lab Merkle change route")

    def side(version: int, page: int | None, section: str) -> dict | None:
        if page is None:
            return None
        return {"doc_id": target, "version": version, "page": page, "section": section}

    # Keep the five-slot citation budget and evaluate with the original physical-page scorer.
    predictions = [
        {
            "kind": change.change_type,
            "before": side(changes.version_a, change.page_a, change.previous_section_path or change.section_path),
            "after": side(changes.version_b, change.page_b, change.section_path),
        }
        for change in changes.changes
    ]
    return predictions, {"route": result.selected_mode, "total_changes": changes.total_changes}
