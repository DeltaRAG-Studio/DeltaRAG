"""Offline cross-domain checks. Run from repository root with PYTHONPATH=src."""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from benchmarks.exp9_encoder import REVISION, Encoder
from deltarag.config import DeltaRAGConfig
from deltarag.engine.evidence_gap import evidence_gaps
from deltarag.engine.service import DeltaRAGService
from deltarag.models import ChunkRecord, SearchHit
from deltarag.providers.mock import MockMultimodalEmbedder

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "benchmarks/fixtures/historical-transfer.json"
START = datetime(2020, 1, 1, tzinfo=UTC)
CHANGE = datetime(2021, 1, 1, tzinfo=UTC)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalize(text):
    return " ".join(text.split())


def sources():
    path = ROOT / "frontend/node_modules/.pnpm/dompurify@3.5.1/node_modules/dompurify/LICENSE-MPL"
    assert (
        digest(path.read_bytes())
        == "fab3dd6bdab226f1c08630b1dd917e11fcb4ec5e1e020e2c16f83a0a13863e85"
    )
    text = path.read_text()
    license_docs = {}
    for key in ["2.1", "2.2", "2.3", "2.4", "3.1", "3.2", "3.3", "3.4", "10.1", "10.2", "10.3"]:
        end = key.split(".")[0] + "." + str(int(key.split(".")[1]) + 1)
        body = text.split("\n" + key + ". ", 1)[1].split("\n" + end + ". ", 1)[0]
        parts = re.split(r"\n\n(?=\([a-z]\))", body)
        license_docs[key] = key + " " + "\n\n".join(map(normalize, parts))
    manuals = {}
    for name in ["cut", "paste", "sort", "uniq"]:
        raw = subprocess.check_output(["mandoc", "-Tascii", f"/usr/share/man/man1/{name}.1"])
        text = subprocess.check_output(["col", "-b"], input=raw).decode()
        title = text.split("\nNAME\n")[1].split("\n\n")[0]
        desc = text.split("\nDESCRIPTION\n")[1].split("\n\n")[0]
        manuals[name] = normalize(title + " " + desc)
    return {"license": license_docs, "manual": manuals}


def finance():
    archive = json.loads((ROOT / "paper/coverage-results.json").read_text())
    raw = (ROOT / "benchmarks/datasets/financebench/test.json").read_bytes()
    assert digest(raw) == archive["source"]
    qs = json.loads(raw)
    pool = sorted({(e["doc_name"], e["evidence_text"]) for q in qs for e in q["evidence"]})
    counts = Counter()
    for q, r in zip(qs, archive["rows"], strict=True):
        assert q["financebench_id"] == r["id"]
        for method in ["dense", "fusion"]:
            indices = r[method][:4]
            hits = [
                SearchHit.model_construct(
                    chunk=ChunkRecord.model_construct(text_content=pool[i][1], modality="text")
                )
                for i in indices
            ]
            full = set(r["gold"]) <= set(indices)
            warned = bool(evidence_gaps(q["question"], hits))
            counts[f"{method}_complete_{full}_warning_{warned}"] += 1
    return dict(counts)


async def evaluate(folder, domain, docs, questions):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(folder / (domain + ".db"))
    cfg.storage.cas_dir = str(folder / domain)
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.lab.historical_evidence_warnings = True
    svc = DeltaRAGService(cfg)
    await svc.start()
    rows = []
    try:
        for date in (START, CHANGE):
            for name, text in docs.items():
                rec = await svc.upsert_text(
                    collection_name="default",
                    external_id=name + ".md",
                    text_content=text,
                    valid_from=date,
                )
            if date == START:
                early = rec.committed_at
        for query, gold in questions:
            assert all(t in normalize(" ".join(docs.values())).lower() for t in gold), gold
            row = {"query": query, "targets": len(gold)}
            for arm, bind, select, valid, tx in [
                ("original", False, False, CHANGE, rec.committed_at),
                ("bound", True, False, CHANGE, rec.committed_at),
                ("selected", True, True, CHANGE, rec.committed_at),
                ("past", True, True, START, rec.committed_at),
                ("prior", True, True, CHANGE, early),
            ]:
                cfg.lab.snapshot_citation_binding = bind
                cfg.lab.clause_evidence_selection = select
                result = await svc.search(
                    collection_name="default",
                    query=query,
                    temporal_mode="point_in_time",
                    latency_mode="fast",
                    top_k=4,
                    tree_boost_enabled=False,
                    historical_tree_boost=False,
                    at_time=valid,
                    at_tx_time=tx,
                )
                assert result.hits and not result.degradations, result.degradations
                chunks = [h.chunk for h in result.hits]
                target = 1 if arm in ("past", "prior") else 2
                row[arm] = {
                    "ids": [digest(c.text_content.encode())[:16] for c in chunks],
                    "wrong": sum(c.version != target for c in chunks),
                    "selected": any(h.rerank_score is not None for h in result.hits),
                    "complete": all(
                        any(t in normalize(c.text_content).lower() for c in chunks) for t in gold
                    )
                    if gold
                    else None,
                    "warning": result.evidence_gaps,
                }
            rows.append(row)
    finally:
        await svc.stop()
    return rows


async def main():
    os.environ.update(HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    import torch

    torch.set_num_threads(4)
    assert (
        digest(FIX.read_bytes())
        == "7f80754291ea1c5dbfbd676a891c882beed5fb67426859cff5394f4ee2a8eadc"
    )
    questions = json.loads(FIX.read_text())
    datasets = sources()
    model = Encoder(device="cpu")
    cache = {}

    async def embed(self, items):
        texts = [item.text for item in items]
        new = list(dict.fromkeys(t for t in texts if t not in cache))
        if new:
            cache.update(zip(new, model.encode(new).tolist(), strict=True))
        return [cache[t] for t in texts]

    report = {"revision": REVISION, "finance": finance(), "queries": digest(FIX.read_bytes())}
    print(report, flush=True)
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(MockMultimodalEmbedder, "embed_items", embed),
    ):
        for domain, docs in datasets.items():
            rows = await evaluate(Path(tmp), domain, docs, questions[domain])
            report[domain] = {
                "sources": {k: digest(v.encode()) for k, v in docs.items()},
                "rows": rows,
            }
            for arm in ("original", "bound", "selected", "past", "prior"):
                print(
                    domain,
                    arm,
                    Counter(
                        (r["targets"], r[arm]["complete"], bool(r[arm]["warning"])) for r in rows
                    ),
                    "wrong",
                    sum(r[arm]["wrong"] for r in rows),
                    "selected",
                    sum(r[arm]["selected"] for r in rows),
                    flush=True,
                )
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
