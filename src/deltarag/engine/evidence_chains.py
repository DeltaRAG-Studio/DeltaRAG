"""Rank evidence pairs across two search waves without a stored graph or model call."""

from __future__ import annotations

import re
from itertools import combinations

from deltarag.engine.bridge_queries import question_alternatives, question_names, question_terms
from deltarag.models import SearchHit

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
_COMPARATORS = frozenset(
    {
        "same",
        "different",
        "more",
        "less",
        "earlier",
        "later",
        "older",
        "younger",
        "larger",
        "smaller",
        "first",
        "second",
    }
)


def _identity(hit: SearchHit) -> tuple[str, str]:
    return hit.chunk.collection_id, hit.chunk.lineage_id


def _phrase(value: str) -> str:
    return " " + " ".join(_TOKEN.findall(value.casefold())) + " "


def _passage_links(title: str, passage: str) -> bool:
    return len(title.split()) >= 2 and title in passage


def has_legacy_supported_pair(question: str, ranked: list[SearchHit]) -> bool:
    """Look for grounded anchors and relation terms in the reserved evidence slots."""
    names = question_names(question)
    relations = question_terms(question).difference(_COMPARATORS, *names)
    if not relations:
        return False
    for left, right in combinations(ranked[:3], 2):
        if _identity(left) == _identity(right):
            continue
        left_title = _phrase(left.chunk.doc_title.split(" (", 1)[0])
        right_title = _phrase(right.chunk.doc_title.split(" (", 1)[0])
        left_text = _phrase(left.chunk.text_content[:1800])
        right_text = _phrase(right.chunk.text_content[:1800])
        left_terms, right_terms = question_terms(left_text), question_terms(right_text)
        covered = left_terms | right_terms | question_terms(left_title + right_title)
        if not relations <= covered or any(not name <= covered for name in names):
            continue
        if not relations & left_terms or not relations & right_terms:
            continue
        left_names = [name for name in names if name <= question_terms(left_title)]
        right_names = [name for name in names if name <= question_terms(right_title)]
        if len(names) >= 2:
            if (
                left_names
                and right_names
                and left_names != right_names
                and relations <= left_terms & right_terms
            ):
                return True
            continue
        if _passage_links(left_title, right_text) or _passage_links(right_title, left_text):
            return True
    return False


_CONTEXT_TERMS = _COMPARATORS | {
    "he",
    "she",
    "her",
    "him",
    "its",
    "they",
    "there",
    "one",
    "two",
    "known",
    "located",
    "also",
    "years",
    "year",
    "person",
    "people",
    "city",
    "country",
    "movie",
    "film",
    "television",
    "episode",
    "band",
    "group",
    "book",
    "novel",
}
_RELATION_FORMS = (
    {"born", "birth", "birthplace", "native"},
    {"died", "death", "dead"},
    {"directed", "director", "directing"},
    {"wrote", "writer", "written", "authored", "author"},
    {"educated", "education", "studied", "attended"},
    {"founded", "founder", "established", "created", "formed", "foundation"},
    {"located", "location", "situated"},
    {"published", "publication", "released", "release"},
    {"voiced", "voice", "actor"},
    {"played", "portrayed", "portraying"},
    {"sang", "singing", "singer"},
    {"worked", "working", "work", "employed"},
    {"member", "members", "membership"},
    {"capital", "capitals"},
)
_RELATION_TERMS = {
    form: f":{index}" for index, forms in enumerate(_RELATION_FORMS) for form in forms
}
_NUMBERS = re.compile(r"\b\d+\b")


def _relation_terms(text: str) -> set[str]:
    return {_RELATION_TERMS.get(term, term) for term in question_terms(text) - _CONTEXT_TERMS}


