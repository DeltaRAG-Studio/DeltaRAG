# DeltaRAG Official Industry Benchmark Evaluation Report

- **Timestamp**: `2026-12-04T16:13:20.326742+00:00`
- **Embedding Provider**: `dashscope` / `qwen3-vl-embedding` (1024d, Vision=True)
- **Reranker Provider**: `dashscope` / `qwen3-vl-rerank` (Vision=True)
- **Storage Engine**: `sqlite` (SQLite FTS5 + Exact Cosine + 3-Partition Bi-Temporal Isolation)
- **LLM Tokens Used During Indexing**: `0` (100% LLM-Free)

---

## 1. BEIR SciFact (Official Scientific Fact Verification Retrieval)

- **Source**: [BEIR Official (Thakur et al., NeurIPS 2021)](https://github.com/beir-cellar/beir) — PubMed scientific abstracts & expert-verified claims.
- **Full-Corpus Lexical Baseline (`5183` docs, `300` official test queries)**:
  - **NDCG@10**: `67.28%` · **MRR@10**: `64.14%` · **Recall@10**: `78.97%` · **P50**: `314.7 ms`
- **Full DeltaRAG Engine Ablation** (Stratified Official Hard-Negative Pool: `142` real PubMed docs, `30` official test queries, indexed in `51.74s`):

| Configuration | NDCG@10 | MRR@10 | Recall@5 | Recall@10 | P50 Latency | P95 Latency |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 Only (SQLite FTS5) | **73.61%** | 68.00% | 82.33% | 92.00% | 8.5 ms | 10.7 ms |
| Dense Only (`qwen3-vl-embedding`) | **88.33%** | 85.94% | 94.33% | 96.00% | 185.6 ms | 279.8 ms |
| DeltaRAG Fast · RRF (Hybrid) | **85.32%** | 81.56% | 93.00% | 99.33% | 170.0 ms | 228.8 ms |
| DeltaRAG Fast · PoTAS (Hybrid) | **84.69%** | 80.17% | 97.00% | 99.33% | 184.7 ms | 208.6 ms |
| DeltaRAG Accurate · PoTAS + `qwen3-vl-rerank` | **89.71%** | 86.81% | 93.67% | 99.33% | 494.9 ms | 553.4 ms |

---

## 2. BEIR NFCorpus (Official Graded-Relevance Medical Retrieval, 0/1/2 Qrels)

- **Source**: [BEIR Official (Thakur et al., NeurIPS 2021)](https://github.com/beir-cellar/beir) — NutritionFacts medical corpus with multi-level graded relevance.
- **Full-Corpus Lexical Baseline (`3633` docs, `323` official test queries)**:
  - **NDCG@10**: `31.15%` · **MRR@10**: `52.43%` · **Recall@10**: `15.08%` · **P50**: `221.4 ms`
- **Full DeltaRAG Engine Ablation** (Stratified Official Hard-Negative Pool: `233` real medical docs, `30` official test queries, indexed in `82.88s`):

| Configuration | NDCG@10 | MRR@10 | Recall@5 | Recall@10 | P50 Latency | P95 Latency |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 Only (SQLite FTS5) | **24.97%** | 45.40% | 4.27% | 8.39% | 12.7 ms | 13.7 ms |
| Dense Only (`qwen3-vl-embedding`) | **43.74%** | 85.69% | 9.09% | 10.97% | 176.3 ms | 321.7 ms |
| DeltaRAG Fast · RRF (Hybrid) | **35.24%** | 69.50% | 6.73% | 9.94% | 191.3 ms | 312.1 ms |
| DeltaRAG Fast · PoTAS (Hybrid) | **38.50%** | 69.50% | 7.96% | 10.40% | 188.3 ms | 328.0 ms |
| DeltaRAG Accurate · PoTAS + `qwen3-vl-rerank` | **47.19%** | 92.22% | 9.10% | 11.16% | 484.0 ms | 667.8 ms |

---

## 3. ViDoRe TAT-DQA (Official Multimodal Visual Document PDF RAG Benchmark)

- **Source**: [HuggingFace `vidore/tatdqa_test` (Faysse et al., ColPali / ICLR 2025)](https://huggingface.co/datasets/vidore/tatdqa_test) — Real financial report PDF pages (balance sheets, tables, footnotes) with natural-language QA queries.
- **Protocol**: `50` unique real financial report PDF page images indexed **100% visually** as `visual_region` embeddings (`text_content=""`, **0 OCR, 0 text extraction, 0 VLM captioning tokens**), evaluated over `50` official queries (indexed in `34.57s`).

| Configuration | NDCG@5 | MRR@5 | Recall@1 | Recall@5 | P50 Latency | P95 Latency |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| DeltaRAG Visual Fast (`qwen3-vl-embedding`, zero OCR) | **78.43%** | 75.17% | 66.00% | 88.00% | 198.1 ms | 322.8 ms |
| DeltaRAG Visual Accurate (`+ qwen3-vl-rerank`) | **89.52%** | 88.67% | 86.00% | 92.00% | 1846.9 ms | 2426.9 ms |

---

## 4. Incremental Delta Diff & Bi-Temporal Zero-Ghost Audit (Real BEIR SciFact Compendium)

- **Protocol**: 40 real BEIR SciFact papers assembled into a multi-section Markdown compendium (`v1`, `60` chunks) → realistic revision (`v2`: 10% amended sections, 5% shifted sections, 85% unchanged) + soft-deleted legacy document.

| Metric | Measured Result |
| :--- | ---: |
| `v1` Full Ingestion (`60` embeddings) | `5234.1 ms` |
| `v2` Incremental Update (`reused=53`, `shifted=3`, `inserted=4`) | `695.2 ms` (**7.53x faster**) |
| Exact Chunk Reuse Ratio (BLAKE3) | **93.33%** |
| Embedding API Calls Saved | **93.33%** |
| LLM Tokens Consumed | `0` |
| Post-Delete Stale Ghost Recall (`latest` mode) | **0** (0.0%) |
| Point-in-Time Historical Recovery (`at_time < t2`) | **PASS** |
| Point-in-Time Future Contamination Leaks | **0** (0.0%) |
