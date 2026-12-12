"""Bounded explicit definitions, resolved only inside the selected document snapshot."""

from __future__ import annotations

import re
from collections import defaultdict

from deltarag.models import ChunkRecord, SearchHit, TermEvidence

_LINE = re.compile(
    r'^[“"「]?([A-Za-z][A-Za-z0-9 -]{1,64}?|[\u3400-\u9fff]{2,24})[”"」]?'
    r"(?:\s*[(（]([A-Z]{2,10})[)）])?(?:\s+(?:means|refers to|is defined as)\s+|\s*(?:是指|指的是|定义为|[:：])\s*)(.{3,600})$"
)


def definitions(rows: list[ChunkRecord]):
    found = defaultdict(list)
    for row in rows:
        if row.modality != "text" or row.needs_visual_verification:
            continue
        for line in row.text_content[:4096].splitlines():
            match = _LINE.fullmatch(line.strip())
            if not match:
                continue
            name, alias, meaning = match.groups()
            if (
                (":" in line or "：" in line)
                and not re.search(
                    r"definition|glossary|术语|定义|定義", row.section_path, re.IGNORECASE
                )
                and not alias
            ):
                continue
            key = name.strip().casefold()
            found[key].append((row, meaning.strip(), False))
            if alias and alias == "".join(w[0] for w in name.split()).upper():
                found[alias].append((row, meaning.strip(), True))
    return {key: entries[0] for key, entries in found.items() if len(entries) == 1}


def mentioned(key, alias, text):
    if not key.isascii():
        return key in text
    return (
        re.search(
            r"(?<![A-Za-z0-9_])" + re.escape(key) + r"(?![A-Za-z0-9_])",
            text if alias else text.casefold(),
        )
        is not None
    )


def refresh(before, after):
    if not before or len(before) > 4096 or len(after) > 4096:
        return {}
    old, new = definitions(before), definitions(after)
    unchanged = {c.exact_hash for c in before if c.modality == "text"}
    changes = {}
    for key in sorted(old.keys() | new.keys())[:256]:
        source, meaning, alias = new.get(key) or old[key]
        # Acronym-only dependencies are meaningful only when explicitly defined in both revisions.
        if alias and (key not in old or key not in new):
            continue
        if key in old and key in new and " ".join(old[key][1].split()) == " ".join(meaning.split()):
            continue
        affected = [
            c.chunk_id
            for c in after
            if c.exact_hash in unchanged
            and c.chunk_id != source.chunk_id
            and mentioned(key, alias, c.text_content)
        ]
        if affected:
            changes[key] = affected[:128]
        if len(changes) >= 32:
            break
    return changes


async def annotate(storage, hits: list[SearchHit], valid, known):
    snapshots = {}
    for hit in hits:
        c = hit.chunk
        if c.modality != "text":
            continue
        if c.lineage_id not in snapshots:
            if len(snapshots) >= 5:
                continue
            facts = await storage.get_lineage_chunks_at(c.lineage_id, valid, known, limit=513)
            if len(facts) > 512 or any(
                x.collection_id != c.collection_id or x.lineage_id != c.lineage_id for x in facts
            ):
                facts = []
            snapshots[c.lineage_id] = ({x.chunk_id for x in facts}, definitions(facts))
        members, terms = snapshots[c.lineage_id]
        if c.chunk_id not in members:
            continue
        for key, (source, meaning, alias) in list(terms.items())[:256]:
            if source.chunk_id == c.chunk_id or not mentioned(key, alias, c.text_content):
                continue
            hit.definitions.append(
                TermEvidence(
                    term=key,
                    definition=meaning,
                    chunk_id=source.chunk_id,
                    version=source.version,
                    section_path=source.section_path,
                    page_num=source.page_num,
                )
            )
            if len(hit.definitions) >= 3:
                break
