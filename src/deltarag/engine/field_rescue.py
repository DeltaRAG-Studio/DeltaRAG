"""Bounded lexical tie-breaking for short, localized form fields."""

import re
from itertools import pairwise

from deltarag.models import ChunkRecord

_TERMS = re.compile(r"\b[^\W\d_][^\W_]{2,}\b")


def form_field_lexical_bonus(query: str, lexical_hits: list[tuple[ChunkRecord, float]]) -> float:
    """Return an RRF head bonus for a clearly preferred field with a shared phrase."""
    if len(lexical_hits) < 2:
        return 0.0
    (field, score), (_, next_score) = lexical_hits[:2]
    if (
        field.modality != "text"
        or field.bbox is None
        or not field.bbox.form_line
        or len(field.text_content.split()) > 12
        or score <= 0
        or score < 1.25 * next_score
    ):
        return 0.0
    query_terms = _TERMS.findall(query.casefold())
    field_terms = _TERMS.findall(field.text_content.casefold())
    query_pairs = set(pairwise(query_terms))
    if any(pair in query_pairs for pair in pairwise(field_terms)):
        return 0.25
    return 0.0
