"""Structured section changes from versioned Merkle outlines."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterator

from deltarag.engine.tree_diff import diff_toc_trees
from deltarag.models import ChunkRecord, DocumentSectionChanges, SectionChange, TocDiffNode, TocNode


def _walk(nodes: list[TocDiffNode]) -> Iterator[TocDiffNode]:
    for node in nodes:
        yield node
        yield from _walk(node.children)


def section_changes(
    lineage_id: str, external_id: str, version_a: int, version_b: int,
    outline_a: list[TocNode], outline_b: list[TocNode], *,
    diff: list[TocDiffNode] | None = None,
) -> DocumentSectionChanges:
    changes: list[SectionChange] = []
    seen: set[tuple[str, str]] = set()
    nodes = diff if diff is not None else diff_toc_trees(outline_a, outline_b)
    for node in _walk(nodes):
        if node.status == "unchanged":
            continue
        previous = node.renamed_from
        if node.status == "shifted":
            old_title = previous.rsplit(" > ", 1)[-1] if previous else node.title
            kind = "renamed" if old_title.casefold() != node.title.casefold() else "moved"
        elif node.status == "modified" and node.page_a and node.page_b and node.page_a != node.page_b:
            kind = "moved"
        else:
            kind = node.status
        key = (kind, node.section_path)
        if key not in seen:
            changes.append(SectionChange(
                change_type=kind, title=node.title, section_path=node.section_path,
                previous_section_path=previous, page_a=node.page_a, page_b=node.page_b,
                content_changed=bool(node.hash_a and node.hash_b and node.hash_a != node.hash_b),
            ))
            seen.add(key)
    return DocumentSectionChanges(
        lineage_id=lineage_id, external_id=external_id, version_a=version_a,
        version_b=version_b, changes=changes, total_changes=len(changes),
    )


_CHANGE_INTENTS = {
    "added": re.compile(r"\b(?:new|newly|added|introduced)\b|新增|增加", re.IGNORECASE),
    "removed": re.compile(r"\b(?:removed|disappeared|deleted|dropped)\b|删除|移除", re.IGNORECASE),
    "moved": re.compile(r"\b(?:moved?|relocated|location)\b|移动|迁移", re.IGNORECASE),
    "renamed": re.compile(r"\b(?:renamed?|relabell?ed|heading.+change)\b|重命名|更名", re.IGNORECASE),
}
_WORDS = re.compile(r"[\u4e00-\u9fff]|[a-z0-9]+")
_STOP_WORDS = frozenset(
    ["a", "an", "and", "at", "between", "by", "did", "do", "does", "for", "from", "how", "in", "is", "it", "of", "on", "or", "that", "the", "to", "was", "were", "what", "where", "which", "with"]
)


def rank_section_changes(
    result: DocumentSectionChanges, query: str, top_k: int,
    before: list[ChunkRecord], after: list[ChunkRecord],
) -> DocumentSectionChanges:
    """Rank the Merkle changes with local lexical evidence from both version snapshots."""
    terms = set(_WORDS.findall(query.casefold())) - _STOP_WORDS
    if not terms:
        return result
    requested_kinds = {kind for kind, cue in _CHANGE_INTENTS.items() if cue.search(query)}

    def index(chunks: list[ChunkRecord]) -> dict[str, list[tuple[set[str], int | None]]]:
        rows: dict[str, list[tuple[set[str], int | None]]] = {}
        for chunk in chunks:
            if chunk.text_content and chunk.section_path:
                words = set(_WORDS.findall(chunk.text_content.casefold())) & terms
                rows.setdefault(chunk.section_path, []).append((words, chunk.page_num))
        return rows

    previous, current = index(before), index(after)
    counts = Counter(
        word for side in (previous, current) for rows in side.values() for words, _ in rows for word in words
    )
    weights = {term: 1.0 / math.sqrt(1 + counts[term]) for term in terms}

    def score(words: set[str]) -> float:
        return sum(weights[word] for word in sorted(words & terms))

    def best(rows: list[tuple[set[str], int | None]]) -> tuple[float, int | None]:
        return max(((score(words), page) for words, page in rows), key=lambda item: item[0], default=(0, None))

    def ranked(change: SectionChange) -> tuple[float, SectionChange]:
        old_path = change.previous_section_path or change.section_path
        old_score, old_page = best(previous.get(old_path, [])) if change.change_type != "added" else (0, None)
        new_score, new_page = best(current.get(change.section_path, [])) if change.change_type != "removed" else (0, None)
        title_score = score(set(_WORDS.findall(f"{old_path} {change.section_path}".casefold())))
        weight = (2.0 * title_score + max(old_score, new_score))
        if requested_kinds:
            weight *= 2.0 if change.change_type in requested_kinds else 0.25
        if change.change_type == "moved" and old_score and new_score and old_page != new_page:
            change = change.model_copy(update={"page_a": old_page, "page_b": new_page})
        return weight, change

    ordered = sorted((ranked(change) for change in result.changes), key=lambda row: -row[0])
    return result.model_copy(update={"changes": [change for _, change in ordered[:top_k]]})
