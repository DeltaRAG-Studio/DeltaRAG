"""Run the Exp 9 representation arms on real embeddings and score them against three gold sets.

Arms (one embedding model, one query budget, no reranker):

A  content only                        — hardest to invalidate, blind to scope changes
B  section path concatenated with text — fullest context, invalidates on any path edit
C  late chunking                       — section-level token pooling, invalidation unit = section
D  content and context embedded separately, fused at query time
E  D plus one-hop structural expansion at query time

Two things are measured, deliberately apart:

1. Retrieval quality on an unmodified corpus, with a paired non-inferiority test of D against B.
   The margin is pre-registered (5 points of page Recall@4) and the interval is a paired
   bootstrap over queries, not a comparison of two means.
2. What each arm invalidates under eight controlled revisions, scored against representation
   change, semantic change and citation change as three different gold sets, plus the retrieval
   loss that comes from reusing a vector the arm believed was current.

Expected dependencies of the arms are declared per component, which is what makes partial reuse
expressible: D can keep a content vector while refreshing only its context vector, and C has to
redraw a whole section when one of its chunks changes.

Corpus cache: `exp9_corpus.py`. Mutations: `exp9_mutations.py`.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import time
from dataclasses import dataclass
from hashlib import blake2b
from pathlib import Path

import exp9_corpus
import exp9_mutations
import numpy as np
from exp9_encoder import Encoder, load_encoder

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
OUT = ROOT / "benchmarks/evidence/exp9-decoupling-2026-12-12"

# What each arm's cache entry is computed from. `text` drives a content vector, `section_path` a
# context vector, `section_text` a shared section encoding (late chunking).
ARM_COMPONENTS = {
    "A": ("text",),
    "B": ("path_text",),
    "C": ("section_text",),
    "D": ("text", "section_path"),
    "E": ("text", "section_path"),
}
CONTEXT_ARMS = {"D", "E"}
EXPANSION_ARMS = {"E"}
# Pre-registered before any run: D may lose at most 5 points of page Recall@4 against B.
NON_INFERIORITY_MARGIN = 0.05
FUSION_WEIGHT = 0.5
# Post-hoc only: the registered claim is the single value above. The sweep exists to say whether a
# failed non-inferiority test reflects the representation or just the weight that was registered.
FUSION_SWEEP = (0.25, 0.5, 0.75, 1.0, 1.5)
TOP_K = 4
ARM_LABELS = ("A", "B", "C", "D", "E")


def _hash(value: str) -> str:
    return blake2b(value.encode(), digest_size=16).hexdigest()


def _leaf(path: str) -> str:
    return path.split(">")[-1].strip() if path else ""


def section_texts(chunks: list[dict]) -> dict[str, str]:
    grouped: dict[str, list[str]] = {}
    for chunk in chunks:
        grouped.setdefault(chunk["section_path"], []).append(chunk["text"])
    return {path: "\n".join(rows) for path, rows in grouped.items()}


def content_key(chunk: dict) -> str:
    return _hash(chunk["text"])


def context_key(chunk: dict) -> str:
    return _hash(chunk["section_path"])


def section_key(chunk: dict, sections: dict[str, str]) -> str:
    return _hash(f"{chunk['section_path']}\x1f{sections.get(chunk['section_path'], '')}")


def path_text_key(chunk: dict) -> str:
    return _hash(f"{chunk['section_path']}\x1f{chunk['text']}")


def component_keys(chunks: list[dict], arm: str, sections: dict[str, str]) -> dict[str, list[str]]:
    builders = {"text": content_key, "section_path": context_key,
                "path_text": path_text_key}
    if arm == "C":
        return {"section_text": [section_key(chunk, sections) for chunk in chunks]}
    return {name: [builders[name](chunk) for chunk in chunks]
            for name in ARM_COMPONENTS[arm]}


def arm_input(chunk: dict, arm: str, sections: dict[str, str]) -> str:
    if arm == "A":
        return chunk["text"]
    if arm == "B":
        return f"{chunk['section_path']}\n{chunk['text']}"
    if arm == "C":
        return sections[chunk["section_path"]]
    return chunk["text"]


def context_input(chunk: dict, title: str) -> str:
    return f"{title} > {chunk['section_path']}"


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = q * (len(ordered) - 1)
    low, high = math.floor(position), math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def page_recall(ranked_pages: list[int], relevant: set[int], k: int = TOP_K) -> float:
    if not relevant:
        return 0.0
    top = [page for page in ranked_pages[:k] if page is not None]
    return len(set(top) & relevant) / len(relevant)


def chunk_recall(scores: np.ndarray, chunks: list[dict], relevant: set[str],
                 k: int = TOP_K) -> float:
    """Top-k over chunks rather than pages, so query-time expansion is visible at all."""
    if not relevant:
        return 0.0
    top = [chunks[int(index)]["key"] for index in np.argsort(-scores, kind="stable")[:k]]
    return len(set(top) & relevant) / len(relevant)


def rank_pages(scores: np.ndarray, chunks: list[dict]) -> list[int]:
    pages: list[int] = []
    for index in np.argsort(-scores, kind="stable"):
        page = chunks[int(index)]["page"]
        if page is not None and page not in pages:
            pages.append(page)
    return pages


@dataclass
class ArmIndex:
    """Vectors plus the component keys that decide whether each row may be reused."""

    arm: str
    content: np.ndarray
    context: np.ndarray | None
    keys: dict[str, list[str]]
    chunks: list[dict]
    vectors: int = 0

    def scores(self, query: np.ndarray) -> np.ndarray:
        """Content similarity, plus context similarity on a comparable scale.

        Raw cosine sums would silently weight by vector scale: a passage's body text sits around
        0.5-0.7 against a query while a section path sits near 0.3, so adding them at w=0.5
        suppresses exactly the signal the arm exists to add. Each component is therefore
        standardised over the candidate set before weighting, which is what makes w mean what the
        design note says it means.
        """
        base = self.content @ query
        if self.context is None:
            return base
        context = self.context @ query
        base = (base - base.mean()) / (base.std() + 1e-6)
        context = (context - context.mean()) / (context.std() + 1e-6)
        return base + FUSION_WEIGHT * context

    def arm_key(self, position: int) -> tuple[str, ...]:
        if self.arm == "C":
            return (self.keys["section_text"][position],)
        if self.arm in CONTEXT_ARMS:
            return (self.keys["text"][position], self.keys["section_path"][position])
        return tuple(self.keys[name][position] for name in ARM_COMPONENTS[self.arm])


def build_index(chunks: list[dict], arm: str, encoder: Encoder, title: str,
                content: np.ndarray | None = None) -> tuple[ArmIndex, dict]:
    sections = section_texts(chunks)
    started = time.perf_counter()
    context = None
    if content is not None:
        # D's content vectors are A's: same texts, same model. Re-embedding them would double the
        # run time without changing a single number.
        vectors = 0
    elif arm == "C":
        content, vectors = _late_chunk_vectors(chunks, encoder)
    else:
        content = encoder.encode([arm_input(chunk, arm, sections) for chunk in chunks])
        vectors = len(chunks)
    if arm in CONTEXT_ARMS:
        context = encoder.encode([context_input(chunk, title) for chunk in chunks])
        vectors += len(chunks)
    elapsed = time.perf_counter() - started
    index = ArmIndex(arm, content, context, component_keys(chunks, arm, sections), chunks,
                     vectors=vectors)
    stats = {
        "index_seconds": round(elapsed, 2),
        "vectors_embedded": int(vectors),
        "dimensions": int(content.shape[1]),
        "bytes": int(content.nbytes + (context.nbytes if context is not None else 0)),
        "late_truncated_sections": int(getattr(_late_chunk_vectors, "truncated", 0)),
    }
    return index, stats


def late_windows(chunks: list[dict], rows: list[int], encoder: Encoder,
                 budget: int = 1400) -> list[list[int]]:
    """Group consecutive chunks into windows that fit one encoding pass.

    Late chunking is supposed to give a chunk the context of its *neighbourhood*, so a window
    that covers the neighbourhood is the right unit. Truncating a whole section instead drops
    every chunk past the token limit into a section-wide average, which is what a naive
    implementation silently does on long documents.
    """
    windows: list[list[int]] = []
    current: list[int] = []
    used = 0
    for position in rows:
        length = len(encoder.tokenizer(chunks[position]["text"], truncation=False)["input_ids"])
        if current and used + length > budget:
            windows.append(current)
            current, used = [], 0
        current.append(position)
        used += length
    if current:
        windows.append(current)
    return windows


def late_pool(chunks: list[dict], rows: list[int], encoder: Encoder) -> tuple[np.ndarray, int]:
    """One vector per chunk, pooled from token states inside its own window."""
    vectors = np.zeros((len(rows), encoder.model.config.hidden_size), dtype=np.float32)
    truncated = 0
    for window in late_windows(chunks, rows, encoder):
        text = "\n".join(chunks[position]["text"] for position in window)
        if encoder.would_truncate(text):
            truncated += 1
        spans, cursor = [], 0
        for position in window:
            needle = chunks[position]["text"]
            found = text.find(needle, cursor)
            if found < 0:
                found = text.find(needle)
            if found < 0:
                spans.append((0, len(text)))
            else:
                spans.append((found, found + len(needle)))
                cursor = found + len(needle)
        start = rows.index(window[0])
        vectors[start:start + len(window)] = encoder.encode_with_spans(text, spans)
    return vectors, truncated


def _late_chunk_vectors(chunks: list[dict], encoder: Encoder) -> tuple[np.ndarray, int]:
    positions: dict[str, list[int]] = {}
    for position, chunk in enumerate(chunks):
        positions.setdefault(chunk["section_path"], []).append(position)
    vectors = np.zeros((len(chunks), encoder.model.config.hidden_size), dtype=np.float32)
    sections_encoded = 0
    truncated = 0
    for rows in positions.values():
        block, hits = late_pool(chunks, rows, encoder)
        vectors[rows] = block
        sections_encoded += len(late_windows(chunks, rows, encoder))
        truncated += hits
    _late_chunk_vectors.truncated = truncated
    return vectors, sections_encoded


def build_queries(chunks: list[dict], limit: int, seed: int) -> dict:
    """Two query families, reported separately because they bias different arms."""
    rng = np.random.default_rng(seed)
    grouped: dict[str, list[dict]] = {}
    for chunk in chunks:
        grouped.setdefault(chunk["section_path"], []).append(chunk)
    structural = []
    for path, rows in grouped.items():
        leaf = _leaf(path)
        if len(rows) < 2 or len(leaf) < 8:
            continue
        structural.append({
            "id": f"s{len(structural):04d}", "kind": "structural", "query": leaf,
            "relevant": sorted({row["page"] for row in rows if row["page"]}),
            "relevant_chunks": [row["key"] for row in rows],
            "section": path,
        })
    if len(structural) > limit:
        keep = rng.choice(len(structural), size=limit, replace=False)
        structural = [structural[int(index)] for index in sorted(keep)]
    sentence_split = re.compile(r"(?<=[.!?])\s+")
    content = []
    for chunk in chunks:
        if chunk["chars"] < 160:
            continue
        sentences = [part for part in sentence_split.split(chunk["text"])
                     if 40 <= len(part) <= 240]
        if not sentences:
            continue
        pick = max(sentences, key=lambda part: (bool(re.search(r"\d", part)), len(part)))
        content.append({
            "id": f"c{len(content):04d}", "kind": "content", "query": pick.strip(),
            "relevant": [chunk["page"]] if chunk["page"] else [],
            "relevant_chunks": [chunk["key"]], "section": chunk["section_path"],
        })
    if len(content) > limit:
        keep = rng.choice(len(content), size=limit, replace=False)
        content = [content[int(index)] for index in sorted(keep)]
    return {"structural": structural, "content": content}


def evaluate(index: ArmIndex, queries: list[dict],
             weight: float = FUSION_WEIGHT) -> dict:
    if not queries:
        return {"n": 0, "recall_at_4": None, "per_query": []}
    queries_matrix = np.stack([query["vectors"][index.arm] for query in queries])
    if index.context is None:
        scores = queries_matrix @ index.content.T
    else:
        content = queries_matrix @ index.content.T
        context = queries_matrix @ index.context.T
        content = (content - content.mean(axis=1, keepdims=True)) / (
            content.std(axis=1, keepdims=True) + 1e-6)
        context = (context - context.mean(axis=1, keepdims=True)) / (
            context.std(axis=1, keepdims=True) + 1e-6)
        scores = content + weight * context
    if index.arm in EXPANSION_ARMS:
        scores = expand(scores, index.chunks)
    per_query = [page_recall(rank_pages(row, index.chunks), set(query["relevant"]))
                 for query, row in zip(queries, scores, strict=True)]
    per_query_chunks = [chunk_recall(row, index.chunks, set(query.get("relevant_chunks", [])))
                        for query, row in zip(queries, scores, strict=True)]
    return {"n": len(queries), "recall_at_4": float(np.mean(per_query)),
            "chunk_recall_at_4": float(np.mean(per_query_chunks)),
            "per_query": [float(value) for value in per_query]}


def expand(scores: np.ndarray, chunks: list[dict]) -> np.ndarray:
    """One-hop expansion over a batch of queries, one row at a time."""
    if scores.ndim == 1:
        return _expand_row(scores, chunks)
    return np.stack([_expand_row(row, chunks) for row in scores])


def section_lookup(by_section: dict[str, list[int]]) -> dict[str, str]:
    """Map both a section's full leaf title and its leading number to the section path.

    Cross-references are written as "see section 5.2", so ``XREF`` captures ``5.2`` while the leaf
    title is ``5.2 Access control``. Keying only on the full title meant the dependency hop never
    resolved a single target and arm E was byte-identical to D in the recorded run.
    """
    lookup: dict[str, str] = {}
    for path in by_section:
        leaf = _leaf(path)
        if not leaf:
            continue
        lookup[leaf] = path
        label = leaf.split(" ")[0].strip(".")
        if label and label != leaf:
            lookup.setdefault(label, path)
    return lookup


def _expand_row(scores: np.ndarray, chunks: list[dict]) -> np.ndarray:
    """Add decayed support from neighbours instead of capping at a fraction of a score.

    An earlier version used ``max(neighbour, 0.3 * seed)``, which on standardised fused scores is
    almost always below the neighbour's own value, so the arm silently did nothing. Support is
    therefore accumulated: a neighbour inherits part of a strong seed's score, which is what makes
    a dependency query able to surface the section a passage points at.
    """
    order = np.argsort(-scores, kind="stable")[:20]
    by_section: dict[str, list[int]] = {}
    for position, chunk in enumerate(chunks):
        by_section.setdefault(chunk["section_path"], []).append(position)
    titles = section_lookup(by_section)
    support = np.zeros_like(scores)
    for position in order:
        seed = float(scores[position])
        if seed <= 0:
            continue
        chunk = chunks[int(position)]
        for neighbour in by_section.get(chunk["section_path"], []):
            if neighbour != position:
                support[neighbour] = max(support[neighbour], 0.3 * seed)
        for match in exp9_mutations.XREF.finditer(chunk["text"]):
            target = titles.get(match.group(1))
            if target:
                for neighbour in by_section.get(target, []):
                    support[neighbour] = max(support[neighbour], 0.5 * seed)
    return scores + support


def paired_bootstrap(differences: list[float], draws: int, seed: int) -> dict:
    array = np.asarray(differences, dtype=float)
    if array.size == 0:
        return {"n": 0}
    rng = np.random.default_rng(seed)
    means = np.array([rng.choice(array, size=array.size, replace=True).mean()
                      for _ in range(draws)])
    low, high = np.percentile(means, [2.5, 97.5])
    return {"n": int(array.size), "mean_delta": round(float(array.mean()), 4),
            "ci95": [round(float(low), 4), round(float(high), 4)],
            "non_inferior": bool(low > -NON_INFERIORITY_MARGIN),
            "margin": NON_INFERIORITY_MARGIN}


def reuse(base: ArmIndex, target: ArmIndex) -> tuple[ArmIndex, dict]:
    """Build the index a cache would serve: keep a row only where its own key still matches."""
    lookup: dict[str, dict[str, int]] = {}
    for name, values in base.keys.items():
        lookup[name] = {value: position for position, value in enumerate(values)}
    content = target.content.copy()
    context = None if target.context is None else target.context.copy()
    stats = {"content_reused": 0, "content_recomputed": 0,
             "context_reused": 0, "context_recomputed": 0, "section_recomputed": 0}
    changed_sections: set[str] = set()
    for position in range(len(target.chunks)):
        if target.arm == "C":
            source = lookup["section_text"].get(target.keys["section_text"][position])
            if source is not None:
                content[position] = base.content[source]
                stats["content_reused"] += 1
            else:
                stats["content_recomputed"] += 1
                changed_sections.add(target.chunks[position]["section_path"])
            continue
        if target.arm == "B":
            source = lookup["path_text"].get(target.keys["path_text"][position])
            if source is not None:
                content[position] = base.content[source]
                stats["content_reused"] += 1
            else:
                stats["content_recomputed"] += 1
            continue
        text_source = lookup["text"].get(target.keys["text"][position])
        if text_source is not None:
            content[position] = base.content[text_source]
            stats["content_reused"] += 1
        else:
            stats["content_recomputed"] += 1
        if context is not None:
            path_source = lookup["section_path"].get(target.keys["section_path"][position])
            if path_source is not None:
                context[position] = base.context[path_source]
                stats["context_reused"] += 1
            else:
                stats["context_recomputed"] += 1
    stats["section_recomputed"] = len(changed_sections)
    reused = ArmIndex(target.arm, content, context, target.keys, target.chunks,
                      vectors=stats["content_recomputed"] + stats["context_recomputed"])
    return reused, stats


def maintain(base: ArmIndex, chunks: list[dict], arm: str, encoder: Encoder,
             title: str) -> tuple[ArmIndex, dict]:
    """Rebuild an arm's index by embedding only what its own inputs changed.

    Embeddings are deterministic, so this produces exactly the index a from-scratch rebuild would,
    at the cost a correct incremental system actually pays. That is what makes the mutation
    comparison affordable: the interesting difference between arms is how many vectors they must
    redraw for the same semantic revision, not whether they redraw at all.
    """
    sections = section_texts(chunks)
    keys = component_keys(chunks, arm, sections)
    total = len(chunks)
    dimension = base.content.shape[1]
    content = np.zeros((total, dimension), dtype=np.float32)
    context = None if arm not in CONTEXT_ARMS else np.zeros((total, dimension), dtype=np.float32)
    base_text = {value: position for position, value in enumerate(base.keys.get("text", []))}
    base_path = {value: position for position, value in enumerate(base.keys.get("section_path", []))}
    base_path_text = {value: position
                      for position, value in enumerate(base.keys.get("path_text", []))}
    base_section = {value: position
                    for position, value in enumerate(base.keys.get("section_text", []))}
    stats = {"content_reused": 0, "content_recomputed": 0,
             "context_reused": 0, "context_recomputed": 0, "section_recomputed": 0}
    if arm == "C":
        by_section: dict[str, list[int]] = {}
        for position, chunk in enumerate(chunks):
            by_section.setdefault(chunk["section_path"], []).append(position)
        for rows in by_section.values():
            source = base_section.get(keys["section_text"][rows[0]])
            if source is not None:
                for position in rows:
                    content[position] = base.content[source]
                stats["content_reused"] += len(rows)
            else:
                block, _ = late_pool(chunks, rows, encoder)
                content[rows] = block
                stats["content_recomputed"] += len(rows)
                stats["section_recomputed"] += 1
        return ArmIndex(arm, content, context, keys, chunks,
                        vectors=stats["content_recomputed"]), stats
    if arm == "B":
        pending = []
        for position in range(total):
            source = base_path_text.get(keys["path_text"][position])
            if source is not None:
                content[position] = base.content[source]
                stats["content_reused"] += 1
            else:
                pending.append(position)
        if pending:
            fresh = encoder.encode([f"{chunks[position]['section_path']}\n{chunks[position]['text']}"
                                    for position in pending])
            content[pending] = fresh
            stats["content_recomputed"] += len(pending)
        return ArmIndex(arm, content, None, keys, chunks,
                        vectors=stats["content_recomputed"]), stats
    pending = []
    for position in range(total):
        source = base_text.get(keys["text"][position])
        if source is not None:
            content[position] = base.content[source]
            stats["content_reused"] += 1
        else:
            pending.append(position)
    if pending:
        content[pending] = encoder.encode([chunks[position]["text"] for position in pending])
        stats["content_recomputed"] += len(pending)
    if context is not None:
        pending_context = []
        for position in range(total):
            source = base_path.get(keys["section_path"][position])
            if source is not None:
                context[position] = base.context[source]
                stats["context_reused"] += 1
            else:
                pending_context.append(position)
        if pending_context:
            context[pending_context] = encoder.encode(
                [context_input(chunks[position], title) for position in pending_context])
            stats["context_recomputed"] += len(pending_context)
    return ArmIndex(arm, content, context, keys, chunks,
                    vectors=stats["content_recomputed"] + stats["context_recomputed"]), stats


def mutation_outcome(chunks: list[dict], mutation, arm: str, base: ArmIndex,
                     encoder: Encoder, title: str, queries: list[dict],
                     baseline: dict | None) -> dict:
    maintained, stats = maintain(base, mutation.chunks, arm, encoder, title)
    semantic = mutation.gold_semantic
    touched = {chunk["key"] for chunk in mutation.chunks
               if not _untouched(chunk, base, arm)}
    quality = evaluate(maintained, queries)
    delta = None
    if baseline and quality.get("n") and baseline.get("n"):
        deltas = [value - reference for value, reference
                  in zip(quality["per_query"], baseline["per_query"], strict=True)]
        delta = {"mean_delta": round(float(np.mean(deltas)), 4), "n": len(deltas)}
    return {
        "kind": mutation.kind,
        "semantic_gold": len(semantic),
        "representation_gold": len(mutation.gold_representation.get(arm, set())),
        "content_recomputed": stats["content_recomputed"],
        "context_recomputed": stats["context_recomputed"],
        "vectors_recomputed": stats["content_recomputed"] + stats["context_recomputed"],
        "sections_recomputed": stats["section_recomputed"],
        "semantic_recall": (round(len(semantic & touched) / len(semantic), 4)
                            if semantic else None),
        "stale_reuse": len(semantic - touched),
        "amplification": (round(len(touched) / len(semantic), 3) if semantic else None),
        "recall_at_4": quality.get("recall_at_4"),
        "delta_vs_b_rebuild": delta,
        "queries": quality.get("n", 0),
        "_per_query": quality.get("per_query"),
    }


def _untouched(chunk: dict, base: ArmIndex, arm: str) -> bool:
    """True when this chunk's arm inputs are byte-identical to an entry in the base index."""
    keys = component_keys([chunk], arm, section_texts([chunk]))
    for name, values in keys.items():
        if values[0] not in set(base.keys.get(name, [])):
            return False
    return True


