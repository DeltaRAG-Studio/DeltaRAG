"""Resolve English-language cast credits from scoped retrieval candidates."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from deltarag.models import SearchHit

_WORD = r"[A-Z][\w]*(?:[-’'][\w]+)*\.?"
_NAME = rf"{_WORD}(?:[ \t]+(?:(?:of|de|van|von|the)\s+)?{_WORD}){{0,4}}"
_ACTOR = rf"{_WORD}(?:[ \t]+(?:(?:de|del|van|von|da|di)\s+)*{_WORD}){{1,4}}"
_ACTION = r"(?:played|plays|playing|portrayed|portrays|portraying|voiced|voices|voicing)"
_DESCRIPTOR = r"(?:(?:fictional|animated|main|recurring)\s+)?"
_ROLE_QUESTION = re.compile(
    rf"(?i:\b{_ACTION}\s+(?:(?:as|the (?:role|part) of)\s+)?)"
    rf"[\"“]?(?P<role>{_NAME})[\"”]?(?:\s+(?i:in|on|from|for)\s+(?P<work>[^?]+))?"
)
_PASSIVE = re.compile(
    rf"[\"“]?(?P<role>{_NAME})[\"”]?(?:,\s+[^?]{{1,125}}?,\s*|\s+)"
    rf"(?i:(?:(?:is|was)\s+(?:a\s+{_DESCRIPTOR}character\s+)?)?{_ACTION}\s+by\b)"
)
_YEAR = re.compile(r"\b(?:in|during)\s+((?:18|19|20)\d{2})\s*[?.!\s]*$")
_YEAR_RANGE = re.compile(r"\b(\d{4})(?:\s*(?:to|[-–—])\s*(\d{4}))?\b")
_ROLE_PAGE = re.compile(
    r"\b(?:fictional|animated|main|recurring|playable) character\b", re.IGNORECASE
)
_ALIAS = re.compile(
    rf"(?i:\b(?:a\.?k\.?a\.?|(?:also|better|briefly|later|formerly) known as|born|née)\s+)"
    rf"[\"“']?(?P<alias>{_NAME})"
)
_CREDIT_BY = re.compile(
    rf"(?i:\b{_ACTION}\s+(?:first\s+)?by\s+"
    rf"(?:(?:British|American|Canadian|English|Australian)\s+)?(?:(?:voice\s+)?act(?:or|ress)\s+)?)"
    rf"(?P<actor>{_ACTOR})"
    rf"(?P<when>(?:(?!(?i: and then ))[^.;,]){{0,45}})"
    rf"(?:(?i:,?\s+and\s+then\s+(?:by\s+)?)(?P<other>{_ACTOR})(?P<later>[^.;,]{{0,45}}))?"
)
_CREDIT_AS = re.compile(
    rf"(?P<actor>{_ACTOR})\s+"
    rf"(?i:(?:(?:starred|starring|appeared|appearing|returned|cast)\s+)?as|"
    rf"{_ACTION}(?:\s+(?:as|the (?:role|part) of))?)\s+(?P<role>{_NAME})"
)
_PAREN_CREDIT = re.compile(rf"(?P<role>{_NAME})\s+\((?P<actor>{_ACTOR})\)")
_PROFILE_ROLE = re.compile(
    rf"(?i:\b(?:{_ACTION}(?:\s+(?:as|the (?:role|part) of))?|"
    rf"(?:role|roles|appearance|debut)\s+as|portrayal\s+of)\s+)"
    rf"(?P<role>{_NAME})"
)
_CUT = re.compile(
    r"\s+(?:and|who|which|that|won|replaced|appeared|starred|play)\b|[?,;]", re.IGNORECASE
)
_WORK_PREFIX = re.compile(
    r"^(?:the\s+)?(?:(?:an?\s+)?(?:[\w-]+\s+){0,8}?)"
    r"(?:television series|television show|sitcom|soap opera|franchise|film|series|show)\s+",
    re.IGNORECASE,
)


def name_key(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", plain))


@dataclass(frozen=True)
class RoleQuestion:
    role: str
    work: str = ""
    year: str = ""

    def work_search(self) -> str:
        return f"{self.work} fictional character played {self.year}".strip()


@dataclass(frozen=True)
class CastCredit:
    actor: str
    source: SearchHit
    role: str


def parse_role_question(question: str) -> RoleQuestion | None:
    passive = _PASSIVE.search(question)
    active = _ROLE_QUESTION.search(question)
    match = passive or active
    if not match:
        return None
    role = match["role"].strip(" .")
    if re.match(r"^(?:Who|What|Which|In)\b", role):
        return None
    work = active["work"] if not passive and active else None
    raw = _CUT.split(work or "", 1)[0]
    year = _YEAR.search(raw)
    raw = raw[: year.start()] if year else raw
    title = re.search(r'["“]([^"”]+)["”]', raw)
    anchor = (title[1] if title else _WORK_PREFIX.sub("", _CUT.split(raw, 1)[0])).strip(" .!?")
    return RoleQuestion(role, anchor, year[1] if year else "")


def _name_match(requested: str, observed: str, *, anchored: bool) -> int:
    wanted, actual = name_key(requested).split(), name_key(observed).split()
    if wanted == actual and wanted:
        return 3
    if len(wanted) == 2 and len(actual) >= 3 and wanted == [actual[0], actual[-1]]:
        return 2
    if not anchored or len(wanted) != len(actual) or not wanted:
        return 0
    scores = [
        SequenceMatcher(None, a, b, autojunk=False).ratio()
        for a, b in zip(wanted, actual, strict=True)
    ]
    if len(wanted) == 1:
        return int(len(wanted[0]) >= 6 and min(scores) >= 0.83)
    return int(
        all(
            a == b or (len(a) >= 4 and score >= 0.66)
            for a, b, score in zip(wanted, actual, scores, strict=True)
        )
        and sum(scores) / len(scores) >= 0.76
    )


def _within_year(text: str, year: str) -> bool:
    return not year or any(
        int(start) <= int(year) <= int(end or start) for start, end in _YEAR_RANGE.findall(text)
    )


def _credits_from_role_page(text: str, question: RoleQuestion) -> list[str]:
    actors = []
    for credit in _CREDIT_BY.finditer(text):
        if _within_year(credit["when"], question.year):
            actors.append(credit["actor"].rstrip("."))
        if credit["other"] and _within_year(credit["later"], question.year):
            actors.append(credit["other"].rstrip("."))
    return actors


def _role_matches(question: RoleQuestion, title: str, text: str) -> int:
    lead = text.split("\n", 1)[0][:230]
    opening = re.match(_NAME, lead)
    aliases = [match["alias"] for match in _ALIAS.finditer(lead)]
    if opening and name_key(title) in {name_key(alias) for alias in aliases}:
        aliases = [opening[0]]
    elif not name_key(lead).startswith(name_key(title) + " "):
        aliases = []
    return max(
        _name_match(question.role, title, anchored=True),
        *(_name_match(question.role, alias, anchored=False) for alias in aliases),
        0,
    )


def _credit_candidates(question: RoleQuestion, hit: SearchHit) -> list[tuple[int, CastCredit]]:
    title = hit.chunk.doc_title.split(" (", 1)[0]
    text = hit.chunk.text_content[:2200]
    work = name_key(question.work)
    if work and f" {work} " not in f" {name_key(hit.chunk.doc_title + ' ' + text)} ":
        return []
    if _ROLE_PAGE.search(text[:300]):
        strength = _role_matches(question, title, text)
        if strength:
            return [
                (strength, CastCredit(a, hit, title))
                for a in _credits_from_role_page(text, question)
            ]
    if question.year:
        return []
    candidates = []
    for pattern in (_CREDIT_AS, _PAREN_CREDIT):
        for match in pattern.finditer(text):
            strength = _name_match(question.role, match["role"], anchored=bool(work))
            if strength:
                candidates.append(
                    (strength, CastCredit(match["actor"].rstrip("."), hit, match["role"]))
                )
    if _ROLE_PAGE.search(text[:300]):
        return candidates
    # A biography may use a surname or pronoun in the credit sentence.
    if re.search(r"\bact(?:or|ress)\b", text[:300], re.IGNORECASE) and re.fullmatch(_ACTOR, title):
        for match in _PROFILE_ROLE.finditer(text):
            strength = _name_match(question.role, match["role"], anchored=bool(work))
            if strength == 3 or (work and strength):
                candidates.append((strength, CastCredit(title, hit, match["role"])))
    return candidates


def find_cast_credit(question: RoleQuestion, hits: list[SearchHit]) -> CastCredit | None:
    candidates = [entry for hit in hits for entry in _credit_candidates(question, hit)]
    if not candidates:
        return None
    best = max(strength for strength, _ in candidates)
    winners: dict[str, CastCredit] = {}
    for strength, credit in candidates:
        actor = name_key(credit.actor)
        if strength == best and actor != name_key(question.role):
            winners.setdefault(actor, credit)
    return next(iter(winners.values())) if len(winners) == 1 else None


def retain_cast_evidence(
    hits: list[SearchHit], anchors: list[SearchHit], limit: int
) -> list[SearchHit]:
    if not anchors or not limit:
        return hits
    by_id = {hit.chunk.chunk_id: hit for hit in hits}
    required = {hit.chunk.chunk_id: by_id.get(hit.chunk.chunk_id, hit) for hit in anchors}
    remaining = [hit for key, hit in by_id.items() if key not in required]
    return [*required.values(), *remaining][:limit]
