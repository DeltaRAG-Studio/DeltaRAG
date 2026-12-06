"""Run an annotated long-document navigation benchmark across five PDF revisions."""

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from statistics import quantiles
from tempfile import TemporaryDirectory
from unittest.mock import patch

from run_stage0 import config, upsert
from stage0_checks import COLLECTION, FUTURE_START, VALID_START
from stage0_corpus import DELETED, FUTURE, INSERTED, MOVED, NEW, OLD, TABLE, controlled_revisions

from deltarag.engine.service import DeltaRAGService

# Versions are zero-based here. Locations come from the controlled PDF specification.
CASES = (
    (0, "What is the 30-day ORCHIDLIMIT?", OLD, "Operations section 2", 2),
    (0, "Where is the COPPERANCHOR recovery checkpoint?", MOVED, "Operations section 3", 3),
    (0, "Find the AMBERRETIRED review procedure.", DELETED, "Operations section 6", 6),
    (1, "What is the 60-day ORCHIDLIMIT?", NEW, "Operations section 2", 2),
    (
        2,
        "Where did the COPPERANCHOR recovery checkpoint move?",
        MOVED,
        "Recovery and continuity",
        5,
    ),
    (
        2,
        "Find the inserted JUNIPERINSERT approval checkpoint.",
        INSERTED,
        "Operations section 51",
        2,
    ),
    (2, "Find the INDIGOTABLECELL allocation number.", TABLE, "Operations section 9", 11),
    (
        3,
        "In which chapter is the COPPERANCHOR checkpoint after deletion?",
        MOVED,
        "Recovery and continuity",
        5,
    ),
    (3, "What is the INDIGOTABLECELL value after deletion?", TABLE, "Operations section 9", 10),
    (
        4,
        "Where is the MAGENTAFUTURE approval checkpoint when it takes effect?",
        FUTURE,
        "Operations section 52",
        52,
    ),
)


async def run(args):
    rows = []
    with TemporaryDirectory(prefix="deltarag-revision-nav-") as temp:
        root = Path(temp)
        svc = DeltaRAGService(config(root / "store", "incremental"))
        revisions = controlled_revisions(root / "pdfs", rename_sections=True)
        dates = [VALID_START + timedelta(days=i) for i in range(4)] + [FUTURE_START]
        await svc.start()
        try:
            with patch("deltarag.parsers.docling_parser.is_docling_installed", return_value=False):
                receipts = [
                    await upsert(svc, "incremental", revision.path, date)
                    for revision, date in zip(revisions, dates, strict=True)
                ]
            scheduled = receipts[-1]
            if not scheduled.staged or scheduled.summary.pages_skipped == 0:
                raise AssertionError("The scheduled revision did not reuse unchanged pages")
            for version, query, evidence, section, page in CASES:
                source = receipts[version]
                snapshot = {"at_time": dates[version], "at_tx_time": receipts[-1].committed_at}
                tree = await svc.browse_doc_tree(
                    collection_name=COLLECTION, lineage_id=source.lineage_id, **snapshot
                )
                evidence_paths = sorted(
                    {
                        chunk["section_path"]
                        for chunk in tree["chunks"]
                        if evidence.casefold() in " ".join(chunk["text_content"].casefold().split())
                    }
                )
                indexed = any(
                    evidence.casefold() in " ".join(chunk["text_content"].casefold().split())
                    and page == chunk["page_num"]
                    for chunk in tree["chunks"]
                )
                if tree["version"] != source.version:
                    raise AssertionError((source.version, query, tree["version"]))
                row = {
                    "version": source.version,
                    "query": query,
                    "section": section,
                    "page": page,
                    "evidence_at_expected_page_in_index": indexed,
                    "indexed_evidence_paths": evidence_paths,
                }
                for boost in (False, True) if len(rows) % 2 == 0 else (True, False):
                    response = await svc.search(
                        collection_name=COLLECTION,
                        query=query,
                        temporal_mode="point_in_time",
                        latency_mode="fast",
                        top_k=5,
                        historical_tree_boost=boost,
                        **snapshot,
                    )
                    visible = {chunk["chunk_id"] for chunk in tree["chunks"]}
                    assert all(hit.chunk.chunk_id in visible for hit in response.hits)
                    hits = [hit.chunk for hit in response.hits]
                    row["on" if boost else "off"] = {
                        "section": any(section in hit.section_path for hit in hits),
                        "page": any(
                            hit.page_num == page and section in hit.section_path for hit in hits
                        ),
                        "evidence": any(evidence in hit.text_content for hit in hits),
                        "latency_ms": response.timings.total_ms,
                    }
                rows.append(row)
            before = await svc.search(
                collection_name=COLLECTION,
                query=FUTURE,
                temporal_mode="point_in_time",
                at_time=FUTURE_START - timedelta(seconds=1),
                historical_tree_boost=True,
            )
            assert all(FUTURE not in hit.chunk.text_content for hit in before.hits)
        finally:
            await svc.stop()
    summary = {}
    for mode in ("off", "on"):
        summary[mode] = {
            metric: sum(row[mode][metric] for row in rows)
            for metric in ("section", "page", "evidence")
        }
        summary[mode]["p95_ms"] = quantiles(
            [row[mode]["latency_ms"] for row in rows], n=20, method="inclusive"
        )[-1]
    args.output.write_text(
        json.dumps(
            {
                "metrics": summary,
                "cases": rows,
                "scheduled_pages": scheduled.summary.pages_total,
                "scheduled_pages_skipped": scheduled.summary.pages_skipped,
            },
            indent=2,
        )
        + "\n"
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(run(parser.parse_args()))