def fusion_sweep(index: ArmIndex, queries: list[dict], baseline: dict,
                 weights: tuple[float, ...] = FUSION_SWEEP) -> list[dict]:
    """Re-score the separated arm at other fusion weights, without re-embedding anything.

    Reported apart from the registered H1 test: a weight picked after seeing the recall curve is a
    different claim from the one that was fixed before the run, and the write-up says so.
    """
    structural_ids = {query["id"] for query in queries if query.get("kind") == "structural"}
    rows = []
    for weight in weights:
        measured = evaluate(index, queries, weight=weight)
        deltas = [float(a) - float(b) for a, b in
                  zip(measured["per_query"], baseline["per_query"], strict=True)]
        stats = paired_bootstrap(deltas, draws=2000, seed=20261212)
        structural = [value for query, value in zip(queries, measured["per_query"], strict=True)
                      if query["id"] in structural_ids]
        content = [value for query, value in zip(queries, measured["per_query"], strict=True)
                   if query["id"] not in structural_ids]
        rows.append({
            "weight": weight,
            "recall_at_4": round(float(measured["recall_at_4"]), 4),
            "structural": round(float(np.mean(structural)), 4) if structural else None,
            "content": round(float(np.mean(content)), 4) if content else None,
            "mean_delta_vs_b": stats["mean_delta"],
            "ci95": stats["ci95"],
            "non_inferior": stats["non_inferior"],
        })
    return rows


