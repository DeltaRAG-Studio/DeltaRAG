"""Non-graph bridge search over text from the first retrieval wave."""

from __future__ import annotations

import re

from deltarag.models import SearchHit

_WORD = re.compile(r"[A-Za-z][A-Za-z'-]+|[\u4e00-\u9fff]{2,10}")
_NAME = re.compile(r"\b(?:[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?)(?: [A-Z][a-z]+){0,3}\b")
_NAMED_CHOICE = re.compile(rf"({_NAME.pattern})\s+or\s+({_NAME.pattern})\s*[?.!]?\s*$")
_STOP = frozenset(
    [
        "a",
        "an",
        "are",
        "as",
        "at",
        "and",
        "be",
        "been",
        "between",
        "both",
        "by",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "s",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "whose",
        "will",
        "with",
        "would",
    ]
)
_LINK = re.compile(r"\b(?:who|that|which|whose)\b|\b(?:the (?:same|one))\b", re.IGNORECASE)


def question_terms(value: str) -> set[str]:
    return {token.casefold() for token in _WORD.findall(value)} - _STOP


def question_names(question: str) -> list[set[str]]:
    return [
        terms for phrase in _NAME.findall(question) if len(terms := question_terms(phrase)) >= 2
    ]


def question_alternatives(question: str) -> tuple[str, str] | None:
    """Recognize two explicitly named alternatives at the end of a question."""
    match = _NAMED_CHOICE.search(question)
    return (match[1], match[2]) if match else None


def pick_text_bridge(question: str, hits: list[SearchHit]) -> tuple[str, str, str] | None:
    """Use a query-anchored passage to find a name missing from the question and top titles."""
    terms = question_terms(question)
    familiar_titles = [
        hit.chunk.doc_title
        for hit in hits[:4]
        if question_terms(hit.chunk.doc_title) and question_terms(hit.chunk.doc_title) <= terms
    ]
    if not familiar_titles or len(set(familiar_titles)) > 1:
        return None
    anchor = familiar_titles[0]
    top_title_names = {_words_key(hit.chunk.doc_title) for hit in hits[:3]}
    best: tuple[float, str, str] | None = None
    for hit in hits[:3]:
        if hit.chunk.doc_title != anchor:
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", hit.chunk.text_content):
            overlap = len((question_terms(sentence) & terms) - question_terms(anchor))
            for candidate in _NAME.findall(sentence):
                novel = question_terms(candidate) - terms
                if not novel or _words_key(candidate) in top_title_names:
                    continue
                score = overlap + 0.5 * min(len(novel), 3)
                if len(novel) == 1 and overlap == 0:
                    continue
                if best is None or score > best[0]:
                    best = score, candidate, hit.chunk.chunk_id
    if best is None:
        return None
    return best[1], best[2], anchor


def _words_key(value: str) -> tuple[str, ...]:
    return tuple(sorted(question_terms(value)))


def rewrite_bridge_query(question: str, clue: str, anchor: str) -> str:
    """Focus the follow-up on the requested relation and the newly discovered name."""
    clauses = _LINK.split(question, maxsplit=1)
    relation = clauses[0].strip(" ?")
    if len(question_terms(relation) - question_terms(anchor)) < 2:
        relation = question.strip(" ?")
    relation = re.sub(re.escape(anchor), "", relation, flags=re.IGNORECASE)
    return " ".join(f"{clue} {relation}".split())


def pick_evidence_gap(question: str, hits: list[SearchHit]) -> tuple[str, str | None, str]:
    """Select one missing name using first-wave evidence and the original question."""
    if not hits:
        return "", None, ""

    question_words = question_terms(question)
    titles_in_six = {
        tuple(sorted(question_terms(hit.chunk.doc_title.split(" (", 1)[0]))) for hit in hits[:6]
    }
    covered_names = set().union(*(set(title) for title in titles_in_six))
    anchor_hit = max(
        hits[:6],
        key=lambda hit: len(question_terms(hit.chunk.doc_title) & question_words),
    )
    anchor = anchor_hit.chunk.doc_title.split(" (", 1)[0]
    for phrase in _NAME.findall(question):
        name = question_terms(phrase)
        if len(name) >= 2 and not name <= covered_names:
            return phrase, anchor_hit.chunk.chunk_id, anchor if phrase != anchor else ""

    best: tuple[float, str, SearchHit] | None = None
    for rank, hit in enumerate(hits[:6]):
        title = hit.chunk.doc_title
        title_words = question_terms(title)
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", hit.chunk.text_content[:1600]):
            relevance = len((question_terms(sentence) & question_words) - title_words)
            if not relevance:
                continue
            for phrase in _NAME.findall(sentence):
                name = question_terms(phrase)
                if (
                    not name
                    or name <= question_words | title_words
                    or tuple(sorted(name)) in titles_in_six
                ):
                    continue
                if len(name) < 2:
                    continue
                value = min(3, relevance) + 0.4 * min(3, len(name)) - 0.25 * rank
                if best is None or value > best[0]:
                    best = value, phrase, hit
    if best is None:
        return "", None, ""
    _, phrase, source = best
    return phrase, source.chunk.chunk_id, source.chunk.doc_title.split(" (", 1)[0]
