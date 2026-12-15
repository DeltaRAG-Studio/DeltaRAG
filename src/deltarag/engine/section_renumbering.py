"""Follow only explicit, one-to-one renumbering in a named document's snapshot."""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from deltarag.engine.historical_refs import NamedSection, _section_paths
from deltarag.engine.identifier_lookup import MAX_FACTS
from deltarag.models import ChunkRecord
from deltarag.parsers.section_refs import CN_ARTICLE, EN_CLAUSE, LABEL_END, matching_sections
from deltarag.storage.base import StorageBackend
from deltarag.storage.bitemporal import ensure_utc

_HEADING = re.compile(rf"({EN_CLAUSE}|{CN_ARTICLE}){LABEL_END}", re.IGNORECASE)
# Require a whole declaration, not e.g. "formerly Section 12 of Another Policy".
_DECLARATION = re.compile(
    rf"(?:^|(?<=[.。;；\n]))[^\S\n]*(?:"
    rf"formerly\s+(?P<former>{EN_CLAUSE})"
    rf"|(?P<old>{EN_CLAUSE})\s+(?:was\s+)?renumbered\s+as\s+(?P<new>{EN_CLAUSE})"
    rf"|原\s*(?P<original>{CN_ARTICLE})(?:\s*(?:现)?改为\s*(?P<now>{CN_ARTICLE}))?)"
    rf"(?=[^\S\n]*(?:$|\.(?!\w)|[。;；\n]))",
    re.IGNORECASE,
)
_NOTE = re.compile(
    rf"\s*(?:\(formerly\s+({EN_CLAUSE})\)|（原\s*({CN_ARTICLE})）)",
    re.IGNORECASE,
)


def _key(label: str) -> str:
    return "".join(label.casefold().split())


def _level(label: str) -> tuple[str, int, int]:
    kind = re.match(r"section|article|clause", label)
    return (kind[0] if kind else "条", label.count("."), label.count("("))


@dataclass(frozen=True)
class _Change:
    label: str
    path: str
    witnesses: set[str]


@dataclass
class _Edition:
    """Compact evidence only. Historical chunk bodies must not become search hits."""

    start: datetime
    paths: list[str]
    present: set[str]
    changes: dict[str, _Change | None]
    annotated: set[str]

    def change(self, token: str) -> _Change | None:
        step = self.changes.get(_key(token))
        if step and matching_sections(step.label, self.paths) == [step.path]:
            return step
        return None


def _edition(paths: list[str], facts: list[ChunkRecord]) -> _Edition:
    by_path: dict[str, list[ChunkRecord]] = defaultdict(list)
    for chunk in facts:
        by_path[chunk.section_path].append(chunk)

    changes: dict[str, _Change | None] = {}
    annotated: set[str] = set()
    for path in paths:
        leaf = path.rsplit(" > ", 1)[-1]
        heading = _HEADING.match(leaf)
        if not heading:
            continue
        label = heading[1]
        new = _key(label)
        claims = set()
        if note := _NOTE.fullmatch(leaf[heading.end() :]):
            claims.add((_key(note[1] or note[2]), new))
        witnesses = set()
        for chunk in by_path.get(path, []):
            if chunk.modality != "text" or chunk.needs_visual_verification:
                continue
            for match in _DECLARATION.finditer(chunk.text_content):
                old = match["former"] or match["old"] or match["original"]
                destination = match["new"] or match["now"] or label
                claims.add((_key(old), _key(destination)))
                witnesses.add(chunk.chunk_id)
        if claims:
            annotated.add(path)
        for old, destination in claims:
            # Keep ambiguous or contradictory claims as blockers, not missing links.
            if (
                old in changes
                or len(claims) != 1
                or destination != new
                or _level(old) != _level(new)
                or path not in by_path
            ):
                changes[old] = None
            else:
                changes[old] = _Change(label, path, witnesses)
    return _Edition(max(c.valid_from for c in facts), paths, set(by_path), changes, annotated)


