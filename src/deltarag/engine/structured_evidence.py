"""Check explicit object coverage and resolve cast credits before stopping retrieval."""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import product

from deltarag.engine.bridge_queries import question_alternatives, question_terms
from deltarag.engine.evidence_chains import _phrase, _relation_terms
from deltarag.engine.role_names import RoleQuestion, find_cast_credit, name_key
from deltarag.models import SearchHit

_QUOTED = re.compile(r'"([^"\n]+)"|“([^”\n]+)”|‘([^’\n]+)’')
_PERSON_WORD = r"[A-Z][A-Za-z]*(?:[-'][A-Za-z]+)?"
_PERSON = rf"{_PERSON_WORD}(?:[ ]+{_PERSON_WORD}){{1,3}}"
_ROLE = rf"{_PERSON_WORD}(?:[ ]+{_PERSON_WORD}){{0,3}}"
_COORDINATED = re.compile(rf"\b({_PERSON})\s+(?i:and|as well as)\s+({_PERSON})\b")
_ROLE_QUESTION = re.compile(
    rf"(?i:\b(?:(?:who|that)\s+|actor\s+)(?:played|plays|portrayed|portraying|voiced|voicing)\s+"
    rf"(?:the role of\s+)?)"
    rf"(?P<character>{_ROLE})"
    rf"(?:\s+(?i:in|on|for)\s+(?P<work>[^?]+))?"
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_OBJECT_CONTEXT = re.compile(r"\b(?:song|work|film|book|musical|episode)s?\b", re.IGNORECASE)
_QUESTION_PREFIX = re.compile(r"^(?:Who|What|Which|Did|Does|Was|Were|Is|Are|Has|Have)\s+")
_BIRTH_DATE = re.compile(
    r"\bborn\s+(?:on\s+)?(?:(?:\d{1,2}\s+)?[A-Z][a-z]{2,10}\s+(?:\d{1,2},?\s+)?\d{4})\b"
)
_SPOUSE_SUPPORT = re.compile(
    rf"(?i:\b(?:married(?: to)?|spouse|wife|husband)\b)[^.?!]{{0,40}}\b{_PERSON}\b"
)
_ATTRIBUTE_RULES = (
    (
        re.compile(r"\b(?:birthday|date of birth|when.*born)\b", re.IGNORECASE),
        "birthday date of birth born",
        _BIRTH_DATE,
    ),
    (
        re.compile(r"\b(?:birth year|year.*born)\b", re.IGNORECASE),
        "birth year born",
        re.compile(r"\bborn\b[^.]{0,35}\b\d{4}\b", re.IGNORECASE),
    ),
    (
        re.compile(r"\b(?:birthplace|where.*born|place of birth)\b", re.IGNORECASE),
        "birthplace born",
        re.compile(r"\bborn\b[^.]{0,38}\b(?:in|at)\s+[A-Z]"),
    ),
    (
        re.compile(r"\b(?:date of death|when.*died)\b", re.IGNORECASE),
        "date of death died",
        re.compile(r"\bdied\b[^.]{0,38}\b\d{4}\b", re.IGNORECASE),
    ),
    (
        re.compile(r"\b(?:spouse|married to|wife|husband)\b", re.IGNORECASE),
        "spouse married",
        re.compile(rf"\b(?:married|spouse)\b[^.]{0, 30}\b{_PERSON}\b"),
    ),
)


@dataclass(frozen=True)
class StructuredEvidence:
    supported: bool
    source_id: str | None = None
    clue: str = ""
    query: str = ""
    cast_check: bool = False


def _observed_title(hit: SearchHit) -> str:
    return _phrase(hit.chunk.doc_title.split(" (", 1)[0])


def _named_objects(question: str) -> tuple[str, ...]:
    alternatives = question_alternatives(question)
    if alternatives:
        return alternatives
    quoted = [next(value for value in match if value) for match in _QUOTED.findall(question)]
    if len(quoted) >= 2 and re.search(r"\band\b|\bboth\b|\beach\b", question, re.IGNORECASE):
        return tuple(dict.fromkeys(quoted))[:4]
    unquoted = _QUOTED.sub(" ", question)
    coordinated = _COORDINATED.search(unquoted)
    if coordinated:
        left = _QUESTION_PREFIX.sub("", coordinated[1])
        return (left, coordinated[2]) if left else ()
    return ()


def _object_terms(value: str) -> set[str]:
    terms = _relation_terms(value)
    lyric = {"lyrics", "lyric", "lyricist", "lyricists"}
    return (terms - lyric) | {"lyric"} if terms & lyric else terms


def _object_coverage(
    question: str, objects: tuple[str, ...], hits: list[SearchHit]
) -> StructuredEvidence:
    relation = question
    for name in objects:
        relation = re.sub(re.escape(name.rstrip("?!.")), " ", relation, flags=re.IGNORECASE)
    relation = _OBJECT_CONTEXT.sub(" ", relation)
    requested = _object_terms(relation)
    choices: list[list[tuple[str, str]]] = []
    for name in objects:
        phrase = _phrase(name)
        sources = []
        for hit in hits:
            text = hit.chunk.text_content[:1800]
            titled = phrase == _observed_title(hit)
            passages = (
                [text]
                if titled
                else [sentence for sentence in _SENTENCE.split(text) if phrase in _phrase(sentence)]
            )
            if any(requested & _object_terms(passage) for passage in passages):
                sources.append((hit.chunk.collection_id, hit.chunk.lineage_id))
        choices.append(sources)
    if any(len(set(group)) == len(objects) for group in product(*choices)):
        return StructuredEvidence(supported=True)
    used: set[tuple[str, str]] = set()
    for missing in sorted(range(len(objects)), key=lambda i: len(set(choices[i]))):
        available = next((source for source in choices[missing] if source not in used), None)
        if available is None:
            break
        used.add(available)
    name = objects[missing].rstrip(" ?!.")
    filtered = question_terms(relation)
    tokens = re.findall(r"[\w'-]+", relation)
    query = " ".join(
        [name, *(token for token in tokens if token.casefold() in filtered or token.isdigit())]
    )
    return StructuredEvidence(
        supported=False,
        clue=name,
        query=query,
    )


def _cast_binding(character: str, work: str, hits: list[SearchHit]) -> tuple[str, str] | None:
    role = re.escape(character)
    patterns = (
        re.compile(
            rf"\b(?P<actor>{_PERSON})\s+"
            rf"(?i:(?:(?:returned|returns|stars|starred|appears|appeared)\s+)?as|"
            rf"played|plays|portrayed|portrays|voiced|voices)\s+(?i:{role})\b"
        ),
        re.compile(
            rf"(?i:\b{role}\b\s*(?:\(\s*)?(?:(?:was|is)\s+)?(?:played|portrayed|voiced)\s+by\s+)"
            rf"(?P<actor>{_PERSON})"
        ),
    )
    canonical_work = _phrase(work) if work else ""
    candidates: dict[str, tuple[str, str]] = {}
    sources = [hit for hit in hits if canonical_work == _observed_title(hit)] or hits
    for hit in sources:
        title = _observed_title(hit)
        raw = hit.chunk.text_content[:2200]
        if canonical_work and canonical_work != title and canonical_work not in _phrase(raw):
            continue
        for pattern in patterns:
            for match in pattern.finditer(raw):
                actor = match["actor"]
                if _phrase(actor) != _phrase(character):
                    candidates.setdefault(_phrase(actor), (actor, hit.chunk.chunk_id))
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def inspect_role_evidence(
    question: str, role: RoleQuestion, candidates: list[SearchHit], selected: list[SearchHit]
) -> tuple[StructuredEvidence | None, list[SearchHit]]:
    binding = find_cast_credit(role, candidates)
    if binding is None:
        rescue = role.work_search() if role.work and not role.year else ""
        return StructuredEvidence(False, clue=role.work, query=rescue, cast_check=True), []

    actor, source = binding.actor, binding.source
    profiles = [
        hit
        for hit in candidates
        if name_key(hit.chunk.doc_title.split(" (", 1)[0]) == name_key(actor)
    ]
    for prompt, keywords, support in _ATTRIBUTE_RULES:
        if prompt.search(question):
            if keywords == "spouse married":
                support = _SPOUSE_SUPPORT
            profile = next(
                (hit for hit in profiles if support.search(hit.chunk.text_content[:1800])), None
            )
            if profile is not None:
                return StructuredEvidence(True, cast_check=True), [source, profile]
            return StructuredEvidence(
                False, source.chunk.chunk_id, actor, f"{actor} {keywords}", True
            ), [source]
    # A clean first wave remains eligible for the ordinary evidence-pair gate.
    if profiles and source in selected and any(hit in selected for hit in profiles):
        return None, []
    if source in selected and name_key(binding.role) == name_key(role.role):
        return None, []
    return StructuredEvidence(False, source.chunk.chunk_id, actor, f"{actor} {question}", True), [
        source,
        *profiles[:1],
    ]


def inspect_structured_evidence(question: str, hits: list[SearchHit]) -> StructuredEvidence | None:
    role_question = _ROLE_QUESTION.search(question)
    if role_question:
        for prompt, keywords, support in _ATTRIBUTE_RULES:
            if not prompt.search(question):
                continue
            binding = _cast_binding(
                role_question["character"], (role_question["work"] or "").strip(), hits
            )
            if binding is None:
                return StructuredEvidence(supported=False, cast_check=True)
            actor, source_id = binding
            if any(
                _observed_title(hit) == _phrase(actor)
                and support.search(hit.chunk.text_content[:1800])
                for hit in hits
            ):
                return StructuredEvidence(supported=True, cast_check=True)
            return StructuredEvidence(
                supported=False,
                source_id=source_id,
                clue=actor,
                query=f"{actor} {keywords}",
                cast_check=True,
            )
    objects = _named_objects(question)
    if len(objects) >= 2:
        return _object_coverage(question, objects, hits)
    return None