def run_family(family: str, encoder: Encoder, limit: int, seed: int,
               mutations_on: bool) -> dict:
    manifest = json.loads((exp9_corpus.OUT / "manifest.json").read_text())
    meta = next(item for item in manifest["families"] if item["family"] == family)
    chunks = exp9_corpus.load(family, 1)
    for position, chunk in enumerate(chunks):
        chunk["key"] = f"{position:06d}:{(chunk.get('exact_hash') or '')[:12]}"
    queries = build_queries(chunks, limit=limit, seed=seed)
    all_queries = queries["structural"] + queries["content"]
    indexes: dict[str, ArmIndex] = {}
    stats: dict[str, dict] = {}
    for arm in ARM_LABELS:
        if arm == "E":
            indexes[arm] = ArmIndex("E", indexes["D"].content, indexes["D"].context,
                                    indexes["D"].keys, chunks, vectors=0)
            stats[arm] = {"index_seconds": 0.0, "vectors_embedded": 0,
                          "dimensions": int(indexes["D"].content.shape[1]),
                          "bytes": int(indexes["D"].content.nbytes
                                       + indexes["D"].context.nbytes),
                          "note": "shares D's vectors; adds query-time expansion only"}
            continue
        shared = indexes["A"].content if arm == "D" else None
        indexes[arm], stats[arm] = build_index(chunks, arm, encoder, meta["title"], shared)
        print(f"    [{family}] arm {arm} indexed {len(chunks)} chunks, "
              f"{stats[arm]['vectors_embedded']} vectors in {stats[arm]['index_seconds']}s",
              flush=True)
    query_texts = [query["query"] for query in all_queries]
    shared_queries = encoder.encode(query_texts, batch_size=16)
    late_queries = encoder.encode_mean(query_texts, batch_size=16)
    for position, query in enumerate(all_queries):
        query["vectors"] = {arm: (late_queries[position] if arm == "C"
                                  else shared_queries[position]) for arm in indexes}
    quality = {}
    for arm in ARM_LABELS:
        started = time.perf_counter()
        measured = evaluate(indexes[arm], all_queries)
        quality[arm] = {**measured,
                        "query_ms": round((time.perf_counter() - started)
                                          / max(1, len(all_queries)) * 1000.0, 3)}
    structural_ids = {query["id"] for query in queries["structural"]}
    by_kind = {}
    for arm in ARM_LABELS:
        structural = [value for query, value in zip(all_queries, quality[arm]["per_query"],
                                                   strict=True) if query["id"] in structural_ids]
        content = [value for query, value in zip(all_queries, quality[arm]["per_query"],
                                                 strict=True) if query["id"] not in structural_ids]
        by_kind[arm] = {"structural": round(float(np.mean(structural)), 4) if structural else None,
                        "content": round(float(np.mean(content)), 4) if content else None}
    deltas = [float(d) - float(b) for d, b in
              zip(quality["D"]["per_query"], quality["B"]["per_query"], strict=True)]
    non_inferiority = paired_bootstrap(deltas, draws=4000, seed=seed)
    sweep = fusion_sweep(indexes["D"], all_queries, quality["B"])
    print(f"    [{family}] fusion sweep " + " ".join(
        f"w={row['weight']}:{row['recall_at_4']:.4f}" for row in sweep), flush=True)
    mutations = []
    if mutations_on:
        for mutation in exp9_mutations.apply_all(chunks, ARM_COMPONENTS, seed):
            if not mutation.chunks:
                mutations.append({"kind": mutation.kind, "skipped": mutation.notes.get("skipped")})
                continue
            per_arm: dict[str, dict] = {}
            baseline = None
            for arm in ("B", "A", "C", "D", "E"):
                row = mutation_outcome(chunks, mutation, arm, indexes[arm], encoder,
                                       meta["title"], all_queries, baseline)
                if arm == "B":
                    baseline = {"n": row["queries"],
                                "per_query": row.pop("_per_query")}
                else:
                    row.pop("_per_query", None)
                per_arm[arm] = row
            mutations.append({**mutation.as_dict(), "per_arm": per_arm,
                              "purpose": exp9_mutations.PURPOSE[mutation.kind]})
            print(f"    [{family}] mutation {mutation.kind:<17} "
                  f"semantic={len(mutation.gold_semantic):>4} vectors A/B/D="
                  f"{per_arm['A']['vectors_recomputed']}/{per_arm['B']['vectors_recomputed']}"
                  f"/{per_arm['D']['vectors_recomputed']} "
                  f"recall B/D={per_arm['B']['recall_at_4']}/{per_arm['D']['recall_at_4']}",
                  flush=True)
    return {
        "family": family,
        "title": meta["title"],
        "chunks": len(chunks),
        "pages": meta["editions"][1]["physical_pages"],
        "queries": {"structural": len(queries["structural"]), "content": len(queries["content"])},
        "arms": stats,
        "quality": {arm: {"recall_at_4": row["recall_at_4"],
                          "chunk_recall_at_4": row["chunk_recall_at_4"],
                          "n": row["n"], "query_ms": row["query_ms"]}
                    for arm, row in quality.items()},
        "quality_by_kind": by_kind,
        "h1_non_inferiority": {"comparison": "D minus B (paired page Recall@4)",
                               **non_inferiority},
        "fusion_sweep": sweep,
        "mutations": mutations,
    }


