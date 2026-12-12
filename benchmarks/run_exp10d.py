"""Blind lifecycle retrieval. Business dates remain in each indexed record."""

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from livingdocbench_sec_restatement import COLLECTION, _upsert, freeze_commit_clock
from prepare_exp10_lifecycle import verify
from run_stage0 import config

from deltarag.engine.service import DeltaRAGService

ROOT = Path(__file__).resolve().parent
VALID_FROM = datetime(1900, 1, 1, tzinfo=UTC)


def normalize(directory, version):
    data = (directory / (version["blob"] + ".md")).read_bytes()
    return "\n\n".join(
        f"# Cycle {cycle}\n\nRecord: " + json.dumps([cycle, str(start), str(end)])
        for cycle, (start, end, _) in verify(data, version).items()
        if isinstance(start, date) and isinstance(end, date)
    )


async def retrieve(service, question, arm):
    pit = arm == "pit"
    query = f"Cycle {question['cycle']} Record"
    result = await service.search(
        collection_name=COLLECTION,
        lineage_ids=[question["path"]],
        query=query,
        top_k=5,
        latency_mode="fast",
        temporal_mode="point_in_time" if pit else "latest",
        at_time=datetime.fromisoformat(question["valid_at"]).replace(tzinfo=UTC) if pit else None,
        at_tx_time=datetime.fromisoformat(question["known_at"]) if pit else None,
    )
    hits = []
    for hit in result.hits:
        chunk = hit.chunk
        if chunk.external_id != question["path"]:
            raise ValueError("Unexpected lineage")
        hits.append(
            {
                "version": chunk.version,
                "text": chunk.text_content,
                "section": chunk.section_path,
                "score": hit.final_score,
            }
        )
    return {"id": question["id"], "arm": arm, "query": query, "hits": hits}


async def run(service):
    questions, updates, rows = [], [], []
    for name, folder in (("exp10-lifecycle", "exp10"), ("exp10b", "exp10b")):
        manifest = json.loads((ROOT / "fixtures" / f"{name}.json").read_text())
        questions.extend(json.loads((ROOT / "evidence" / name / "questions.json").read_text()))
        for family in manifest["families"]:
            path = family["path"]
            for version in family["versions"]:
                content = normalize(ROOT / "datasets" / folder, version)
                with freeze_commit_clock(datetime.fromisoformat(version["recorded"])):
                    receipt = await _upsert(service, "incremental", path, path, content, VALID_FROM)
            summary = receipt.summary
            updates.append(
                {
                    "path": path,
                    "reused": summary.reused,
                    "total_new_units": summary.total_new_units,
                    "inserted": summary.inserted,
                    "expired": summary.expired,
                }
            )
    for question in questions:
        for arm in ("pit", "latest"):
            rows.append(await retrieve(service, question, arm))
    return {"rows": rows, "updates": updates}


async def main():
    with TemporaryDirectory() as directory:
        service = DeltaRAGService(config(Path(directory) / "index", "incremental"))
        await service.start()
        try:
            output = await run(service)
        finally:
            await service.stop()
    target = ROOT / "datasets" / "exp10d" / "raw.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x") as stream:
        stream.write(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
