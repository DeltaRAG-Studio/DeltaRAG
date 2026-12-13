"""Experimental four-slot selection for collections split by numbered provision."""

import math
import re

from deltarag.engine.model_usage import measure_model_call
from deltarag.engine.search_memo import SearchMemo, memo_key
from deltarag.models import ChunkRecord
from deltarag.providers.base import BaseEmbedder, ModalInput

_OPEN = re.compile(r"^(\d+(?:\.\d+)?)\s+")
_REF = re.compile(
    r"\b(?:sections?|paragraphs?|subsections?|articles?)\s+(\d+(?:\.\d+)?)"
    r"((?:\([a-z0-9]+\))*)(?:\s+(?:and|or)\s+\(([a-z0-9]+)\))?",
    re.IGNORECASE,
)


def clause_inputs(chunks: list[ChunkRecord]):
    """Infer identifiers only from visible bodies. Never load a latest-version title."""
    if len(chunks) <= 4 or any(
        c.modality != "text" or c.needs_visual_verification or not c.text_content.strip()
        for c in chunks
    ):
        return None
    bodies = [" ".join(c.text_content.split()) for c in chunks]
    openings = {}
    targets = {}
    for i, (chunk, body) in enumerate(zip(chunks, bodies)):
        match = _OPEN.match(body)
        if match:
            number = match[1]
            if chunk.lineage_id in openings or number in targets:
                return None
            openings[chunk.lineage_id] = (number, body)
            targets[number] = i
    if len(openings) < 2 or any(c.lineage_id not in openings for c in chunks):
        return None
    sections = [openings[c.lineage_id][0] for c in chunks]
    contexts = []
    for i, (chunk, body) in enumerate(zip(chunks, bodies)):
        number, opening = openings[chunk.lineage_id]
        if body != opening:
            label = re.match(r"^(\([a-z0-9]+\))\s", body, re.IGNORECASE)
            if not label:
                return None
            key = number + label[1].lower()
            targets[key] = i if key not in targets else None
        contexts.append(body if body == opening else opening + " " + body)
    edges = set()
    for i, body in enumerate(bodies):
        for number, suffix, sibling in _REF.findall(body.lower()):
            labels = [number + suffix]
            if suffix and sibling:
                labels.append(number + suffix[: suffix.rfind("(")] + f"({sibling})")
            for key in labels:
                j = targets.get(key)
                if j is not None and sections[i] != sections[j]:
                    edges.add((i, j))
    if not edges:
        return None
    return contexts, sections, edges


def select_four(scores, sections, edges):
    ranked = sorted(range(len(scores)), key=lambda i: -scores[i])
    chosen = ranked[:2]
    neighbors = {v for a, b in edges for u, v in ((a, b), (b, a)) if u in chosen}
    linked = next((i for i in ranked[2:] if i in neighbors), None)
    if linked is not None:
        chosen.append(linked)
    seen = {sections[i] for i in chosen}
    for i in ranked:
        if len(chosen) == 4:
            break
        if sections[i] not in seen:
            chosen.append(i)
            seen.add(sections[i])
    return (chosen + [i for i in ranked if i not in chosen])[:4]


async def rank_clauses(
    chunks: list[ChunkRecord],
    query: list[float],
    embedder: BaseEmbedder,
    memo: SearchMemo | None,
    scope: tuple,
):
    prepared = clause_inputs(chunks)
    if not prepared:
        return None
    contexts, sections, edges = prepared
    texts = sorted(set(contexts))
    if sum(map(len, texts)) > 48000:
        return None

    async def encode():
        items = [ModalInput(text=t) for t in texts]
        vectors = await measure_model_call(
            embedder.embed_items(items), embedder, "search.clauses", items
        )
        if len(vectors) != len(items) or any(
            len(v) != len(query) or not math.isfinite(math.hypot(*v)) or not math.hypot(*v)
            for v in vectors
        ):
            raise ValueError("Invalid clause embeddings")
        return dict(zip(texts, vectors))

    bank = (
        await memo.get(memo_key(scope, embedder, "clauses", texts), encode)
        if memo
        else await encode()
    )
    norm = math.hypot(*query)
    if not norm or not math.isfinite(norm):
        return None
    scores = [
        sum((a / norm) * b for a, b in zip(query, bank[t])) / math.hypot(*bank[t]) for t in contexts
    ]
    return [(i, scores[i]) for i in select_four(scores, sections, edges)]
