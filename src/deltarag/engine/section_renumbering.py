"""Follow only explicit, one-to-one renumbering in a named document's snapshot."""

import re
from collections import defaultdict

from deltarag.engine.historical_refs import NamedSection
from deltarag.models import ChunkRecord
from deltarag.parsers.section_refs import CN_ARTICLE, EN_CLAUSE, LABEL_END, matching_sections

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


def named_section_chunks(target: NamedSection, facts: list[ChunkRecord]) -> list[ChunkRecord]:
    """Use the original number first. Neither ambiguity nor an empty section is a rename."""
    facts = [c for c in facts if c.lineage_id == target.lineage]
    direct = matching_sections(target.token, target.paths)
    if direct:
        if len(direct) != 1:
            return []
        return [c for c in facts if c.section_path == direct[0]]

    wanted = _key(target.token)
    by_path: dict[str, list[ChunkRecord]] = defaultdict(list)
    for chunk in facts:
        by_path[chunk.section_path].append(chunk)

    result: list[ChunkRecord] = []
    for path in target.paths:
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
        for chunk in by_path[path]:
            if chunk.modality != "text" or chunk.needs_visual_verification:
                continue
            for match in _DECLARATION.finditer(chunk.text_content):
                old = match["former"] or match["old"] or match["original"]
                destination = match["new"] or match["now"] or label
                claims.add((_key(old), _key(destination)))
                witnesses.add(chunk.chunk_id)
        if not any(old == wanted for old, _ in claims):
            continue
        # Reject competing destinations, mergers, and notes contradicting their heading.
        if (
            result
            or claims != {(wanted, new)}
            or _level(wanted) != _level(new)
            or matching_sections(label, target.paths) != [path]
            or not by_path[path]
        ):
            return []
        # A one-chunk hop should carry the actual declaration, not an unrelated paragraph.
        result = sorted(by_path[path], key=lambda c: c.chunk_id not in witnesses)
    return result
