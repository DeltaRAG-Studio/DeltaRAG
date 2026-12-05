"""Versioned acceptance checks and independent snapshot comparison."""

import asyncio
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

from stage0_corpus import DELETED, DOCUMENT, FUTURE, MOVED, NEW, OLD, PROTECTED, Revision

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord, DiffReceipt, SearchHit

COLLECTION = "default"
VALID_START = datetime(2001, 1, 1, tzinfo=UTC)
FUTURE_START = datetime(2099, 1, 1, tzinfo=UTC)
MICROSECOND = timedelta(microseconds=1)


def check(name: str, passed: bool, **details: Any) -> dict[str, Any]:
    return {"case": name, "passed": passed, **details}


def signature(chunk: ChunkRecord) -> tuple:
    return (
        chunk.page_num,
        chunk.modality,
        chunk.section_path,
        chunk.exact_hash,
        chunk.text_content,
        tuple(chunk.bbox.model_dump().values()) if chunk.bbox is not None else None,
    )


def compare_snapshots(name: str, reference: Counter, actual: Counter) -> dict[str, Any]:
    missing, extra = reference - actual, actual - reference

    def samples(diff: Counter) -> list[dict]:
        return [
            {"page": v[0], "modality": v[1], "section": v[2], "text": v[4][:170], "count": n}
            for v, n in sorted(diff.items(), key=lambda row: repr(row[0]))[:5]
        ]

    return check(
        name,
        not missing and not extra,
        missing_count=sum(missing.values()),
        extra_count=sum(extra.values()),
        missing=samples(missing),
        extra=samples(extra),
    )


def source_checks(revision: Revision, chunks: list[ChunkRecord]) -> list[dict]:
    results = []
    for marker, expected_page in revision.anchors:
        pages = sorted(
            {c.page_num for c in chunks if marker in c.text_content and c.page_num is not None}
        )
        results.append(
            check(
                f"{revision.name}: source {marker}",
                pages == [expected_page],
                expected_pages=[expected_page],
                actual_pages=pages,
            )
        )
    for marker in revision.absent:
        pages = [c.page_num for c in chunks if marker in c.text_content]
        results.append(check(f"{revision.name}: removed {marker}", not pages, actual_pages=pages))
    return results


async def search(
    service: DeltaRAGService,
    marker: str,
    *,
    valid: datetime | None = None,
    recorded: datetime | None = None,
    external_id: str = DOCUMENT,
) -> list[SearchHit]:
    result = await service.search(
        collection_name=COLLECTION,
        query=marker,
        top_k=10,
        latency_mode="fast",
        temporal_mode="point_in_time" if valid is not None else "latest",
        at_time=valid,
        at_tx_time=recorded,
        lineage_ids=[external_id],
    )
    return [hit for hit in result.hits if hit.chunk.external_id == external_id]


def occurrence(
    name: str,
    hits: list[SearchHit],
    required: str,
    *,
    page: int | None = None,
    forbidden: str | None = None,
) -> dict:
    pages = sorted({h.chunk.page_num or 0 for h in hits if required in h.chunk.text_content})
    leaked = bool(forbidden and any(forbidden in h.chunk.text_content for h in hits))
    return check(
        name,
        (pages == [page] if page is not None else bool(pages)) and not leaked,
        required=required,
        expected_page=page,
        actual_pages=pages,
        forbidden=forbidden,
        leaked=leaked,
    )


async def archive_checks(
    service: DeltaRAGService,
    receipts: list[DiffReceipt],
    tx_before_archive: datetime,
) -> list[dict]:
    results = []
    initial, edited, moved, _removed, scheduled = receipts
    hits = await search(service, "ORCHIDLIMIT")
    results.append(occurrence("latest: amended clause", hits, NEW, page=3, forbidden=OLD))
    hits = await search(service, DELETED)
    results.append(
        check("latest: removed page absent", not any(DELETED in h.chunk.text_content for h in hits))
    )
    hits = await search(service, "ORCHIDLIMIT", valid=edited.valid_from - MICROSECOND)
    results.append(occurrence("valid time: just before boundary", hits, OLD, page=2, forbidden=NEW))
    hits = await search(service, "ORCHIDLIMIT", valid=edited.valid_from)
    results.append(occurrence("valid time: at boundary", hits, NEW, page=2, forbidden=OLD))
    hits = await search(service, MOVED, valid=initial.valid_from)
    results.append(occurrence("history: original citation", hits, MOVED, page=3))
    hits = await search(service, MOVED, valid=moved.valid_from)
    results.append(occurrence("history: moved citation", hits, MOVED, page=5))
    hits = await search(service, FUTURE)
    results.append(
        check(
            "latest: staged content absent",
            scheduled.staged and not any(FUTURE in h.chunk.text_content for h in hits),
        )
    )
    hits = await search(service, FUTURE, valid=FUTURE_START)
    results.append(occurrence("valid time: staged effective boundary", hits, FUTURE, page=52))

    await service.delete_document(collection_name=COLLECTION, external_id=DOCUMENT)
    hits = await search(service, "ORCHIDLIMIT")
    results.append(check("archive: latest excludes document", not hits, returned=len(hits)))
    hits = await search(service, MOVED, valid=initial.valid_from, recorded=tx_before_archive)
    results.append(occurrence("archive: audit retains original citation", hits, MOVED, page=3))
    hits = await search(service, FUTURE, valid=FUTURE_START)
    results.append(
        check(
            "archive: future schedule cancelled",
            not any(FUTURE in h.chunk.text_content for h in hits),
        )
    )

    await service.delete_document(
        collection_name=COLLECTION,
        external_id=DOCUMENT,
        hard_delete=True,
    )
    hits = await search(service, MOVED, valid=initial.valid_from, recorded=tx_before_archive)
    lineage = await service.get_document_by_external_id(COLLECTION, DOCUMENT)
    results.append(check("hard delete: history and lineage removed", not hits and lineage is None))
    hits = await search(service, PROTECTED, external_id="canary.md")
    results.append(occurrence("other document survives all mutations", hits, PROTECTED))
    return results