def has_supported_pair(question: str, ranked: list[SearchHit]) -> bool:
    """Require separate named sources or a directed bridge adding a requested relation."""
    visible = ranked[:6]
    requested = _relation_terms(question).difference(*question_names(question))
    if not requested:
        return False
    question_phrase = _phrase(question)
    alternatives = question_alternatives(question)
    choices = tuple(map(_phrase, alternatives)) if alternatives else ()
    qualifiers = set(_NUMBERS.findall(question))
    titles = [_phrase(hit.chunk.doc_title.split(" (", 1)[0]) for hit in visible]
    texts = [_phrase(hit.chunk.text_content[:1800]) for hit in visible]
    terms = [_relation_terms(text) for text in texts]
    for i, source in enumerate(visible):
        title = titles[i]
        if len(title.split()) < 2 or title not in question_phrase:
            continue
        supporting = requested & terms[i]
        if not supporting:
            continue
        for j, target in enumerate(visible):
            other = titles[j]
            if (
                _identity(source) == _identity(target)
                or len(other.split()) < 2
                or title in other
                or other in title
                or not qualifiers <= set(_NUMBERS.findall(texts[i] + texts[j]))
            ):
                continue
            if choices:
                first, second = choices
                if not (
                    (first in title and second in other) or (second in title and first in other)
                ):
                    continue
            if other in question_phrase:
                if supporting & terms[j]:
                    return True
            elif _passage_links(other, texts[i]) and requested & (terms[j] - terms[i]):
                return True
    return False


def rank_pooled_evidence(
    question: str, first: list[SearchHit], second: list[SearchHit], limit: int, *, joint: bool
) -> list[SearchHit]:
    """Fuse ranks, optionally giving precedence to a complementary cross-document pair."""
    hits: dict[str, SearchHit] = {}
    scores: dict[str, float] = {}
    for wave, weight in ((first, 1.0), (second, 0.75)):
        for rank, hit in enumerate(wave, 1):
            key = hit.chunk.chunk_id
            hits.setdefault(key, hit)
            contribution = weight / (12 + rank)
            previous = scores.get(key, 0.0)
            scores[key] = max(previous, contribution) + 0.25 * min(previous, contribution)
    ranked = sorted(hits, key=scores.__getitem__, reverse=True)
    if not ranked or limit == 1:
        return (first or [hits[key] for key in ranked])[:limit]
    anchor = first[0].chunk.chunk_id if first else ranked[0]
    pair = _best_pair(question, ranked[:20], hits, scores) if joint else ()
    selected = (
        list(pair) if limit == 2 and pair else [anchor, *(key for key in pair if key != anchor)]
    )
    reserved = set(selected)
    selected.extend(key for key in ranked if key not in reserved)
    return [hits[key] for key in selected[: limit if limit > 0 else len(selected)]]


def _best_pair(
    question: str, keys: list[str], hits: dict[str, SearchHit], scores: dict[str, float]
) -> tuple[str, ...]:
    terms = question_terms(question)
    titles = {key: _phrase(hits[key].chunk.doc_title.split(" (", 1)[0]) for key in keys}
    excerpts = {key: _phrase(hits[key].chunk.text_content[:1800]) for key in keys}
    coverage = {key: terms & question_terms(titles[key] + excerpts[key]) for key in keys}
    identities = {key: _identity(hits[key]) for key in keys}
    best: tuple[str, ...] = ()
    best_score = float("-inf")
    for left, right in combinations(keys, 2):
        if identities[left] == identities[right]:
            continue
        connected = _passage_links(titles[left], excerpts[right]) or _passage_links(
            titles[right], excerpts[left]
        )
        new_terms = len(coverage[left] ^ coverage[right]) / max(1, len(terms))
        score = scores[left] + scores[right] + 0.025 * int(connected) + 0.025 * new_terms
        if score > best_score:
            best, best_score = (left, right), score
    return best


def merge_hops(hop1: list[SearchHit], hop2: list[SearchHit], limit: int) -> list[SearchHit]:
    first: dict[str, SearchHit] = {}
    for hit in hop1:
        first.setdefault(
            hit.chunk.chunk_id, hit if hit.hop_index else hit.model_copy(update={"hop_index": 1})
        )
    primary = list(first.values())
    seen = set(first)
    expanded = []
    for hit in sorted(hop2, key=lambda item: item.final_score, reverse=True):
        if hit.chunk.chunk_id not in seen:
            seen.add(hit.chunk.chunk_id)
            expanded.append(hit)
    if limit <= 0:
        return primary + expanded
    # Reserve one slot when hop 1 would fill the output, retaining its best anchor.
    primary_limit = limit - 1 if expanded and len(primary) >= limit > 1 else limit
    kept = primary[:primary_limit]
    return kept + expanded[: limit - len(kept)]
