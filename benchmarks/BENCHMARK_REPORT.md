# DeltaRAG Benchmark Report

## Full-corpus retrieval, paired comparison

These runs use `dashscope/qwen3-vl-embedding` (1024 dimensions), `dashscope/qwen3-vl-rerank`, SQLite exact dense search, and DeltaRAG's SQLite BM25 scorer. TOC boosting is disabled. Each arm searches the entire dataset. The two PoTAS arms share one query embedding and the same ordered pool of up to 12 candidates, with up to 10 results returned. ViDoRe uses page images with OCR disabled and reuses the validated full-split embedding index. BEIR uses one text chunk per document, capped at 3,500 characters including its title.

Scores are means across test queries. nDCG uses the BEIR/TREC linear relevance gain. Paired 95% percentile bootstrap intervals use 10,000 repetitions with seed `20261206`. BEIR resamples test queries, and ViDoRe resamples the 277 labeled-page groups to preserve dependence between questions about the same page. Each estimate weights individual queries equally. The intervals are pointwise. Latency is the sum of the stages used by each arm during the concurrent run.

[Machine-readable results](evidence/full-retrieval-2026-12-06/summary.json) · [Reproduction commands](README.md#beir-和-vidore-检索基准)

### BEIR SciFact (5,183 documents, 300 queries)

| Configuration | nDCG@10 | Recall@10 | MRR@10 | P50 latency | P95 latency |
| :--- | ---: | ---: | ---: | ---: | ---: |
| BM25 | 67.28% | 78.97% | 64.14% | 536.6 ms | 1,004.1 ms |
| Dense | 75.08% | 87.47% | 71.93% | 2,492.6 ms | 6,404.3 ms |
| RRF | 73.58% | 88.19% | 69.69% | 5,363.4 ms | 7,726.8 ms |
| PoTAS | 76.27% | 89.30% | 72.61% | 4,416.4 ms | 6,768.9 ms |
| PoTAS + rerank | 78.41% | 89.97% | 75.24% | 5,049.6 ms | 7,264.7 ms |

Paired differences in percentage points, with 95% confidence intervals.

| Treatment minus control | nDCG@10 | Recall@10 | MRR@10 |
| :--- | ---: | ---: | ---: |
| Dense − BM25 | +7.80 [+3.89, +11.73] | +8.50 [+3.69, +13.34] | +7.79 [+3.59, +12.05] |
| RRF − BM25 | +6.31 [+3.90, +8.81] | +9.22 [+5.91, +12.79] | +5.55 [+2.73, +8.42] |
| RRF − Dense | -1.50 [-3.92, +0.92] | +0.72 [-2.61, +4.06] | -2.24 [-5.01, +0.45] |
| PoTAS − BM25 | +8.99 [+5.91, +12.07] | +10.33 [+6.08, +14.69] | +8.47 [+5.28, +11.74] |
| PoTAS − Dense | +1.19 [-0.61, +2.99] | +1.83 [+0.00, +3.83] | +0.68 [-1.62, +2.97] |
| PoTAS − RRF | +2.68 [+1.23, +4.17] | +1.11 [-1.53, +3.83] | +2.92 [+1.46, +4.47] |
| PoTAS + rerank − BM25 | +11.13 [+7.68, +14.76] | +11.00 [+6.64, +15.50] | +11.10 [+7.38, +14.99] |
| PoTAS + rerank − Dense | +3.33 [+1.30, +5.42] | +2.50 [+0.50, +4.83] | +3.30 [+0.90, +5.74] |
| PoTAS + rerank − RRF | +4.83 [+2.47, +7.33] | +1.78 [-1.06, +4.64] | +5.54 [+2.80, +8.43] |
| PoTAS + rerank − PoTAS | +2.14 [+0.39, +3.97] | +0.67 [-0.67, +2.00] | +2.62 [+0.35, +4.99] |

[Per-query rankings and qrels](evidence/full-retrieval-2026-12-06/scifact/per_query.jsonl.gz) · [Dataset hashes and run protocol](evidence/full-retrieval-2026-12-06/scifact/protocol.json)

### BEIR NFCorpus (3,633 documents, 323 queries)

| Configuration | nDCG@10 | Recall@10 | MRR@10 | P50 latency | P95 latency |
| :--- | ---: | ---: | ---: | ---: | ---: |
| BM25 | 31.05% | 15.08% | 52.43% | 360.2 ms | 733.1 ms |
| Dense | 37.36% | 18.61% | 58.34% | 1,887.3 ms | 4,532.1 ms |
| RRF | 37.88% | 18.64% | 60.56% | 3,929.3 ms | 5,685.7 ms |
| PoTAS | 38.38% | 18.96% | 59.64% | 3,323.6 ms | 4,838.0 ms |
| PoTAS + rerank | 39.94% | 18.79% | 63.18% | 3,779.7 ms | 5,322.2 ms |

Paired differences in percentage points, with 95% confidence intervals.

| Treatment minus control | nDCG@10 | Recall@10 | MRR@10 |
| :--- | ---: | ---: | ---: |
| Dense − BM25 | +6.31 [+4.06, +8.63] | +3.52 [+2.09, +5.06] | +5.91 [+2.05, +9.86] |
| RRF − BM25 | +6.83 [+5.23, +8.53] | +3.56 [+2.37, +4.92] | +8.13 [+5.30, +11.14] |
| RRF − Dense | +0.52 [-0.72, +1.78] | +0.03 [-0.68, +0.70] | +2.23 [-0.52, +4.99] |
| PoTAS − BM25 | +7.33 [+5.33, +9.43] | +3.88 [+2.54, +5.36] | +7.21 [+3.74, +10.71] |
| PoTAS − Dense | +1.02 [+0.39, +1.67] | +0.36 [+0.00, +0.73] | +1.30 [-0.52, +3.14] |
| PoTAS − RRF | +0.50 [-0.38, +1.40] | +0.32 [-0.22, +0.90] | -0.93 [-2.79, +0.83] |
| PoTAS + rerank − BM25 | +8.89 [+6.78, +11.11] | +3.71 [+2.38, +5.16] | +10.75 [+7.11, +14.54] |
| PoTAS + rerank − Dense | +2.58 [+1.58, +3.61] | +0.18 [-0.32, +0.62] | +4.84 [+2.25, +7.47] |
| PoTAS + rerank − RRF | +2.06 [+0.79, +3.37] | +0.15 [-0.37, +0.63] | +2.62 [-0.07, +5.37] |
| PoTAS + rerank − PoTAS | +1.56 [+0.66, +2.49] | -0.17 [-0.63, +0.19] | +3.54 [+1.02, +6.10] |

[Per-query rankings and qrels](evidence/full-retrieval-2026-12-06/nfcorpus/per_query.jsonl.gz) · [Dataset hashes and run protocol](evidence/full-retrieval-2026-12-06/nfcorpus/protocol.json)

### ViDoRe TAT-DQA (277 pages, 1,663 queries)

| Configuration | nDCG@5 | Recall@5 | MRR@5 | P50 latency | P95 latency |
| :--- | ---: | ---: | ---: | ---: | ---: |
| PoTAS | 55.51% | 68.13% | 51.33% | 242.3 ms | 1,173.6 ms |
| PoTAS + rerank | 72.55% | 79.49% | 70.21% | 23,005.0 ms | 42,991.8 ms |

Paired differences in percentage points, with 95% confidence intervals.

| Treatment minus control | nDCG@5 | Recall@5 | MRR@5 |
| :--- | ---: | ---: | ---: |
| PoTAS + rerank − PoTAS | +17.04 [+14.99, +19.15] | +11.37 [+9.49, +13.30] | +18.88 [+16.60, +21.24] |

[Per-query rankings and qrels](evidence/full-retrieval-2026-12-06/tatdqa/per_query.jsonl.gz) · [Dataset hashes and run protocol](evidence/full-retrieval-2026-12-06/tatdqa/protocol.json)

---

## Historical runs

- **Run timestamp**: `2026-12-04T16:13:20.326742+00:00`
- **Embedding Provider**: `dashscope` / `qwen3-vl-embedding` (1024d, Vision=True)
- **Reranker Provider**: `dashscope` / `qwen3-vl-rerank` (Vision=True)
- **Storage Engine**: `sqlite` (SQLite FTS5 + Exact Cosine + 3-Partition Bi-Temporal Isolation)

These are DeltaRAG's own evaluations on public datasets. The historical full-corpus BEIR rows are BM25 baselines. Historical model-assisted BEIR and ViDoRe results below use reduced candidate pools. Indexing uses no generative model in these configurations. Hosted embedding usage can be billed separately.

The archived December 4 UTC run contains aggregate metrics. Paired confidence intervals and significance tests require per-query results. [Archived aggregate results](evidence/2026-12-04-main.json) · [Full-split ViDoRe aggregate results](evidence/tatdqa-full-fast.json) · [Reproduction commands](README.md#beir-和-vidore-检索基准)

---

### 1. BEIR SciFact

For both BEIR subset ablations, the runner takes the first test queries in dataset order and pools up to four labeled document IDs and four BM25 hard negatives per query. TOC boosting is disabled. Compare configurations within each subset using the same pool.

- **Source**: [BEIR Official (Thakur et al., NeurIPS 2021)](https://github.com/beir-cellar/beir) — scientific abstracts and expert-verified claims.
- **Full-Corpus Lexical Baseline (`5183` docs, `300` official test queries)**:
  - **NDCG@10**: `67.28%` · **MRR@10**: `64.14%` · **Recall@10**: `78.97%` · **P50**: `314.7 ms`
- **Subset ablation** (BM25 hard-negative pool: `142` documents, `30` official test queries, indexed in `51.74s`):

| Configuration | NDCG@10 | MRR@10 | Recall@5 | Recall@10 | P50 Latency | P95 Latency |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 Only (SQLite FTS5) | **73.61%** | 68.00% | 82.33% | 92.00% | 8.5 ms | 10.7 ms |
| Dense Only (`qwen3-vl-embedding`) | **88.33%** | 85.94% | 94.33% | 96.00% | 185.6 ms | 279.8 ms |
| DeltaRAG Fast · RRF (Hybrid) | **85.32%** | 81.56% | 93.00% | 99.33% | 170.0 ms | 228.8 ms |
| DeltaRAG Fast · PoTAS (Hybrid) | **84.69%** | 80.17% | 97.00% | 99.33% | 184.7 ms | 208.6 ms |
| DeltaRAG Accurate · PoTAS + `qwen3-vl-rerank` | **89.71%** | 86.81% | 93.67% | 99.33% | 494.9 ms | 553.4 ms |

---

### 2. BEIR NFCorpus (graded relevance)

- **Source**: [BEIR Official (Thakur et al., NeurIPS 2021)](https://github.com/beir-cellar/beir) — NutritionFacts medical corpus with multi-level graded relevance.
- **Full-Corpus Lexical Baseline (`3633` docs, `323` official test queries)**:
  - **NDCG@10**: `31.15%` · **MRR@10**: `52.43%` · **Recall@10**: `15.08%` · **P50**: `221.4 ms`
- **Subset ablation** (BM25 hard-negative pool: `233` documents, `30` official test queries, indexed in `82.88s`):

| Configuration | NDCG@10 | MRR@10 | Recall@5 | Recall@10 | P50 Latency | P95 Latency |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 Only (SQLite FTS5) | **24.97%** | 45.40% | 4.27% | 8.39% | 12.7 ms | 13.7 ms |
| Dense Only (`qwen3-vl-embedding`) | **43.74%** | 85.69% | 9.09% | 10.97% | 176.3 ms | 321.7 ms |
| DeltaRAG Fast · RRF (Hybrid) | **35.24%** | 69.50% | 6.73% | 9.94% | 191.3 ms | 312.1 ms |
| DeltaRAG Fast · PoTAS (Hybrid) | **38.50%** | 69.50% | 7.96% | 10.40% | 188.3 ms | 328.0 ms |
| DeltaRAG Accurate · PoTAS + `qwen3-vl-rerank` | **47.19%** | 92.22% | 9.10% | 11.16% | 484.0 ms | 667.8 ms |

---

### 3. ViDoRe TAT-DQA subset

- **Source**: [HuggingFace `vidore/tatdqa_test` (Faysse et al., ColPali / ICLR 2025)](https://huggingface.co/datasets/vidore/tatdqa_test) — Real financial report PDF pages (balance sheets, tables, footnotes) with natural-language QA queries.
- **Subset protocol**: `50` unique real financial report PDF page images indexed **100% visually** as `visual_region` embeddings (`text_content=""`, **0 OCR, 0 text extraction, 0 VLM captioning tokens**), evaluated over `50` test queries (indexed in `34.57s`). The full-split run changes both the candidate pages and the query set. Isolating corpus size requires holding the query set fixed.

| Configuration | NDCG@5 | MRR@5 | Recall@1 | Recall@5 | P50 Latency | P95 Latency |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| DeltaRAG Visual Fast (`qwen3-vl-embedding`, zero OCR) | **78.43%** | 75.17% | 66.00% | 88.00% | 198.1 ms | 322.8 ms |
| DeltaRAG Visual Accurate (`+ qwen3-vl-rerank`) | **89.52%** | 88.67% | 86.00% | 92.00% | 1846.9 ms | 2426.9 ms |

---

### 4. Controlled incremental revision and bitemporal checks

- **Protocol**: 40 BEIR SciFact documents assembled into a multi-section Markdown compendium (`v1`, `60` chunks) → synthetic revision (`v2`: 10% amended sections, 5% shifted sections, 85% unchanged) + soft-deleted legacy document.

| Metric | Measured Result |
| :--- | ---: |
| `v1` Initial Ingestion (`60` inserted chunks) | `5234.1 ms` |
| `v2` Incremental Update (`reused=53`, `shifted=3`, `inserted=4`) | `695.2 ms` (**7.53× initial-ingestion-to-revision latency ratio**) |
| Chunks that skipped re-embedding (includes moved chunks) | **93.33%** |
| Generative model tokens recorded during ingestion | `0` |
| Post-delete stale hits (`latest` mode) | **0** |
| Point-in-Time Historical Recovery (`at_time < t2`) | **PASS** |
| Future-version hits in the point-in-time probe | **0** |

The reuse percentage is computed from chunk counts. Provider requests and cost require separate metering. The latency ratio compares initial ingestion with a single synthetic revision. The temporal counts describe the probes in this run.
