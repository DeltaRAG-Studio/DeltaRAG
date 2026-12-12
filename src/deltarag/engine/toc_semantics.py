from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np

from deltarag.engine.hasher import compute_blake3_bytes, compute_embed_cache_key
from deltarag.engine.identifier_lookup import identifier
from deltarag.engine.model_usage import measure_model_call
from deltarag.models import ChunkRecord, TocNode, TocNodeVector
from deltarag.providers.base import BaseEmbedder, ModalInput

if TYPE_CHECKING:
    from deltarag.storage.base import StorageBackend

# Below this outline confidence, supplementary TOC recall is disabled.
# Soft scores are still multiplied by confidence, so a flat "Document" root contributes ~0.
TOC_RECALL_MIN_STRUCTURE_CONFIDENCE = 0.35

_TERM_RE = re.compile(r"[\u4e00-\u9fff]{2,6}|[a-zA-Z][a-zA-Z0-9_-]{2,24}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "will",
        "have", "has", "not", "but", "into", "over", "under", "about", "when", "then",
        "我们", "可以", "进行", "通过", "以及", "所有", "部分", "相关", "基于", "系统", "内容",
    }
)


def extract_section_keyphrases(
    section_texts: dict[str, list[str]], top_n: int = 5
) -> dict[str, list[str]]:
    """Zero-LLM TF-IDF keyphrase extractor across all sections of a document."""
    doc_freq: Counter[str] = Counter()
    sec_tfs: dict[str, Counter[str]] = {}

    for sec, texts in section_texts.items():
        tf: Counter[str] = Counter()
        for t in texts:
            for tok in _TERM_RE.findall(t.lower()):
                if tok not in _STOPWORDS:
                    tf[tok] += 1
        sec_tfs[sec] = tf
        for term in tf:
            doc_freq[term] += 1

    n_secs = max(1, len(section_texts))
    out: dict[str, list[str]] = {}
    for sec, tf in sec_tfs.items():
        scored = []
        for term, cnt in tf.items():
            idf = math.log(1.0 + (n_secs + 1.0) / (doc_freq[term] + 1.0))
            scored.append((cnt * idf, term))
        scored.sort(reverse=True)
        out[sec] = [t for _, t in scored[:top_n]]
    return out


def select_medoid_prototypes(vectors: list[list[float]], k: int = 3) -> list[list[float]]:
    """Select up to `k` real representative chunk vectors (Medoids) via farthest-first coverage.

    CRITICAL (PVLDB 2026 Black-Hole Hubness + DirVec 2026):
    Never represent large or mixed-modality sections with a single unweighted mean centroid!
    Real medoids stay on the true data manifold (zero geometric black-hole hubness) and
    preserving separate medoids per modality prevents minority-modality erasure.
    """
    if not vectors:
        return []
    if len(vectors) > 128:
        # Evenly strided subsample caps medoid matrix work at O(128^2) for giant sections
        step = len(vectors) / 128.0
        vectors = [vectors[int(i * step)] for i in range(128)]
    mat = np.asarray(vectors, dtype=np.float32)
    n = mat.shape[0]
    if n <= k:
        return [v.tolist() for v in mat]

    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms > 1e-12, norms, 1.0)
    unit = mat / norms
    sims = unit @ unit.T  # (n, n) cosine similarity matrix

    # First medoid: highest average similarity to all points in section (true geometric medoid)
    avg_sims = sims.mean(axis=1)
    chosen = [int(np.argmax(avg_sims))]

    # Subsequent medoids: farthest-first (minimum max-similarity to already chosen medoids)
    while len(chosen) < k:
        max_sim_to_chosen = sims[:, chosen].max(axis=1)
        max_sim_to_chosen[chosen] = 2.0  # exclude already chosen
        next_idx = int(np.argmin(max_sim_to_chosen))
        chosen.append(next_idx)

    return [mat[i].tolist() for i in chosen]


