"""Run with PYTHONPATH=paper:src .venv/bin/python -m benchmarks.clause_replay.

Requires the local paper checkout, private IRPR input and cached BGE-M3.
Each arm uses a fresh temporary database. No paper archives are overwritten.
"""

import asyncio
import tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch


async def run(enabled: bool):
    import section_service as service

    configure = service.config
    search = service.DeltaRAGService.search
    applied = 0
    warnings = []

    def config(*args, **kwargs):
        cfg = configure(*args, **kwargs)
        cfg.lab.clause_evidence_selection = enabled
        cfg.lab.historical_evidence_warnings = True
        return cfg

    async def observe(self, **kwargs):
        nonlocal applied
        response = await search(self, **kwargs)
        if any(note.code == "rerank_failed" for note in response.degradations):
            raise RuntimeError("Unexpected reranking failure")
        applied += any(hit.rerank_score is not None for hit in response.hits)
        warnings.append(response.evidence_gaps)
        return response

    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(service, "config", config),
        patch.object(service.DeltaRAGService, "search", observe),
    ):
        result = await service.audit(service.docs(), Path(tmp) / "db", bind=True)
    warning_counts = Counter(
        (len(row["gold"]), bool(gaps))
        for row, gaps in zip(result["searches"], warnings, strict=True)
    )
    print(f"enabled={enabled}, selected={applied}, warnings_by_target_count={warning_counts}")
    return result["searches"]


def complete(row):
    hits = row["hits"]
    if len(hits) != 4 or any(
        not h["in_snapshot"] or not h["expected"] == h["version"] == h["receipt"] for h in hits
    ):
        raise ValueError(f"Invalid evidence for {row['date']} / {row['id']}")
    return set(row["gold"]) <= set().union(*(h["covered"] for h in hits))


async def main():
    before = await run(False)
    after = await run(True)
    counts = Counter()
    for a, b in zip(before, after, strict=True):
        if any(a[k] != b[k] for k in ("date", "id", "gold")):
            raise ValueError("Unpaired query")
        old, new = complete(a), complete(b)
        if not a["gold"]:
            counts["no_target_with_candidates"] += 1
        else:
            counts[f"targets={len(a['gold'])}, before={old}, after={new}"] += 1
    print(dict(counts))


if __name__ == "__main__":
    asyncio.run(main())