def _select(step: _Change | None, facts: list[ChunkRecord]) -> list[ChunkRecord]:
    if not step:
        return []
    # A one-chunk hop should carry the declaration, not an unrelated paragraph.
    return sorted(
        (c for c in facts if c.section_path == step.path),
        key=lambda c: c.chunk_id not in step.witnesses,
    )


def _current(target: NamedSection, facts: list[ChunkRecord]) -> list[ChunkRecord] | _Edition:
    """Resolve in one edition. An ambiguous or empty section is not a rename."""
    direct = matching_sections(target.token, target.paths)
    if direct:
        return [c for c in facts if c.section_path == direct[0]] if len(direct) == 1 else []
    if not facts:
        return []
    edition = _edition(target.paths, facts)
    if _key(target.token) in edition.changes or not any(edition.changes.values()):
        return _select(edition.change(target.token), facts)
    return edition  # A different predecessor is named; only history can link it.


def named_section_chunks(target: NamedSection, facts: list[ChunkRecord]) -> list[ChunkRecord]:
    """Resolve without consulting any earlier editions."""
    result = _current(target, [c for c in facts if c.lineage_id == target.lineage])
    return [] if isinstance(result, _Edition) else result


# Shared by all named references in one search. Never truncate an edition to infer uniqueness.
MAX_HISTORY_READS = 16


class SectionHistory:
    def __init__(self, storage: StorageBackend, collection_id: str, tx: datetime):
        self.storage = storage
        self.collection_id = collection_id
        self.tx = ensure_utc(tx)
        self.cache: dict[tuple[str, datetime], _Edition | None] = {}

    async def _previous(self, target: NamedSection, start: datetime) -> _Edition | None:
        key = (target.lineage, start)
        if key in self.cache:
            return self.cache[key]
        if len(self.cache) >= MAX_HISTORY_READS or start <= datetime.min.replace(tzinfo=UTC):
            return None
        self.cache[key] = None
        # Intervals are half-open. A later commit can correct an earlier business period.
        before = start - timedelta(microseconds=1)
        facts = await self.storage.get_lineage_chunks_at(
            target.lineage,
            before,
            self.tx,
            limit=MAX_FACTS + 1,
        )
        if (
            not facts
            or len(facts) > MAX_FACTS
            or any(
                c.collection_id != self.collection_id
                or c.lineage_id != target.lineage
                or c.valid_from >= start
                for c in facts
            )
        ):
            return None
        revision = await self.storage.get_version(target.lineage, max(c.version for c in facts))
        if (
            not revision
            or revision.lineage_id != target.lineage
            or ensure_utc(revision.committed_at) > self.tx
            or len(revision.toc_tree) != 1
        ):
            return None
        self.cache[key] = _edition(_section_paths(revision.toc_tree), facts)
        return self.cache[key]

    async def resolve(self, target: NamedSection, facts: list[ChunkRecord]) -> list[ChunkRecord]:
        facts = [
            c
            for c in facts
            if c.collection_id == self.collection_id and c.lineage_id == target.lineage
        ]
        current = _current(target, facts)
        if not isinstance(current, _Edition):
            return current
        original = _key(target.token)

        # Walk back only until the original number's most recent declaration.
        later = [current]
        while True:
            prior = await self._previous(target, later[-1].start)
            if not prior or matching_sections(target.token, prior.paths):
                return []
            if original in prior.changes:
                step = prior.change(target.token)
                if not step:
                    return []
                break
            later.append(prior)

        # Replay forward. A number may persist across editions but may not disappear,
        # fork, return to a visited number, or jump across a missing interval.
        predecessor = original
        seen = {original, _key(step.label)}
        for edition in reversed(later):
            direct = matching_sections(step.label, edition.paths)
            if direct:
                if len(direct) != 1 or direct[0] not in edition.present or edition is current:
                    return []
                # The same number cannot silently acquire a different predecessor.
                if direct[0] in edition.annotated:
                    repeated = edition.change(predecessor)
                    if not repeated or repeated.path != direct[0]:
                        return []
                if _key(step.label) in edition.changes:
                    return []
                continue
            predecessor = _key(step.label)
            step = edition.change(step.label)
            if not step or _key(step.label) in seen:
                return []
            seen.add(_key(step.label))
        return _select(step, facts)
