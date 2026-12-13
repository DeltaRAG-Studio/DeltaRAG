"""Conservative lexical warnings for historical text results, never a relevance score."""

import re
from collections.abc import Iterable
from itertools import islice

from deltarag.models import SearchHit

_REFERENCE = re.compile(
    r"\b(?:sections?|subsections?|articles?|paragraphs?|clauses?)\s+"
    r"(\d+(?:\.\d+)*(?:\([a-z0-9]+\))*)(?![\w(]|\.\d)",
    re.IGNORECASE,
)
_ENUMERATED = re.compile(r"^\s*\((?:[a-z]|\d+)\)\s+")
_QUOTED = re.compile(r'"([^"\n]{2,128})"|“([^”\n]{2,128})”')
_WORD = re.compile(r"[a-z]+")
_STOP = frozenset(
    [
        "the",
        "and",
        "for",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "does",
        "did",
        "that",
        "this",
        "these",
        "those",
        "from",
        "with",
        "among",
        "when",
        "where",
        "which",
        "what",
        "how",
        "who",
        "why",
        "under",
        "between",
        "into",
        "about",
        "both",
        "find",
        "locate",
        "show",
        "give",
        "gives",
        "set",
        "text",
        "rule",
        "clause",
        "section",
        "paragraph",
        "provision",
        "condition",
        "specifies",
        "mentions",
        "require",
        "requires",
        "referenced",
    ]
)


def evidence_gaps(query: str, hits: Iterable[SearchHit], *, limit: int | None = None) -> list[str]:
    """Report absent references or runs of missing English words in the supplied excerpts."""
    bodies = []
    for hit in hits:
        if hit.chunk.modality != "text" or hit.chunk.needs_visual_verification:
            return []
        bodies.append(hit.chunk.text_content[:limit].casefold())
    if not bodies:
        return []
    query = query.casefold()
    text = "\n".join(bodies)
    gaps = []
    for ref in islice(dict.fromkeys(_REFERENCE.findall(query)), 8):
        if not re.search(r"(?<![\w.])" + re.escape(ref) + r"(?!\w|\.\d)", text):
            gaps.append(ref[:128])
            if len(gaps) == 3:
                return gaps
    # An explicit quotation is a literal constraint even outside numbered documents.
    phrases = (" ".join((a or b).split()) for a, b in _QUOTED.findall(query))
    normalized = [" ".join(body.split()) for body in bodies]
    for phrase in islice(dict.fromkeys(phrases), 8):
        if phrase and phrase not in gaps and not any(phrase in body for body in normalized):
            gaps.append(phrase)
            if len(gaps) == 3:
                return gaps
    # Inferred word groups are noisy on ordinary prose and financial tables.
    if not any(_ENUMERATED.match(body) for body in bodies) or _QUOTED.search(query):
        return gaps
    # In comparisons, a shared subject may only be present in the parent heading.
    # Require explicit references for those queries instead of guessing missing facets.
    if re.search(r"\b(and|or|both|compare|versus|between)\b", query):
        return gaps
    words = set(_WORD.findall(text))
    run = []
    for word in [*_WORD.findall(query), ""]:
        if len(word) >= 3 and word not in _STOP and word not in words:
            run.append(word)
            continue
        if len(set(run)) >= 3:
            gaps.append(" ".join(run[:6])[:128])
        run.clear()
    return list(dict.fromkeys(gaps))[:3]


def gap_notice(gaps: list[str]) -> dict:
    if not gaps:
        return {}
    return {
        "evidence_gaps": gaps,
        "guidance": (
            "These query terms were not found literally in the returned excerpts. "
            "Check for paraphrases or search again at the same snapshot. "
            "If direct support is still missing, say so and withhold the unsupported claim. "
            "This does not establish absence from the collection."
        ),
    }