def summarise(families: list[dict], encoder_meta: dict) -> dict:
    pooled = {}
    for arm in ARM_LABELS:
        weighted = sum(family["quality"][arm]["recall_at_4"] * family["quality"][arm]["n"]
                       for family in families if family["quality"][arm]["n"])
        count = sum(family["quality"][arm]["n"] for family in families)
        structural = [family["quality_by_kind"][arm]["structural"] for family in families
                      if family["quality_by_kind"][arm]["structural"] is not None]
        content = [family["quality_by_kind"][arm]["content"] for family in families
                   if family["quality_by_kind"][arm]["content"] is not None]
        pooled[arm] = {
            "recall_at_4": round(weighted / count, 4) if count else None,
            "chunk_recall_at_4": round(sum(family["quality"][arm]["chunk_recall_at_4"]
                                          * family["quality"][arm]["n"]
                                          for family in families
                                          if family["quality"][arm]["n"]) / count, 4)
            if count else None,
            "mean_structural": round(float(np.mean(structural)), 4) if structural else None,
            "mean_content": round(float(np.mean(content)), 4) if content else None,
            "queries": count,
        }
    collected: dict[str, dict] = {}
    for family in families:
        for record in family["mutations"]:
            if "per_arm" not in record:
                continue
            entry = collected.setdefault(record["kind"], {"purpose": record["purpose"],
                                                           "per_arm": {arm: [] for arm in ARM_LABELS}})
            for arm, row in record["per_arm"].items():
                entry["per_arm"][arm].append(row)
    mutation_summary = {}
    for kind, entry in collected.items():
        per_arm = {}
        for arm, rows in entry["per_arm"].items():
            semantic = [row["semantic_recall"] for row in rows
                        if row["semantic_recall"] is not None]
            deltas = [row["delta_vs_b_rebuild"]["mean_delta"] for row in rows
                      if row["delta_vs_b_rebuild"]]
            amplification = [row["amplification"] for row in rows
                             if row["amplification"] is not None]
            per_arm[arm] = {
                "semantic_recall": round(float(np.mean(semantic)), 4) if semantic else None,
                "stale_reuse_total": int(sum(row["stale_reuse"] for row in rows)),
                "vectors_recomputed_total": int(sum(row["vectors_recomputed"] for row in rows)),
                "content_recomputed_total": int(sum(row["content_recomputed"] for row in rows)),
                "context_recomputed_total": int(sum(row["context_recomputed"] for row in rows)),
                "mean_delta_vs_b": round(float(np.mean(deltas)), 4) if deltas else None,
                "amplification": round(float(np.mean(amplification)), 3) if amplification else None,
            }
        mutation_summary[kind] = {"purpose": entry["purpose"], "per_arm": per_arm}
    return {
        "schema_version": 1,
        "experiment": "exp9-decoupling",
        "status": "draft_only",
        "formal_truth": False,
        "embedding": encoder_meta,
        "arms": {
            "A": "content only",
            "B": "section path concatenated with text",
            "C": "late chunking (section token pooling)",
            "D": "content and context embedded separately, fused at query time",
            "E": "D plus one-hop structural expansion",
        },
        "fusion_weight": FUSION_WEIGHT,
        "non_inferiority_margin": NON_INFERIORITY_MARGIN,
        "retrieval": pooled,
        "non_inferiority": {family["family"]: family["h1_non_inferiority"]
                            for family in families},
        "fusion_sweep": _pool_sweep(families),
        "mutations": mutation_summary,
        "families": [family["family"] for family in families],
        "chunks": sum(family["chunks"] for family in families),
        "pages": sum(family["pages"] for family in families),
    }


