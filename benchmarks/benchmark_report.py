"""Render the full-corpus comparison and historical benchmark results."""

import json
from pathlib import Path
from typing import Any

if __package__:
    from .full_retrieval_report import render_full_retrieval
else:
    from full_retrieval_report import render_full_retrieval

FULL_RETRIEVAL_EVIDENCE = "evidence/full-retrieval-2026-12-06"


def render_report(results: dict[str, Any]) -> str:
    env = results["environment"]
    sf = results["beir_scifact"]
    nf = results["beir_nfcorpus"]
    vd = results["vidore_tatdqa"]
    inc = results["incremental_bitemporal"]

    def _ablation_table(b: dict[str, Any]) -> str:
        rows = [
            ("BM25 Only (SQLite FTS5)", b["ablation"]["bm25_only"]),
            (f"Dense Only (`{env['embed_model']}`)", b["ablation"]["dense_only"]),
            ("DeltaRAG Fast · RRF (Hybrid)", b["ablation"]["hybrid_rrf_fast"]),
            ("DeltaRAG Fast · PoTAS (Hybrid)", b["ablation"]["hybrid_potas_fast"]),
            (
                f"DeltaRAG Accurate · PoTAS + `{env['rerank_model']}`",
                b["ablation"]["hybrid_potas_rerank"],
            ),
        ]
        lines = [
            "| Configuration | NDCG@10 | MRR@10 | Recall@5 | Recall@10 | P50 Latency | P95 Latency |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for label, m in rows:
            lines.append(
                f"| {label} | **{m['ndcg_10']:.2f}%** | {m['mrr_10']:.2f}% | "
                f"{m['recall_5']:.2f}% | {m['recall_10']:.2f}% | {m['p50_ms']:.1f} ms | {m['p95_ms']:.1f} ms |"
            )
        return "\n".join(lines)

    summary_path = Path(__file__).parent / FULL_RETRIEVAL_EVIDENCE / "summary.json"
    full_section = ""
    if summary_path.is_file():
        summary = json.loads(summary_path.read_text())
        full_section = render_full_retrieval(summary, FULL_RETRIEVAL_EVIDENCE) + "\n---\n\n"

    return f"""# DeltaRAG Benchmark Report

{full_section}## Historical runs

- **Run timestamp**: `{results["timestamp"]}`
- **Embedding Provider**: `{env["embed_provider"]}` / `{env["embed_model"]}` ({env["embed_dim"]}d, Vision={env["embed_vision"]})
- **Reranker Provider**: `{env["rerank_provider"]}` / `{env["rerank_model"]}` (Vision={env["rerank_vision"]})
- **Storage Engine**: `{env["storage_backend"]}` (SQLite FTS5 + Exact Cosine + 3-Partition Bi-Temporal Isolation)

These are DeltaRAG's own evaluations on public datasets. The historical full-corpus BEIR rows are BM25 baselines. Historical model-assisted BEIR and ViDoRe results below use reduced candidate pools. Indexing uses no generative model in these configurations. Hosted embedding usage can be billed separately.

The archived December 4 UTC run contains aggregate metrics. Paired confidence intervals and significance tests require per-query results. [Archived aggregate results](evidence/2026-12-04-main.json) · [Full-split ViDoRe aggregate results](evidence/tatdqa-full-fast.json) · [Reproduction commands](README.md#beir-和-vidore-检索基准)

---

### 1. BEIR SciFact

For both BEIR subset ablations, the runner takes the first test queries in dataset order and pools up to four labeled document IDs and four BM25 hard negatives per query. TOC boosting is disabled. Compare configurations within each subset using the same pool.

- **Source**: [BEIR Official (Thakur et al., NeurIPS 2021)](https://github.com/beir-cellar/beir) — scientific abstracts and expert-verified claims.
- **Full-Corpus Lexical Baseline (`{sf["full_corpus_docs"]}` docs, `{sf["full_corpus_queries"]}` official test queries)**:
  - **NDCG@10**: `{sf["full_corpus_bm25"]["ndcg_10"]:.2f}%` · **MRR@10**: `{sf["full_corpus_bm25"]["mrr_10"]:.2f}%` · **Recall@10**: `{sf["full_corpus_bm25"]["recall_10"]:.2f}%` · **P50**: `{sf["full_corpus_bm25"]["p50_ms"]:.1f} ms`
- **Subset ablation** (BM25 hard-negative pool: `{sf["ablation_docs"]}` documents, `{sf["ablation_queries"]}` official test queries, indexed in `{sf["ablation_index_sec"]}s`):

{_ablation_table(sf)}

---

### 2. BEIR NFCorpus (graded relevance)

- **Source**: [BEIR Official (Thakur et al., NeurIPS 2021)](https://github.com/beir-cellar/beir) — NutritionFacts medical corpus with multi-level graded relevance.
- **Full-Corpus Lexical Baseline (`{nf["full_corpus_docs"]}` docs, `{nf["full_corpus_queries"]}` official test queries)**:
  - **NDCG@10**: `{nf["full_corpus_bm25"]["ndcg_10"]:.2f}%` · **MRR@10**: `{nf["full_corpus_bm25"]["mrr_10"]:.2f}%` · **Recall@10**: `{nf["full_corpus_bm25"]["recall_10"]:.2f}%` · **P50**: `{nf["full_corpus_bm25"]["p50_ms"]:.1f} ms`
- **Subset ablation** (BM25 hard-negative pool: `{nf["ablation_docs"]}` documents, `{nf["ablation_queries"]}` official test queries, indexed in `{nf["ablation_index_sec"]}s`):

{_ablation_table(nf)}

---

### 3. ViDoRe TAT-DQA subset

- **Source**: [HuggingFace `vidore/tatdqa_test` (Faysse et al., ColPali / ICLR 2025)](https://huggingface.co/datasets/vidore/tatdqa_test) — Real financial report PDF pages (balance sheets, tables, footnotes) with natural-language QA queries.
- **Subset protocol**: `{vd["pages"]}` unique real financial report PDF page images indexed **100% visually** as `visual_region` embeddings (`text_content=""`, **0 OCR, 0 text extraction, 0 VLM captioning tokens**), evaluated over `{vd["queries"]}` test queries (indexed in `{vd["index_sec"]}s`). The full-split run changes both the candidate pages and the query set. Isolating corpus size requires holding the query set fixed.

| Configuration | NDCG@5 | MRR@5 | Recall@1 | Recall@5 | P50 Latency | P95 Latency |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| DeltaRAG Visual Fast (`{env["embed_model"]}`, zero OCR) | **{vd["visual_fast"]["ndcg_5"]:.2f}%** | {vd["visual_fast"]["mrr_5"]:.2f}% | {vd["visual_fast"]["recall_1"]:.2f}% | {vd["visual_fast"]["recall_5"]:.2f}% | {vd["visual_fast"]["p50_ms"]:.1f} ms | {vd["visual_fast"]["p95_ms"]:.1f} ms |
| DeltaRAG Visual Accurate (`+ {env["rerank_model"]}`) | **{vd["visual_accurate"]["ndcg_5"]:.2f}%** | {vd["visual_accurate"]["mrr_5"]:.2f}% | {vd["visual_accurate"]["recall_1"]:.2f}% | {vd["visual_accurate"]["recall_5"]:.2f}% | {vd["visual_accurate"]["p50_ms"]:.1f} ms | {vd["visual_accurate"]["p95_ms"]:.1f} ms |

---

### 4. Controlled incremental revision and bitemporal checks

- **Protocol**: 40 BEIR SciFact documents assembled into a multi-section Markdown compendium (`v1`, `{inc["v1_units"]}` chunks) → synthetic revision (`v2`: 10% amended sections, 5% shifted sections, 85% unchanged) + soft-deleted legacy document.

| Metric | Measured Result |
| :--- | ---: |
| `v1` Initial Ingestion (`{inc["v1_inserted"]}` inserted chunks) | `{inc["v1_total_ms"]} ms` |
| `v2` Incremental Update (`reused={inc["v2_reused"]}`, `shifted={inc["v2_shifted"]}`, `inserted={inc["v2_inserted"]}`) | `{inc["v2_total_ms"]} ms` (**{inc["speedup_x"]}× initial-ingestion-to-revision latency ratio**) |
| Chunks that skipped re-embedding (includes moved chunks) | **{inc["v2_reuse_ratio_pct"]:.2f}%** |
| Generative model tokens recorded during ingestion | `{inc["llm_tokens_used"]}` |
| Post-delete stale hits (`latest` mode) | **{inc["ghost_recall_count"]}** |
| Point-in-Time Historical Recovery (`at_time < t2`) | **{"PASS" if inc["pit_historical_recovered"] else "FAIL"}** |
| Future-version hits in the point-in-time probe | **{inc["pit_future_leak_count"]}** |

The reuse percentage is computed from chunk counts. Provider requests and cost require separate metering. The latency ratio compares initial ingestion with a single synthetic revision. The temporal counts describe the probes in this run.
"""
