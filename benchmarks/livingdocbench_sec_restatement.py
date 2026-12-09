"""Bitemporal probes for admitted SEC 10-K / 10-K/A restatements.

Both filings share the fiscal report day as valid time. Each filing's EDGAR
acceptance timestamp is the commit clock. The storage layer refuses a commit
time earlier than datetime.now, so the clock is frozen at acceptance_utc for
that upsert. formal_truth stays false. PDF ModDate is not used.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from livingdocbench_v2 import verify_pair
from run_stage0 import config
from stage0_checks import compare_snapshots, signature

from deltarag.engine import diff_engine
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord
from deltarag.storage import sqlite

COLLECTION = "sec-restatement"
ARMS = ("rebuild", "parse_cache", "incremental")
_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"(?i)</(p|div|h[1-6]|li|table|section|tr)>")
_BREAK = re.compile(r"(?i)<br\s*/?>")


def filing_paragraphs(raw: str) -> str:
    """Turn HTML into paragraphs. A table row stays on one line so cell text remains adjacent."""
    blocked = _BREAK.sub("\n", _BLOCK.sub("\n\n", raw))
    text = html.unescape(_TAG.sub(" ", blocked))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def report_day(value: str) -> datetime:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("report day must be YYYY-MM-DD")
    return datetime.fromisoformat(value + "T00:00:00+00:00")


def acceptance(value: str) -> datetime:
    if not value.endswith("Z"):
        raise ValueError("acceptance must be a Zulu timestamp")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))  # noqa: FURB162


@contextmanager
def freeze_commit_clock(moment: datetime):
    """Make both the diff engine and SQLite stamp this instant as tx time.

    CPython 3.12 does not allow patching datetime.now on the builtin class.
    The two modules that stamp tx time each hold their own datetime name.
    """
    if moment.tzinfo is None:
        raise ValueError("commit clock must be timezone-aware")

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    saved = (diff_engine.datetime, sqlite.datetime)
    diff_engine.datetime = Frozen
    sqlite.datetime = Frozen
    try:
        yield
    finally:
        diff_engine.datetime, sqlite.datetime = saved


def _visible(chunks: list[ChunkRecord], at_valid: datetime, at_tx: datetime) -> list[ChunkRecord]:
    chosen = []
    for chunk in chunks:
        if chunk.valid_from > at_valid:
            continue
        if chunk.valid_to is not None and chunk.valid_to <= at_valid:
            continue
        if chunk.tx_from is not None and chunk.tx_from > at_tx:
            continue
        if chunk.tx_to is not None and chunk.tx_to <= at_tx:
            continue
        chosen.append(chunk)
    return chosen


def _contains(chunks: list[ChunkRecord], needle: str) -> bool:
    folded = needle.casefold()
    if any(folded in (chunk.text_content or "").casefold() for chunk in chunks):
        return True
    joined = " ".join((chunk.text_content or "") for chunk in chunks).casefold()
    return folded in " ".join(joined.split())


def probe_versions(
    live: list[ChunkRecord],
    v1_hashes: set[str],
    v2_hashes: set[str],
    fact: dict[str, str],
    at_valid: datetime,
    known_original: datetime,
    known_amendment: datetime,
) -> dict[str, object]:
    before = _visible(live, at_valid, known_original)
    after = _visible(live, at_valid, known_amendment)
    superseded = v1_hashes - v2_hashes
    ghost_hashes = {chunk.exact_hash for chunk in after if chunk.exact_hash in superseded}
    return {
        "look_ahead": {
            "as_known_at": known_original.isoformat(),
            "visible_chunks": len(before),
            "previous_visible": _contains(before, fact["previous"]),
            "restated_visible": _contains(before, fact["restated"]),
        },
        "current": {
            "as_known_at": known_amendment.isoformat(),
            "visible_chunks": len(after),
            "restated_visible": _contains(after, fact["restated"]),
            "previous_visible": _contains(after, fact["previous"]),
            "superseded_v1_hashes_visible": len(ghost_hashes),
        },
    }


def summary_fields(summary) -> dict[str, object]:
    return {
        "reused": summary.reused,
        "shifted": summary.shifted,
        "inserted": summary.inserted,
        "expired": summary.expired,
        "total_new_units": summary.total_new_units,
        "pages_total": summary.pages_total,
        "pages_skipped": summary.pages_skipped,
        "reuse_ratio": summary.reuse_ratio,
        "llm_tokens_used": summary.llm_tokens_used,
        "embed_status": summary.embed_status,
        "write_amplification": (
            None if summary.total_new_units == 0
            else (summary.total_new_units - summary.reused) / summary.total_new_units
        ),
    }


async def lineage_chunks(storage, lineage_id: str) -> list[ChunkRecord]:
    """Rows from the bitemporal tables, including expired tx_to. Version snapshots omit it."""
    found = []
    for table, status in (
        ("chunks_active", "CURRENT"),
        ("chunks_staged", "STAGED"),
        ("chunks_history", "SUPERSEDED"),
    ):
        cursor = await storage.conn.execute(
            "SELECT c.*, l.title AS doc_title, l.external_id AS external_id "
            f"FROM {table} c JOIN doc_lineages l ON c.lineage_id = l.lineage_id "
            "WHERE c.lineage_id = ?",
            (lineage_id,),
        )
        found.extend(storage._row_to_chunk(row, status=status) for row in await cursor.fetchall())
    return found


async def _upsert(svc: DeltaRAGService, strategy: str, external_id: str, title: str, text: str, valid_from: datetime):
    if strategy != "rebuild":
        return await svc.upsert_text(
            collection_name=COLLECTION,
            external_id=external_id,
            title=title,
            text_content=text,
            source_format="md",
            valid_from=valid_from,
        )
    collection = await svc.ensure_collection(COLLECTION)
    with (
        patch.object(svc.embedder, "model_name", "stage0-rebuild-sentinel"),
        patch.object(svc.storage, "get_cached_embeddings", return_value={}),
        patch.object(svc.storage, "put_cached_embeddings", return_value=None),
        patch.object(svc.diff_engine, "_two_stage_evolution_align", return_value=({}, [])),
    ):
        return await svc.diff_engine.upsert(
            collection=collection,
            external_id=external_id,
            title=title,
            text_content=text,
            source_format="md",
            valid_from=valid_from,
        )


async def run_arm(directory: Path, strategy: str, pairs: list[dict], texts: dict[str, dict[str, str]]) -> dict:
    svc = DeltaRAGService(config(directory, strategy))
    await svc.start()
    rows = []
    try:
        for pair in pairs:
            doc_id = pair["doc_id"]
            valid = report_day(pair["report_date"])
            clocks = {
                "original": acceptance(pair["original"]["acceptance_utc"]),
                "amendment": acceptance(pair["amendment"]["acceptance_utc"]),
            }
            receipts = {}
            for role in ("original", "amendment"):
                with freeze_commit_clock(clocks[role]):
                    receipts[role] = await _upsert(
                        svc, strategy, doc_id, pair["registrant"], texts[doc_id][role], valid,
                    )
            snapshots = {}
            for receipt in receipts.values():
                snapshots[receipt.version] = await svc.storage.get_chunks_for_version(
                    receipt.lineage_id, receipt.version,
                )
            v1_rows = snapshots[receipts["original"].version]
            v2_rows = snapshots[receipts["amendment"].version]
            live = await lineage_chunks(svc.storage, receipts["amendment"].lineage_id)
            temporal = probe_versions(
                live,
                {chunk.exact_hash for chunk in v1_rows},
                {chunk.exact_hash for chunk in v2_rows},
                pair["fact"], valid, clocks["original"], clocks["amendment"],
            )
            rows.append({
                "doc_id": doc_id,
                "arm": strategy,
                "valid_from": valid.isoformat(),
                "valid_precision": "calendar_day_utc_midnight",
                "requested_tx": {role: clocks[role].isoformat() for role in clocks},
                "committed_at": {
                    role: receipts[role].committed_at.isoformat() for role in receipts
                },
                "clock_matches_acceptance": {
                    role: receipts[role].committed_at == clocks[role] for role in receipts
                },
                "versions": {role: receipts[role].version for role in receipts},
                "v1": summary_fields(receipts["original"].summary),
                "v2": summary_fields(receipts["amendment"].summary),
                "snapshot": Counter(signature(chunk) for chunk in v2_rows),
                **temporal,
            })
    finally:
        await svc.stop()
    return {"arm": strategy, "pairs": rows}


def arm_identity(results: dict[str, dict]) -> list[dict]:
    reference = {row["doc_id"]: row["snapshot"] for row in results["incremental"]["pairs"]}
    checks = []
    for arm, payload in results.items():
        if arm == "incremental":
            continue
        for row in payload["pairs"]:
            checks.append({
                "doc_id": row["doc_id"],
                "arm": arm,
                **compare_snapshots(f"{row['doc_id']}:{arm}", reference[row["doc_id"]], row["snapshot"]),
            })
    return checks


def load_admitted(fixture: Path, datasets: Path) -> tuple[list[dict], dict[str, dict[str, str]]]:
    import json

    payload = json.loads(fixture.read_text())
    if payload.get("formal_truth") is not False:
        raise ValueError("SEC restatement fixture must stay formal_truth false")
    pairs = payload["pairs"]
    texts: dict[str, dict[str, str]] = {}
    for pair in pairs:
        error = verify_pair(datasets, pair)
        if error:
            raise ValueError(f"{pair['doc_id']} failed verification: {error}")
        texts[pair["doc_id"]] = {}
        for role in ("original", "amendment"):
            raw = (datasets / pair[role]["path"]).read_text(errors="replace")
            texts[pair["doc_id"]][role] = filing_paragraphs(raw)
    return pairs, texts