async def build_toc_node_vectors(
    *,
    collection_id: str,
    lineage_id: str,
    version: int,
    doc_title: str,
    toc_tree: list[TocNode],
    chunks_with_vecs: list[ChunkRecord],
    embedder: BaseEmbedder,
    reuse_leaf_vectors: bool = False,
    medoids_per_modality: int = 2,
    storage: StorageBackend | None = None,
    model_fingerprint: str = "",
    count_embedded_items: Callable[[int], None] | None = None,
) -> list[TocNodeVector]:
    """Build Anti-Black-Hole Zero-LLM Multi-Prototype representations for every TocNode.

    Each TocNode stores:
    1. `anchor_embedding`: Embedding of `[doc_title | section_path | lead 140 chars | TF-IDF keyphrases]`
       cached by content-addressed `(model_fingerprint, dim, "toc_anchor", blake3(anchor_text))` so
       unchanged sections incur ZERO embedding calls on incremental upserts.
    2. `text_medoids`: K=2 real representative text chunk vectors (no mean-centroid hubness!)
    3. `visual_medoids`: K=2 real representative visual region vectors (no minority-modality loss!)
    """
    flat_nodes: list[TocNode] = []

    def _walk(nodes: list[TocNode]) -> None:
        for n in nodes:
            flat_nodes.append(n)
            if n.children:
                _walk(n.children)

    _walk(toc_tree)
    if not flat_nodes:
        return []

    sec_texts: dict[str, list[str]] = {}
    sec_text_vecs: dict[str, list[list[float]]] = {}
    sec_vis_vecs: dict[str, list[list[float]]] = {}

    for node in flat_nodes:
        prefix = node.section_path
        matching = [
            c
            for c in chunks_with_vecs
            if c.section_path == prefix or c.section_path.startswith(f"{prefix} > ")
        ]
        sec_texts[prefix] = [c.text_content for c in matching if c.text_content]
        sec_text_vecs[prefix] = [
            c.embedding
            for c in matching
            if c.modality == "text" and c.embedding is not None
        ]
        sec_vis_vecs[prefix] = [
            c.embedding
            for c in matching
            if c.modality == "visual_region" and c.embedding is not None
        ]

    kp_map = extract_section_keyphrases(sec_texts, top_n=5)

    eff_fp = model_fingerprint or f"{embedder.provider_name}:{embedder.model_name}"
    anchor_texts: list[str] = []
    cache_keys: list[str] = []
    for node in flat_nodes:
        kps = kp_map.get(node.section_path, [])
        node.keyphrases = kps
        lead = (sec_texts.get(node.section_path) or [""])[0][:140]
        kp_str = ", ".join(kps)
        anchor_text = f"{doc_title} | {node.section_path}\n{lead}\nKeywords: {kp_str}".strip()
        anchor_texts.append(anchor_text)
        a_hash = compute_blake3_bytes(anchor_text.encode("utf-8"))
        cache_keys.append(
            compute_embed_cache_key(
                model_fingerprint=eff_fp,
                dimensions=embedder.dimensions,
                modality="toc_anchor",
                input_hash=a_hash,
            )
        )

    cached_map: dict[str, list[float]] = {}
    if storage is not None and cache_keys:
        cached_map = await storage.get_cached_embeddings(cache_keys)

    # Deduplicate cache misses so identical anchors in the same batch embed only once
    miss_key_to_text: dict[str, str] = {}
    for node, ck, txt in zip(flat_nodes, cache_keys, anchor_texts, strict=True):
        # Only omit a redundant anchor. Never cache a body vector under an anchor key.
        body = sec_text_vecs.get(node.section_path, [])
        if (
            reuse_leaf_vectors and not node.children and medoids_per_modality > 0
            and identifier(node.title) and len(body) == 1
            and len(sec_texts[node.section_path]) == 1
            and not sec_vis_vecs.get(node.section_path)
            and len(body[0]) == embedder.dimensions
            and np.isfinite(body[0]).all() and np.linalg.norm(body[0]) > 1e-12
        ):
            continue
        if ck not in cached_map and ck not in miss_key_to_text:
            miss_key_to_text[ck] = txt

    if miss_key_to_text:
        miss_keys = list(miss_key_to_text.keys())
        miss_inputs = [ModalInput(text=miss_key_to_text[k]) for k in miss_keys]
        new_vecs = await measure_model_call(
            embedder.embed_items(miss_inputs), embedder, "ingest.outline", miss_inputs,
        )
        if count_embedded_items:
            count_embedded_items(len(miss_inputs))
        to_store: list[tuple[str, str, int, list[float]]] = []
        for k, vec in zip(miss_keys, new_vecs, strict=False):
            cached_map[k] = vec
            to_store.append((k, eff_fp, embedder.dimensions, vec))
        if storage is not None and to_store:
            await storage.put_cached_embeddings(to_store)

    results: list[TocNodeVector] = []
    for node, ck in zip(flat_nodes, cache_keys, strict=False):
        results.append(
            TocNodeVector(
                lineage_id=lineage_id,
                collection_id=collection_id,
                version=version,
                section_path=node.section_path,
                title=node.title,
                level=node.level,
                keyphrases=node.keyphrases,
                anchor_embedding=cached_map.get(ck),
                text_medoids=select_medoid_prototypes(
                    sec_text_vecs.get(node.section_path, []), k=medoids_per_modality
                ),
                visual_medoids=select_medoid_prototypes(
                    sec_vis_vecs.get(node.section_path, []), k=medoids_per_modality
                ),
                structure_confidence=node.structure_confidence,
            )
        )
    return results


