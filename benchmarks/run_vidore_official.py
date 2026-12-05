"""ColPali / ViDoRe protocol on the full official tatdqa_test split.

Dataset: HuggingFace vidore/tatdqa_test, all 1,663 test rows.
Task: retrieve the labeled financial-report page from the unique-page corpus.
Metric: nDCG@5, Recall@1, MRR@5 (the ViDoRe / ColPali page-retrieval metrics).
Ingestion: page image only. No OCR, no text extraction, no LLM tokens.
Retriever: the configured DeltaRAG vision embedder, fast mode, no reranker.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks"))

from run_benchmarks import dedupe_doc_ids, make_isolated_service, summarize_metrics

from deltarag.config import load_config
from deltarag.engine.service import DeltaRAGService
from deltarag.models import TocNode
from deltarag.parsers.base import ParsedUnit, ParseResult

DATA_DIR = ROOT / "benchmarks" / "datasets" / "vidore_tatdqa_full"
MANIFEST = DATA_DIR / "manifest.json"
RUN_DIR = ROOT / "benchmarks" / "runs" / "vidore_official"
ROWS_URL = (
    "https://datasets-server.huggingface.co/rows"
    "?dataset=vidore/tatdqa_test&config=default&split=test&offset={offset}&length={length}"
)


def _doc_id(filename: str, page: str) -> str:
    return f"{Path(filename).stem}_p{page}"


async def download_official(client: httpx.AsyncClient) -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    img_dir = DATA_DIR / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    pages: dict[str, dict[str, Any]] = {}
    queries: list[dict[str, Any]] = []
    if MANIFEST.exists():
        existing = json.loads(MANIFEST.read_text(encoding="utf-8"))
        pages = {p["doc_id"]: p for p in existing.get("pages", [])}
        queries = list(existing.get("queries", []))
        if existing.get("complete") and len(queries) >= 1663:
            print(f"[ViDoRe] official split already on disk: {len(pages)} pages, {len(queries)} queries")
            return existing

    seen_q = {q["query_id"] for q in queries}
    offset = int(existing["next_offset"]) if MANIFEST.exists() and existing.get("next_offset") else 0
    page_size = 100
    while True:
        resp = await client.get(ROWS_URL.format(offset=offset, length=page_size))
        resp.raise_for_status()
        rows = resp.json().get("rows") or []
        if not rows:
            break
        for item in rows:
            row = item.get("row") or {}
            fname = str(row.get("image_filename") or "")
            page_no = str(row.get("page") or "1")
            query_text = str(row.get("query") or "").strip()
            img_url = str((row.get("image") or {}).get("src") or "")
            if not fname or not query_text or not img_url:
                continue
            doc_id = _doc_id(fname, page_no)
            qid = f"tatdqa_{item.get('row_idx', offset)}"
            if doc_id not in pages:
                img_file = img_dir / f"{doc_id}.jpg"
                if not img_file.exists() or img_file.stat().st_size < 1000:
                    img_resp = await client.get(img_url, follow_redirects=True)
                    img_resp.raise_for_status()
                    img_file.write_bytes(img_resp.content)
                pages[doc_id] = {
                    "doc_id": doc_id,
                    "source_pdf": fname,
                    "page": page_no,
                    "image_path": str(img_file),
                }
            if qid not in seen_q:
                queries.append(
                    {
                        "query_id": qid,
                        "query": query_text,
                        "answer": str(row.get("answer") or "").strip(),
                        "relevant_doc_id": doc_id,
                    }
                )
                seen_q.add(qid)
        offset += len(rows)
        partial = {
            "dataset": "vidore/tatdqa_test",
            "source_url": "https://huggingface.co/datasets/vidore/tatdqa_test",
            "complete": False,
            "next_offset": offset,
            "pages": list(pages.values()),
            "queries": queries,
        }
        MANIFEST.write_text(json.dumps(partial, ensure_ascii=False), encoding="utf-8")
        print(f"[ViDoRe] fetched offset {offset}: {len(pages)} pages, {len(queries)} queries")
        if len(rows) < page_size:
            break

    manifest = {
        "dataset": "vidore/tatdqa_test",
        "source_url": "https://huggingface.co/datasets/vidore/tatdqa_test",
        "protocol": "ColPali ViDoRe page retrieval, nDCG@5, zero OCR",
        "complete": True,
        "pages": list(pages.values()),
        "queries": queries,
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    print(f"[ViDoRe] download complete: {len(pages)} pages, {len(queries)} queries")
    return manifest


async def _live_cfg():
    cfg = load_config()
    svc = DeltaRAGService(cfg)
    await svc.start()
    cloned = svc.cfg.model_copy(deep=True)
    await svc.stop()
    return cloned


async def evaluate(manifest: dict[str, Any]) -> dict[str, Any]:
    live = await _live_cfg()
    embed = live.models.embedding
    if embed.provider == "mock" or not embed.resolved_api_key():
        raise SystemExit("Vision embedder is not configured. Refusing a mock-embedding score.")
    live.models.reranker.provider = "none"
    live.parser.ocr_fallback = "off"
    print(
        f"[ViDoRe] embedder {embed.provider}/{embed.model} dim={embed.dimensions} "
        "reranker=none ocr=off"
    )

    pages = manifest["pages"]
    queries = manifest["queries"]
    qrels = {q["query_id"]: {q["relevant_doc_id"]: 1} for q in queries}
    svc = make_isolated_service(live, RUN_DIR, "tatdqa_full")
    await svc.start()
    ranks: dict[str, list[str]] = {}
    lats: list[float] = []
    llm_tokens = 0
    try:
        t0 = time.perf_counter()
        for idx, page in enumerate(pages, 1):
            img_bytes = Path(page["image_path"]).read_bytes()
            doc_id = page["doc_id"]
            page_num = int(page["page"]) if str(page["page"]).isdigit() else 1
            parsed = ParseResult(
                units=[
                    ParsedUnit(
                        modality="visual_region",
                        section_path=f"Financial Report Page {page['page']}",
                        text_content="",
                        image_bytes=img_bytes,
                        page_num=page_num,
                    )
                ],
                toc_tree=[
                    TocNode(
                        node_id=doc_id,
                        title=doc_id,
                        level=1,
                        section_path=f"Financial Report Page {page['page']}",
                        page_num=1,
                        node_hash=doc_id,
                        chunk_count=1,
                        visual_count=1,
                    )
                ],
                source_format="pdf",
                pages_total=1,
            )
            receipt = await svc.upsert_parsed(
                collection_name="vidore",
                external_id=doc_id,
                title=doc_id,
                parsed=parsed,
            )
            llm_tokens += int(getattr(receipt.summary, "llm_tokens_used", 0) or 0)
            if idx % 25 == 0 or idx == len(pages):
                print(f"  indexed {idx}/{len(pages)} pages")
        index_sec = round(time.perf_counter() - t0, 2)

        for idx, q in enumerate(queries, 1):
            res = await svc.search(
                collection_name="vidore",
                query=q["query"],
                temporal_mode="latest",
                latency_mode="fast",
                fusion_mode="potas",
                tree_boost_enabled=False,
                top_k=10,
            )
            lats.append(res.timings.total_ms)
            ranks[q["query_id"]] = dedupe_doc_ids(res.hits)
            if idx % 50 == 0 or idx == len(queries):
                partial = summarize_metrics(ranks, qrels, lats)
                print(
                    f"  queries {idx}/{len(queries)}  "
                    f"nDCG@5={partial['ndcg_5']:.2f} R@1={partial['recall_1']:.2f}"
                )
        metrics = summarize_metrics(ranks, qrels, lats)
    finally:
        await svc.stop()

    result = {
        "protocol": "vidore/tatdqa_test page retrieval, ColPali metrics, zero OCR, no reranker",
        "dataset": "vidore/tatdqa_test",
        "embedder": f"{embed.provider}/{embed.model}",
        "pages": len(pages),
        "queries": len(queries),
        "index_sec": index_sec,
        "llm_tokens": llm_tokens,
        "metrics": metrics,
    }
    out = RUN_DIR / "tatdqa_full.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(
        f"[ViDoRe] nDCG@5={metrics['ndcg_5']:.2f}% MRR@5={metrics['mrr_5']:.2f}% "
        f"R@1={metrics['recall_1']:.2f}% R@5={metrics['recall_5']:.2f}% "
        f"P50={metrics['p50_ms']:.1f}ms index={index_sec}s llm_tokens={llm_tokens}"
    )
    print(f"wrote {out}")
    return result


async def main() -> None:
    async with httpx.AsyncClient(timeout=120.0) as client:
        manifest = await download_official(client)
    await evaluate(manifest)


if __name__ == "__main__":
    asyncio.run(main())