async def retroactive_checks(service: DeltaRAGService) -> list[dict]:
    external_id = "retroactive.md"
    args = {"collection_name": COLLECTION, "external_id": external_id}
    original = await service.upsert_text(
        **args,
        text_content="# Admission\n\nCARMINERULE 30 days for an application.",
        valid_from=VALID_START,
    )
    boundary = VALID_START + timedelta(days=1)
    end = boundary + timedelta(days=1)
    await service.upsert_text(
        **args,
        text_content="# Admission\n\nCARMINERULE 60 days for an application.",
        valid_from=boundary,
        valid_to=end,
    )
    expected = [
        ("before correction: transaction time", boundary, original.committed_at, "30"),
        ("current belief: retroactive correction", boundary, None, "60"),
        ("current belief: finite correction ends", end, None, "30"),
    ]
    checks = []
    for name, valid, recorded, number in expected:
        hits = await search(
            service, "CARMINERULE", valid=valid, recorded=recorded, external_id=external_id
        )
        other = "60" if number == "30" else "30"
        checks.append(
            occurrence(name, hits, f"CARMINERULE {number}", forbidden=f"CARMINERULE {other}")
        )
    return checks


async def recovery_probe(cfg: DeltaRAGConfig) -> list[dict]:
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        with patch.object(
            svc.embedder, "embed_items", side_effect=RuntimeError("stage0 outage")
        ) as fail:
            await svc.upsert_text(
                collection_name=COLLECTION,
                external_id="recovery.md",
                text_content="# Recovery\n\nVERMILIONRECOVERY identifies this pending document.",
                async_embed=True,
            )
            await asyncio.gather(*svc.diff_engine._bg_tasks)
        failed_calls = fail.await_count
    finally:
        await svc.stop()
    svc = DeltaRAGService(cfg)
    await svc.start()
    try:
        deadline = time.monotonic() + 1.5
        has_stored_vec = False
        while True:
            response = await svc.search(
                collection_name=COLLECTION,
                query="VERMILIONRECOVERY",
                latency_mode="fast",
            )
            hits = [h for h in response.hits if "VERMILIONRECOVERY" in h.chunk.text_content]
            status = next((h.chunk.embed_status for h in hits if h.bm25_score is not None), None)
            ln = await svc.get_document_by_external_id(COLLECTION, "recovery.md")
            stored_chunks = (
                await svc.storage.get_active_chunks_for_lineage(ln.lineage_id) if ln else []
            )
            has_stored_vec = any(
                "VERMILIONRECOVERY" in c.text_content and c.embedding is not None
                for c in stored_chunks
            )
            dense = any(h.vector_score is not None for h in hits) and has_stored_vec
            if (status == "READY" and dense) or time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.05)
        # Also verify scoped retrieval NEVER fabricates vector_score on a vectorless PENDING document
        with patch.object(
            svc.embedder, "embed_items", side_effect=RuntimeError("stage0 scoped outage")
        ):
            await svc.upsert_text(
                collection_name=COLLECTION,
                external_id="pending_scoped.md",
                text_content="# Pending Scoped\n\nCOBALTUNEMBEDDED stays pending without a vector.",
                async_embed=True,
            )
            await asyncio.gather(*svc.diff_engine._bg_tasks)
        scoped = await search(svc, "COBALTUNEMBEDDED", external_id="pending_scoped.md")
        pending_ln = await svc.get_document_by_external_id(COLLECTION, "pending_scoped.md")
        pending_stored = (
            await svc.storage.get_active_chunks_for_lineage(pending_ln.lineage_id)
            if pending_ln
            else []
        )
        stored_vec_by_id = {c.chunk_id: (c.embedding is not None) for c in pending_stored}
        synthetic_score = any(
            h.vector_score is not None and not stored_vec_by_id.get(h.chunk.chunk_id, False)
            for h in scoped
        )
        return [
            check(
                "async failure: recovered after provider restoration and restart",
                failed_calls == 1 and status == "READY" and dense,
                failed_calls=failed_calls,
                lexical_hit=status is not None,
                embed_status=status,
                dense_hit=dense,
                stored_vector=has_stored_vec,
                observation_seconds=1.5,
            ),
            check(
                "scoped retrieval: no vector score without a stored embedding",
                not synthetic_score,
                synthetic_score=synthetic_score,
            ),
        ]
    finally:
        await svc.stop()
