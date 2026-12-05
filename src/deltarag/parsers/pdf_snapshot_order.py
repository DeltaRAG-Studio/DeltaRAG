"""Keep PDF reading order across version snapshots and incremental page reuse."""

from __future__ import annotations

import json
from collections import defaultdict

from deltarag.models import ChunkRecord
from deltarag.parsers.page_skip import parse_page_manifest


def record_pdf_chunk_order(
    fingerprints: dict[str, str], chunks: list[ChunkRecord]
) -> dict[str, str]:
    ids_by_page: dict[str, list[str]] = defaultdict(list)
    for chunk in chunks:
        if chunk.page_num is not None:
            ids_by_page[str(chunk.page_num)].append(chunk.chunk_id)
    result = fingerprints.copy()
    for page, ids in ids_by_page.items():
        if page in result:
            manifest = parse_page_manifest(result[page])
            manifest["chunk_order"] = ids
            result[page] = json.dumps(manifest, ensure_ascii=False)
    return result


def order_reusable_chunks(
    chunks: list[ChunkRecord] | None,
    reused_pages: dict[int, int],
    fingerprints: dict[str, str] | None,
) -> list[ChunkRecord] | None:
    if not chunks or not reused_pages or not fingerprints:
        return chunks
    for_page: dict[int, dict[str, int]] = {}
    for page in set(reused_pages.values()):
        ids = parse_page_manifest(fingerprints.get(str(page), "")).get("chunk_order")
        if ids:
            for_page[page] = {chunk_id: index for index, chunk_id in enumerate(ids)}
    if not for_page:
        return chunks

    def position(chunk: ChunkRecord) -> tuple[int, int]:
        page = chunk.page_num or 0
        positions = for_page.get(page, {})
        return page, positions.get(chunk.chunk_id, len(positions))

    return sorted(chunks, key=position)