def _pool_sweep(families: list[dict]) -> list[dict]:
    """Weight the per-family sweep rows by query count so the curve matches the pooled table."""
    weights = sorted({row["weight"] for family in families
                      for row in family.get("fusion_sweep", [])})
    pooled = []
    for weight in weights:
        rows = [(family["quality"]["D"]["n"], row) for family in families
                for row in family.get("fusion_sweep", []) if row["weight"] == weight]
        total = sum(count for count, _ in rows)
        if not total:
            continue
        entry = {"weight": weight, "queries": total}
        for field in ("recall_at_4", "structural", "content"):
            available = [(count, row[field]) for count, row in rows if row[field] is not None]
            entry[field] = (round(sum(count * value for count, value in available)
                                  / sum(count for count, _ in available), 4)
                            if available else None)
        entry["min_delta_vs_b"] = min(row["mean_delta_vs_b"] for _, row in rows)
        entry["families_non_inferior"] = sum(1 for _, row in rows if row["non_inferior"])
        pooled.append(entry)
    return pooled


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--families", nargs="*", default=None)
    parser.add_argument("--queries-per-kind", type=int, default=120)
    parser.add_argument("--seed", type=int, default=20261212)
    parser.add_argument("--device", default=None)
    parser.add_argument("--skip-mutations", action="store_true")
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    manifest = json.loads((exp9_corpus.OUT / "manifest.json").read_text())
    available = [item["family"] for item in manifest["families"]]
    selected = args.families or available
    unknown = set(selected) - set(available)
    if unknown:
        raise SystemExit(f"corpus cache is missing: {sorted(unknown)}")
    encoder = load_encoder(args.device)
    print(f"encoder {encoder.device} | families {selected}", flush=True)
    started = time.perf_counter()
    args.output.mkdir(parents=True, exist_ok=True)
    families = []
    for family in selected:
        result = run_family(family, encoder, args.queries_per_kind, args.seed,
                            not args.skip_mutations)
        families.append(result)
        # Persist per family: a long embedding run should never lose finished work.
        (args.output / f"partial-{family}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    summary = summarise(families, {
        "model": "BAAI/bge-m3",
        "revision": "5617a9f61b028005a4858fdac845db406aefb181",
        "device": encoder.device,
        "dtype": "float32",
        "max_length": encoder.max_length,
        "pooling": "cls + l2",
    })
    summary["wall_seconds"] = round(time.perf_counter() - started, 1)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "decoupling.json").write_text(
        json.dumps({"summary": summary, "families": families}, ensure_ascii=False, indent=2) + "\n")
    for arm, row in summary["retrieval"].items():
        print(f"  arm {arm}: Recall@4 {row['recall_at_4']} over {row['queries']} queries "
              f"| structural {row['mean_structural']} | content {row['mean_content']}")
    for name, row in summary["non_inferiority"].items():
        print(f"  H1 {name}: D-B {row['mean_delta']:+.4f} CI {row['ci95']} "
              f"non_inferior={row['non_inferior']}")
    print(f"written {args.output / 'decoupling.json'} in {summary['wall_seconds']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