def score_toc_soft_scoping(
    query_vec: list[float],
    toc_vectors: list[TocNodeVector],
) -> dict[tuple[str, str], float]:
    """Top-Down Multi-Prototype Soft Scoping scorer (returns (lineage_id, section_path) -> max sim).

    Uses max_j sim(q, prototype_j) across anchor + text_medoids + visual_medoids.
    The similarity is then multiplied by `structure_confidence`, so heuristic or
    synthetic outlines decay the tree prior used by fusion and by
    `0.92 * rerank + 0.08 * tree_prior`. Never hard-excludes a chunk.
    """
    if not toc_vectors:
        return {}
    q = np.asarray(query_vec, dtype=np.float32)
    qn = float(np.linalg.norm(q))
    if qn > 1e-12:
        q = q / qn

    q_dim = q.shape[0]
    scores: dict[tuple[str, str], float] = {}
    for tv in toc_vectors:
        candidates: list[list[float]] = []
        if tv.anchor_embedding and len(tv.anchor_embedding) == q_dim:
            candidates.append(tv.anchor_embedding)
        candidates.extend(v for v in tv.text_medoids if len(v) == q_dim)
        candidates.extend(v for v in tv.visual_medoids if len(v) == q_dim)
        if not candidates:
            continue
        mat = np.asarray(candidates, dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms = np.where(norms > 1e-12, norms, 1.0)
        best_sim = float(((mat / norms) @ q).max())
        confidence = max(0.0, min(1.0, float(tv.structure_confidence)))
        scores[(tv.lineage_id, tv.section_path)] = round(max(0.0, best_sim) * confidence, 6)
    return scores


def select_toc_recall_sections(
    toc_priors: dict[tuple[str, str], float],
    toc_vectors: list[TocNodeVector],
    allowed_lineage_ids: set[str] | None = None,
    *,
    min_confidence: float = TOC_RECALL_MIN_STRUCTURE_CONFIDENCE,
    min_score: float = 0.30,
    limit: int = 2,
) -> list[tuple[str, str]]:
    """Sections allowed to add supplementary chunks. Weak outlines are excluded."""
    confidence = {
        (tv.lineage_id, tv.section_path): float(tv.structure_confidence) for tv in toc_vectors
    }
    chosen: list[tuple[str, str]] = []
    for key, score in sorted(toc_priors.items(), key=lambda kv: kv[1], reverse=True):
        if score < min_score or confidence.get(key, 1.0) < min_confidence:
            continue
        if allowed_lineage_ids and key[0] not in allowed_lineage_ids:
            continue
        chosen.append(key)
        if len(chosen) >= limit:
            break
    return chosen
