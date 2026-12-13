"""Conservative exact lookup for one document at a fixed pair of clocks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from deltarag.models import ChunkRecord, CollectionInfo, DocLineage
from deltarag.storage.base import StorageBackend
from deltarag.storage.bitemporal import ensure_utc

# Overflow means unknown uniqueness, never truncate and claim an exact match.
MAX_FACTS = 512
_IDENTIFIER = re.compile(
    r"(?:(?:cycle|version|model|article|section|clause|table|型号|版本|条款|章节|表)\s*)?"
    r"(?=[^\s]*[0-9])[A-Za-z0-9][A-Za-z0-9._+/-]{0,63}(?:\s+record)?",
    re.IGNORECASE,
)


def identifier(query: str) -> str | None:
    value = query.strip()
    if re.fullmatch(
        r"(?:Cycle|Model|型号) (?:[A-Za-z][A-Za-z-]{0,30} ){1,4}[0-9][A-Za-z0-9.+_-]{0,31}(?: Record)?",
        value,
    ):
        return value.removesuffix(" Record")
    if not _IDENTIFIER.fullmatch(value):
        return None
    return re.sub(r"\s+record$", "", value, flags=re.IGNORECASE)


def unique_exact(key: str, facts: list[ChunkRecord]) -> ChunkRecord | None:
    # Do not fold case or discard punctuation on identifiers.
    matches = [c for c in facts if c.section_path.rsplit(" > ", 1)[-1] == key]
    if len(matches) != 1:
        return None
    chunk = matches[0]
    if (
        chunk.modality != "text"
        or not chunk.text_content.strip()
        or chunk.needs_visual_verification
    ):
        return None
    return chunk


@dataclass
class VisibleDocument:
    facts: list[ChunkRecord]
    version: int
    members: dict[str, ChunkRecord]

    def binding(self, c: ChunkRecord) -> int | None:
        member = self.members.get(c.chunk_id)
        if member is None or c.version >= self.version:
            return None
        fields = (
            "lineage_id",
            "collection_id",
            "anchor_id",
            "modality",
            "exact_hash",
            "text_content",
            "section_path",
            "page_num",
            "bbox",
            "blob_uri",
        )
        if all(getattr(c, k) == getattr(member, k) for k in fields):
            return self.version
        return None


async def visible_document(
    storage: StorageBackend,
    collection: CollectionInfo,
    scope: str,
    valid: datetime,
    tx: datetime,
    *,
    strict: bool,
    bind: bool,
) -> VisibleDocument | None:
    valid, tx = ensure_utc(valid), ensure_utc(tx)
    doc = None
    try:
        UUID(scope)
    except ValueError:
        pass
    else:
        doc = await storage.get_lineage(scope)
        if doc and (doc.collection_id != collection.collection_id or doc.lineage_id != scope):
            doc = None
    if not strict:
        external = await storage.get_lineage_by_external_id(collection.collection_id, scope)
        if doc and external and doc.lineage_id != external.lineage_id:
            return None
        doc = doc or external
    if doc is None or doc.collection_id != collection.collection_id:
        return None
    facts = await storage.get_lineage_chunks_at(doc.lineage_id, valid, tx, limit=MAX_FACTS + 1)
    if (
        not facts
        or len(facts) > MAX_FACTS
        or any(
            c.collection_id != collection.collection_id or c.lineage_id != doc.lineage_id
            for c in facts
        )
    ):
        return None
    if not bind:
        return VisibleDocument(facts, max(c.version for c in facts), {})
    return await bind_snapshot(storage, doc, facts, valid, tx)


async def bind_snapshot(
    storage: StorageBackend, doc: DocLineage, facts: list[ChunkRecord],
    valid: datetime, tx: datetime,
) -> VisibleDocument:
    """Check the complete visible set before any section filtering or relabeling."""
    origin = max(c.version for c in facts)
    fallback = VisibleDocument(facts, origin, {})
    if len(facts) > MAX_FACTS or any(
        c.lineage_id != doc.lineage_id or c.collection_id != doc.collection_id for c in facts
    ):
        return fallback
    valid, tx = ensure_utc(valid), ensure_utc(tx)
    version = origin
    if doc.current_version > origin:
        # A revision can reuse every chunk, leaving no new fact to date it.
        version = max(origin, await storage.snapshot_version_number(doc.lineage_id, valid, tx) or 0)
    members = {}
    if any(c.version < version for c in facts):
        snapshot = await storage.get_version(doc.lineage_id, version)
        if (
            snapshot
            and snapshot.committed_at <= tx
            and (not snapshot.valid_from or snapshot.valid_from <= valid)
            and (not snapshot.valid_to or valid < snapshot.valid_to)
        ):
            visible = {c.chunk_id for c in facts}
            rows = await storage.get_chunks_for_version(doc.lineage_id, version)
            if len(rows) == len(visible) == len(facts) and {c.chunk_id for c in rows} == visible:
                members = {c.chunk_id: c for c in rows}
    if not members:
        return fallback
    return VisibleDocument(facts, version, members)
