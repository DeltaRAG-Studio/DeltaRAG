"""Check explicit anchors and linked evidence before the generic pair can stop."""

from __future__ import annotations

import re
from typing import Literal

from deltarag.engine.evidence_chains import _phrase, _relation_terms
from deltarag.engine.role_names import name_key
from deltarag.engine.structured_evidence import StructuredEvidence
from deltarag.models import SearchHit

EvidenceGate = Literal["bridge_requirements", "role_alias", "structured", "calibrated", "legacy"]

_POSSESSIVE = re.compile(r"^(.+?)\bwhose\s+(.+?)[?.!]*$", re.IGNORECASE)
_CREATOR = re.compile(
    r"^(?P<title>.+?)\s+(?:was|were)\s+(?:written|directed|composed|created|illustrated)"
    r"\s+by\s+(?:who|whom|what|which)\b",
    re.IGNORECASE,
)
_CAST = re.compile(
    r"\b(?:film|movie|series|sitcom)\s+(?P<title>[^?,;]+?)\s+"
    r"(?:stars?|features?)\s+(?:what|which)\s+(?:actor|actress|performer)\b",
    re.IGNORECASE,
)
_QUOTED = re.compile(r'["“]([^"”]+)["”]')
_CREDIT_LINE = re.compile(r"(?<!\b[A-Z]\.)(?<=[.!?])\s+|\n")
_CAST_TERMS = re.compile(
    r"\b(?:stars?|starred|starring|casts?|features?|featured)\b", re.IGNORECASE
)


def _title(hit: SearchHit) -> str:
    return hit.chunk.doc_title.split(" (", 1)[0]


def _has_title(hits: list[SearchHit], wanted: str) -> bool:
    key = name_key(wanted)
    return bool(key) and any(name_key(_title(hit)) == key for hit in hits)


def _cast_pair(title: str, question: str, candidates: list[SearchHit]) -> list[SearchHit]:
    works = [hit for hit in candidates if name_key(_title(hit)) == name_key(title)]
    credits = tuple(dict.fromkeys(_phrase(name) for name in _QUOTED.findall(question)))
    if len(credits) < 2:
        return []
    matches = {}
    for work in works:
        cast = [
            _phrase(line[verb.end() :])
            for line in _CREDIT_LINE.split(work.chunk.text_content[:1800])
            if (verb := _CAST_TERMS.search(line))
        ]
        for bio in candidates:
            actor = _phrase(_title(bio))
            passage = _phrase(bio.chunk.text_content[:1800])
            if (
                len(actor.split()) >= 2
                and any(actor in line for line in cast)
                and all(credit in passage for credit in credits)
                and bio.chunk.lineage_id != work.chunk.lineage_id
            ):
                matches[actor] = [work, bio]
    return next(iter(matches.values())) if len(matches) == 1 else []


def inspect_bridge_requirements(
    question: str, candidates: list[SearchHit], selected: list[SearchHit]
) -> tuple[StructuredEvidence | None, list[SearchHit]]:
    cast = _CAST.search(question)
    if cast:
        title = cast["title"].strip(' "“”')
        pair = _cast_pair(title, question, candidates)
        if pair:
            return StructuredEvidence(True, cast_check=True), pair
        if not _has_title(selected, title):
            return StructuredEvidence(False), []
    creator = _CREATOR.search(question)
    if creator and not _has_title(selected, creator["title"]):
        return StructuredEvidence(False), []
    possessive = _POSSESSIVE.match(question)
    if possessive is None:
        return None, []

    anchor, attribute = possessive.groups()
    requested = _relation_terms(attribute)
    if not requested:
        return None, []
    for source in selected:
        title = _phrase(_title(source))
        if len(title.split()) < 2 or title not in _phrase(anchor):
            continue
        linking_text = _phrase(source.chunk.text_content[:1800])
        for target in selected:
            target_title = _phrase(_title(target))
            if (
                target.chunk.lineage_id != source.chunk.lineage_id
                and len(target_title.split()) >= 2
                and target_title in linking_text
                and requested <= _relation_terms(target.chunk.text_content[:1800])
            ):
                return None, []
        return StructuredEvidence(False), []
    return None, []
