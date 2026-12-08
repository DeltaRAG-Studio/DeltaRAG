"""Structured section changes from versioned Evolution-Aware Merkle outlines."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterator

from deltarag.engine.tree_diff import diff_toc_trees
from deltarag.models import (
    ChunkRecord,
    DocumentSectionChanges,
    LineageEdge,
    SectionChange,
    TocDiffNode,
    TocNode,
)


def _walk(nodes: list[TocDiffNode]) -> Iterator[TocDiffNode]:
    for node in nodes:
        yield node
        yield from _walk(node.children)


def _section_ancestors(section_path: str) -> list[str]:
    if not section_path:
        return []
    parts = section_path.split(" > ")
    return [" > ".join(parts[:i]) for i in range(1, len(parts) + 1)]


_PAGE_MARKER_RE = re.compile(r"\b(?:page|pg\.?)\s*\d+(?:\s*(?:of|/)\s*\d+)?\b", re.IGNORECASE)


def _build_section_streams(chunks: list[ChunkRecord]) -> dict[str, str]:
    """Concatenate ordered normalized text per section subtree for pagination-reflow detection."""
    grouped: dict[str, list[tuple[int, int, str]]] = {}
    for idx, ch in enumerate(chunks):
        if not ch.text_content or not ch.section_path:
            continue
        cleaned = _PAGE_MARKER_RE.sub(" ", ch.text_content)
        norm = " ".join(cleaned.casefold().split())
        if not norm:
            continue
        page_key = ch.page_num if ch.page_num is not None else 0
        for anc in _section_ancestors(ch.section_path):
            grouped.setdefault(anc, []).append((page_key, idx, norm))
    streams: dict[str, str] = {}
    for path, items in grouped.items():
        items.sort(key=lambda row: (row[0], row[1]))
        streams[path] = " ".join(text for _, _, text in items)
    return streams


def section_changes(
    lineage_id: str,
    external_id: str,
    version_a: int,
    version_b: int,
    outline_a: list[TocNode],
    outline_b: list[TocNode],
    *,
    diff: list[TocDiffNode] | None = None,
    chunks_a: list[ChunkRecord] | None = None,
    chunks_b: list[ChunkRecord] | None = None,
    lineage_edges: list[LineageEdge] | None = None,
) -> DocumentSectionChanges:
    changes: list[SectionChange] = []
    seen: set[tuple[str, str]] = set()
    nodes = (
        diff
        if diff is not None
        else diff_toc_trees(
            outline_a,
            outline_b,
            chunks_a=chunks_a,
            chunks_b=chunks_b,
            lineage_edges=lineage_edges,
        )
    )
    streams_a = _build_section_streams(chunks_a) if chunks_a else {}
    streams_b = _build_section_streams(chunks_b) if chunks_b else {}

    for node in _walk(nodes):
        if node.status == "unchanged":
            continue
        previous = node.renamed_from
        content_changed = bool(node.hash_a and node.hash_b and node.hash_a != node.hash_b)

        # Pagination-reflow guard: if concatenated normalized word streams match identically
        # across versions despite page-break chunk-boundary shifts, do not count as a content edit.
        if content_changed and streams_a and streams_b:
            sa = streams_a.get(previous or node.section_path, "")
            sb = streams_b.get(node.section_path, "")
            if sa and sb and sa == sb:
                content_changed = False

        if node.status == "shifted":
            old_title = previous.rsplit(" > ", 1)[-1] if previous else node.title
            kind = "renamed" if old_title.casefold() != node.title.casefold() else "moved"
        elif node.status == "modified":
            if not content_changed:
                if node.page_a and node.page_b and node.page_a != node.page_b:
                    kind = "moved"
                else:
                    continue
            elif node.page_a and node.page_b and node.page_a != node.page_b:
                kind = "moved"
            else:
                kind = "modified"
        else:
            kind = node.status
        key = (kind, node.section_path)
        if key not in seen:
            changes.append(
                SectionChange(
                    change_type=kind,
                    title=node.title,
                    section_path=node.section_path,
                    previous_section_path=previous,
                    page_a=node.page_a,
                    page_b=node.page_b,
                    content_changed=content_changed,
                )
            )
            seen.add(key)
    return DocumentSectionChanges(
        lineage_id=lineage_id,
        external_id=external_id,
        version_a=version_a,
        version_b=version_b,
        changes=changes,
        total_changes=len(changes),
    )


_CHANGE_INTENTS = {
    "added": re.compile(r"\b(?:new|newly|added|introduced)\b|新增|增加", re.IGNORECASE),
    "removed": re.compile(r"\b(?:removed|disappeared|deleted|dropped)\b|删除|移除", re.IGNORECASE),
    "moved": re.compile(r"\b(?:moved?|relocated|location)\b|移动|迁移", re.IGNORECASE),
    "renamed": re.compile(r"\b(?:renamed?|relabell?ed|heading.+change|change.+heading)\b|重命名|更名", re.IGNORECASE),
}
_WORDS = re.compile(r"[\u4e00-\u9fff]|[a-z0-9]+")
_STOP_WORDS = frozenset(
    [
        "a", "an", "and", "at", "between", "by", "did", "do", "does", "for",
        "from", "how", "in", "is", "it", "of", "on", "or", "that", "the",
        "to", "was", "were", "what", "where", "which", "with",
    ]
)


def rank_section_changes(
    result: DocumentSectionChanges,
    query: str,
    top_k: int,
    before: list[ChunkRecord],
    after: list[ChunkRecord],
    *,
    score_gap_ratio: float = 0.72,
) -> DocumentSectionChanges:
    """Rank Evolution-Aware Merkle changes with subtree lexical evidence and score-gap calibration."""
    terms = set(_WORDS.findall(query.casefold())) - _STOP_WORDS
    if not terms:
        return result
    requested_kinds = {kind for kind, cue in _CHANGE_INTENTS.items() if cue.search(query)}

    def index(chunks: list[ChunkRecord]) -> dict[str, list[tuple[set[str], int | None, float]]]:
        rows: dict[str, list[tuple[set[str], int | None, float]]] = {}
        for chunk in chunks:
            if chunk.text_content and chunk.section_path:
                words = set(_WORDS.findall(chunk.text_content.casefold())) & terms
                if not words:
                    continue
                ancestors = _section_ancestors(chunk.section_path)
                for idx_a, anc in enumerate(ancestors):
                    # Direct section ownership scores 1.0; inherited ancestor context scores 0.85
                    # so specific leaf subsections outrank coarse container parents.
                    specificity = 1.0 if idx_a == len(ancestors) - 1 else 0.85
                    rows.setdefault(anc, []).append((words, chunk.page_num, specificity))
        return rows

    previous, current = index(before), index(after)
    # Compute IDF document frequency strictly once per chunk (avoiding ancestor multiplicity distortion)
    counts = Counter(
        word
        for chunk in (*before, *after)
        if chunk.text_content and chunk.section_path
        for word in (set(_WORDS.findall(chunk.text_content.casefold())) & terms)
    )
    weights = {term: 1.0 / math.sqrt(1 + counts[term]) for term in terms}

    def score(words: set[str]) -> float:
        return sum(weights[word] for word in sorted(words & terms))

    def best(rows: list[tuple[set[str], int | None, float]]) -> tuple[float, int | None]:
        return max(
            ((score(words) * spec, page) for words, page, spec in rows),
            key=lambda item: item[0],
            default=(0.0, None),
        )

    def ranked(change: SectionChange) -> tuple[float, SectionChange]:
        old_path = change.previous_section_path or change.section_path
        old_score, old_page = (
            best(previous.get(old_path, [])) if change.change_type != "added" else (0.0, None)
        )
        new_score, new_page = (
            best(current.get(change.section_path, [])) if change.change_type != "removed" else (0.0, None)
        )
        title_score = score(set(_WORDS.findall(f"{old_path} {change.section_path}".casefold())))
        # Reward two-sided evidence on moved/renamed changes while preserving single-sided add/remove
        body_score = max(old_score, new_score) + 0.35 * min(old_score, new_score)
        weight = 2.0 * title_score + body_score
        if requested_kinds:
            weight *= 2.0 if change.change_type in requested_kinds else 0.25

        updates: dict[str, int] = {}
        if change.change_type == "moved" and old_score > 0 and new_score > 0 and old_page and new_page and old_page != new_page:
            updates["page_a"] = old_page
            updates["page_b"] = new_page
        elif change.change_type == "renamed":
            if old_score > 0 and old_page is not None:
                updates["page_a"] = old_page
            if new_score > 0 and new_page is not None:
                updates["page_b"] = new_page
        elif change.change_type == "added" and new_score > 0 and new_page is not None:
            updates["page_b"] = new_page
        elif change.change_type == "removed" and old_score > 0 and old_page is not None:
            updates["page_a"] = old_page
        if updates:
            change = change.model_copy(update=updates)
        return weight, change

    ordered = sorted((ranked(change) for change in result.changes), key=lambda row: -row[0])
    if score_gap_ratio > 0.0:
        positive = [(w, ch) for w, ch in ordered if w > 0.0]
        if not positive:
            return result.model_copy(update={"changes": []})
        cutoff = positive[0][0] * score_gap_ratio
        selected = [ch for w, ch in positive[:top_k] if w >= cutoff]
        return result.model_copy(update={"changes": selected})
    return result.model_copy(update={"changes": [change for _, change in ordered[:top_k]]})
