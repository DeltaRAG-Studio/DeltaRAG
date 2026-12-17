<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>A maintenance-first knowledge engine for documents that keep changing</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11.5%20--%203.13-3776AB?style=flat-square" alt="Python 3.11.5-3.13" />
  <img src="https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-61DAFB?style=flat-square" alt="React 19 + Vite" />
  <img src="https://img.shields.io/badge/MCP-Stdio%20%26%20HTTP-10B981?style=flat-square" alt="MCP Ready" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-2563EB?style=flat-square" alt="Apache-2.0 License" />
</p>
<p align="center">
  <strong>English</strong> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.fr.md">Français</a> ·
  <a href="README.de.md">Deutsch</a> ·
  <a href="README.es.md">Español</a>
</p>

---
**DeltaRAG** is a maintenance-first knowledge engine for documents that keep changing. Most retrieval stacks spend generative-model budget up front guessing how knowledge will be used, then pay again whenever a source is revised. DeltaRAG keeps ingestion deterministic and defers understanding to query time: a local edit re-processes the affected pages, reuses vectors for text that did not change, and rebuilds citation anchors for content that moved.

It deliberately keeps three things separate, because a real revision makes them disagree:

- **Content identity** — what a passage says. BLAKE3 hashing lets identical text reuse its vectors across versions.
- **Evidence location** — where that passage is cited. In a 2,551-page revision study, 96.44% of reused chunks (6,769 / 7,019) moved page or section; reusing content without relocating citations would silently invalidate every reference.
- **Valid time** — when the passage is authoritative. Bi-temporal partitions keep superseded and not-yet-effective text out of current answers.

Ingestion needs no generative model. Query-time reranking is optional, and an external model can drive retrieval over MCP. Hosted embedding and rerank services may still be billed.

**Scope.** This is a research platform and reference implementation, not a general-purpose enterprise product. It is strongest where a corpus is revised continuously and maintenance cost dominates: technical standards, regulations, contracts, engineering specifications, financial filings. It does not try to win every benchmark. On the full ViDoRe TAT-DQA split, page-level single-vector retrieval reaches 78.3% page Recall@4 against 88.3% for multi-vector MaxSim; multi-hop questions remain weaker than graph pre-computation; and incremental maintenance is not always cheaper — on a 696-page manual with heavy layout churn it took 1.6× longer than a full rebuild. Those boundaries are measured and reported rather than hidden.

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG Cover" width="680" />
</p>

## Studio showcase

English interface in light mode, using public sample documents.

| Overview | Historical search |
| --- | --- |
| [![Overview](docs/screenshots/overview.jpg)](docs/screenshots/overview.jpg) | [![Historical search](docs/screenshots/historical-search.jpg)](docs/screenshots/historical-search.jpg) |
| **Outline ring** | **Outline treemap** |
| [![Outline ring](docs/screenshots/outline-ring.jpg)](docs/screenshots/outline-ring.jpg) | [![Outline treemap](docs/screenshots/outline-treemap.jpg)](docs/screenshots/outline-treemap.jpg) |
| **Version comparison** | **Benchmarks** |
| [![Version comparison](docs/screenshots/version-comparison.jpg)](docs/screenshots/version-comparison.jpg) | [![Benchmarks](docs/screenshots/benchmark.jpg)](docs/screenshots/benchmark.jpg) |

## Why DeltaRAG?

| Capability | Static RAG | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **Indexing LLM Cost** | Low / None | High (entity/relation extraction per update) | **No generative model at ingest** |
| **Incremental Document Updates** | Full re-embed & re-index | Full / partial graph rebuild | **Page skipping and chunk reuse** |
| **Stale / Deleted Clause Recall** | Frequent ghost chunks | Orphan graph entities | **Bitemporal filtering of outdated content** |
| **Charts, Tables & PDF Visuals** | Lossy OCR / VLM captioning | Text-centric | **Zero-OCR visual embeddings** (`visual_region` + CAS) |
| **Historical Audits & Time-Travel** | Not supported | Limited | **Point-in-Time (`at_time`)** & **Cross-Version Diff** |
| **Multi-Tenant Access Control** | External wrapper needed | Single workspace | **Built-in Workspace Isolation & Per-Workspace RBAC** |

---

## Architecture

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / Images"] --> Skip["Stage-0 Page Skip\n& Docling / PyMuPDF Parser"]
  Skip --> Diff["Exact Delta Diff Engine\nBLAKE3 + FastCDC + CSR Align"]
  Diff --> Hot["chunks_active\n(CURRENT · Hot HNSW + BM25)"]
  Diff --> Staged["chunks_staged\n(Future valid_from)"]
  Diff --> Cold["chunks_history\n(Superseded · Bi-Temporal Audit)"]
  Diff --> CAS["Content-Addressed Blob Store\n(Local CAS / RustFS S3)"]

  Query["Query (Text + Image + Temporal Mode)"] --> Recall["Multi-Channel Recall\nDense Text · Visual Multimodal · BM25"]
  Hot --> Recall
  Cold --> Recall
  Recall --> Fuse["PoTAS / RRF Fusion\n+ Merkle TOC & Routed Search + Reranker"]
  Fuse --> Studio["DeltaRAG Studio UI\nAI Chat · Playground · Treemap · Diff"]
  Fuse --> MCP["MCP Server (10 Tools)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## Benchmark results

DeltaRAG runs on public test sets. Only the final column of scores enables reranking. Gains compare PoTAS with and without reranking on the same queries and candidate pools. The intervals use paired bootstrap, grouped by labeled page for ViDoRe. [Benchmark report](benchmarks/BENCHMARK_REPORT.md#full-corpus-retrieval-paired-comparison)

### Full dataset runs

| Dataset and test size | nDCG / Recall | BM25 | Dense | RRF | PoTAS | PoTAS + rerank (on) | Paired nDCG gain (95% CI, pp) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BEIR SciFact · 5,183 docs / 300 queries | nDCG@10 / Recall@10 | 67.28% / 78.97% | 75.08% / 87.47% | 73.58% / 88.19% | 76.27% / 89.30% | 78.41% / 89.97% | +2.14 [+0.39, +3.97] |
| BEIR NFCorpus · 3,633 docs / 323 queries | nDCG@10 / Recall@10 | 31.05% / 15.08% | 37.36% / 18.61% | 37.88% / 18.64% | 38.38% / 18.96% | 39.94% / 18.79% | +1.56 [+0.66, +2.49] |
| ViDoRe TAT-DQA · 277 pages / 1,663 queries (zero OCR) | nDCG@5 / Recall@5 | — | — | — | 55.51% / 68.13% | 72.55% / 79.49% | +17.04 [+14.99, +19.15] |

### Subset ablations

| Benchmark | Protocol | Key Metric | Measured Result |
| :--- | :--- | :--- | ---: |
| BEIR SciFact | BM25 hard-negative pool, 142 docs / 30 queries, PoTAS + reranker | NDCG@10 / Recall@10 | 89.71% / 99.33% |
| BEIR NFCorpus | BM25 hard-negative pool, 233 docs / 30 queries, PoTAS + reranker | NDCG@10 / Recall@10 | 47.19% / 11.16% |
| ViDoRe TAT-DQA | 50 pages / 50 queries, zero OCR, Fast, no reranker | NDCG@5 / Recall@5 | 78.43% / 88.00% |
| ViDoRe TAT-DQA | 50 pages / 50 queries, zero OCR, Visual Accurate + reranker | NDCG@5 / Recall@5 | 89.52% / 92.00% |

In a controlled Markdown revision of a compendium of 40 SciFact abstracts, 56 of 60 chunks skipped re-embedding (93.33%, including 3 moved chunks). The revision took 695.2 ms versus 5,234.1 ms for initial ingestion (7.53×). Generative models were unused during indexing. Hosted embeddings may incur charges.

### Dynamic, multimodal, and scaling evaluations (LivingDocBench & Exp 3 / 5 / 6)

Static corpora do not measure revision write amplification, stale-clause leakage, or long-term index churn. Recent reproducible studies with full per-query logs and explicit negative results:

| Experiment | Scope & Protocol | Verified Positive Results | Honest Boundaries / Negative Results |
| :--- | :--- | :--- | :--- |
| **Exp 3 · Real-PDF E2E Multimodal** ([report](docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md)) | 9 public PDFs, 216 blind-reviewed queries × 18 arms (`qwen3-vl-*`, 0 ingest LLM tokens) | **Docling 2.156.0** region crops + rerank (`n=8`) passed the primary gate: region Hit@4 **69.44%** vs whole-page 3.70% (`+65.74pp`), page Recall@4 **85.11%** vs 78.55%, page nDCG@4 `+5.90pp`, the tested quality/cost trade-off at `n=8` (**¥2.53/1k**, P95 `1,855 ms`) | **MinerU 2.7.6** missed the strict `−3pp` page-recall CI guard (`−7.18pp`) with `135` total visual regions vs Docling’s `172` and weaker financial-table coverage; UI screenshot region IoU ≥ 0.5 was `~42%` due to multi-control crop granularity |
| **Exp 5 · Merkle TOC vs. a PageIndex-style baseline** ([report](docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md)) | 5 multi-version PDF pairs (441 pages, 72 verified queries, plus a 10-query scaling subset) | `deltarag_toc_hybrid` improved MRR@5 over flat hybrid by **`+3.67pp [+0.26, +7.54]`** (historical PIT Section Hit@1 `33.3% → 58.3%`); **0 LLM tokens**, **0.0%** ghost recall (unversioned mixed PageIndex: **20.0%** ghost / **8.3%** wrong revision); PageIndex-style estimated cost was **26.1×** higher in the main run (`¥17.15` vs `¥0.66/1k`) and **93.9×** higher against DeltaRAG `auto` on the 50-item subset (`¥52.34` vs `¥0.56/1k`) | In the main five-document run, the version-aware PageIndex-style adapter achieved higher structural accuracy (`93.85%` Section Hit@5 / `78.46%` Page Recall@5 vs DeltaRAG blended `58.46%` / `61.54%`); `auto` trailed `blended`; the 50-item corpus used overlapping extracts from five source PDFs |
| **Exp 6 · Ablations, 25K Dilution & 100-Round Churn** ([report](docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md)) | FastCDC/CSR ablations, 25K BEIR text dilution (`151.4:1`), 100-round Docker PG/Qdrant churn + PG `0→10K` scale | FastCDC head-edit reuse **99.48%** (English FIPS 203) & **97.06%** (CJK after mask tuning), SciFact Recall@10 `76.05%` with nDCG@10 differences spanning zero; CSR **11×–118.4×** faster (`474.2 s → 5.5 s` at `N=4,000`, `−63.8%` peak RAM, `92.97%` FIPS 203 four-state agreement in the ablation); PoTAS resisted `151.4:1` dilution (`+13.89pp ~ +20.37pp` vs RRF); PG HNSW three-partition held **97.1%–99.1%** R@10 / `0%` starvation / `1.13–1.60×` size vs single-table post-filter dropping to **78.1%** / `58%` starvation / `6.33×` bloat; PG `0→10K` fixed revision P50 stayed `243.8–257.7 ms` | Qdrant lazy deletion retained `31.2%` tombstones (`91.3%` R@10) before compaction (mitigated via configurable `qdrant_deleted_threshold=0.1`); visual slot reservation significantly improved RRF in this evaluation (`+5.09pp ~ +8.80pp`), whereas PoTAS already prevented suppression |

See the dynamic benchmark specification in [LivingDocBench Spec](docs/LIVINGDOCBENCH_SPEC.md) and evidence-backed vertical fit analysis in [Real-World Scenarios](docs/REAL_WORLD_SCENARIOS_2026-12-07.md).

---

## Key Features

- **Exact Incremental Delta Diff**: Stage-0 PDF page-stream fast skip combined with BLAKE3 exact content hashing, perceptual visual hashing, and cross-version anchor alignment (`reused`, `shifted`, `inserted`, `expired`).
- **Formal libraries (opt-in)**: Set `formal_only: true` at creation. Every write, including a revision of the same ID, requires `publication_status: "published"` and an explicit `valid_from` (include the time zone). Draft markers in titles, filenames or extractable cover text block the commit. This check does not authenticate the source. Keep drafts in a separate regular library; existing libraries, defaults and retrieval are unchanged.
- **Three-Partition Bi-Temporal Isolation**: Strict separation between `chunks_active` (live), `chunks_staged` (scheduled future effective dates), and `chunks_history` (archived versions) supporting `latest`, `point_in_time`, and `timeline_diff` retrieval modes.
- **Knowledge-base interoperability**: export a knowledge base as an OKF v0.3 bundle (Markdown + YAML frontmatter, Git-native) and import one back, plus NLWeb `/ask` and OpenAI vector-store search shapes for compatible clients.
- **Usage and benchmarks**: `/usage` attributes token spend to source, model and member (exact when the provider reports it, otherwise explicitly estimated); `/benchmark` runs BEIR-protocol evaluation on built-in and public datasets, replays each query, and compares full runs with LlamaIndex, Haystack or published BEIR baselines.
- **HTTP tool API**: Every signed-in user can create workspace keys in `/settings/api` within their account, workspace, and collection permissions. Permission reductions also apply to existing keys.
- **Model pool and per-KB bindings**: configure several embedding, rerank, and chat models from different vendors, then bind each knowledge base to its own models and vector width (PostgreSQL `pgvector` schema currently caps stored vector width at `1024` dimensions). Bases that already hold vectors lock their embedding model, and multimodal bases require vision-capable models.
- **Model catalogue**: a curated baseline with embedding widths and vision support, enriched live from models.dev and OpenRouter (context, modalities, reasoning), importable into the pool in one click.
- **Native Multimodal & Multi-Provider**: First-class support for **Alibaba Cloud Bailian (DashScope)**, **Jina AI** (`jina-embeddings-v4`, `jina-embeddings-v3`, `jina-reranker-m0`, `jina-reranker-v3.5/v3`), **Local vLLM**, **Ollama**, and **OpenAI-compatible APIs** (with multi-chat-model selection and encrypted API key storage).
- **DeltaRAG Studio Workbench**:
  - **AI Chat**: Agentic streaming chat with tool-calling traces, collapsible reasoning blocks, multi-model switcher, inline Markdown media rendering, and clickable side-panel document citations.
  - **Interactive Structure Explorer (`/tree`)**: Nested proportional **Treemap** and concentric **Sunburst** views for collection composition, visual-region density, and 4-state version diffs.
  - **Diff Workbench (`/diff/:lineageId`)**: Interactive version chunk timeline with animated delta flows, scrubber, and visual region side-by-side comparison.
  - **Retrieval Playground (`/playground`)**: Live multi-channel recall & stacked score-attribution breakdown across Text Vector, Visual Multimodal, and BM25 channels.
- **Multi-Tenant RBAC, Optional PostgreSQL RLS & Profile Management**: Logical workspace isolation for collections and conversations, per-workspace role overrides (`admin` / `member` / `viewer` / `pending`), optional 19-table PostgreSQL Row-Level Security (`DELTARAG_POSTGRES_RLS_ENABLED=true`, [RLS design](docs/POSTGRES_RLS_DESIGN.md)), role-gated settings routes, direct member management, and personal profile/avatar/password controls (`/settings/profile`).
- **Knowledge bases, chat, and updates**: `/kb` manages the current workspace's knowledge bases, including the creator, rename, description, and delete. Sidebar Chat lists recent conversations by time and can rename or delete them. The chat page exports the open thread as TXT, JSON, or Markdown. **Settings → About** checks [GitHub Releases](https://github.com/DeltaRAG-Studio/DeltaRAG/releases) for a newer version.
- **Command line**: `deltarag` manages a local library or a remote server with `kb`, `doc`, `search`, `sync`, `context`, `login`, `mcp`, and `eval`. It uses the same version as the service. `pip install deltarag` is the install command.
- **MCP Ecosystem**: Built-in 10-tool MCP server (`list_collections`, `list_files`, `search_latest`, `routed_search`, `time_travel_search`, `compare_versions`, `browse_doc_tree`, `upsert_document`, `delete_document`, `web_fetch`) with one-click setup for **Grok Build**, **Claude Desktop**, **Claude Code**, **VS Code**, **Windsurf**, and **Codex CLI**, plus external MCP server aggregation and custom Skills.
- **Enterprise workspace SSO (Preview)**: Add optional OIDC login with a customer-managed identity provider. Existing accounts link explicitly; new accounts require an invitation. [Set up enterprise SSO](docs/ENTERPRISE_OIDC.md)
- **Document connectors**: Bring documents into a knowledge base from GitHub, Google Drive, SharePoint, OneDrive, Notion, Feishu/Lark, and Confluence Cloud. Select files or folders and optionally follow source revisions. [Configure connectors](docs/CONNECTORS.md)
- **Chat attachments and WeChat**: Use images and documents as query inputs in Studio chat and [Streamable HTTP MCP](docs/MCP_READONLY_QUERY.md). Link your own WeChat account with a QR code under **Settings → IM Channels**, then send a direct text message to search the selected knowledge base. Re-scan to migrate a channel that was previously configured with a token.

---

Recent releases (`v0.2.5–v0.2.8`) added three-tier scoped settings, encrypted provider key pools, Online Demo Mode (`DELTARAG_DEMO_MODE=true`), multi-currency `/usage` cost estimation, live SSE `/benchmark` pipeline visualization, unified `routed_search`, durable async `ingest_jobs`, optional PostgreSQL RLS, Jina AI & Bailian China/International support, 6-language Studio UI (`zh-CN`, `zh-TW`, `en`, `de`, `fr`, `es`), Skeleton UI, dual-mode Database Visualization, bundled static/dynamic sample packs, CAS-backed RBAC with versioned schema migrations, and **Settings → Lab** toggles.

## Quick Start

### Start on this machine

```sh
pip install deltarag
deltarag
```

This listens on `http://127.0.0.1:8000` and stores SQLite data in `~/.deltarag`. A `deltarag.yaml` in the working directory, or any `DELTARAG_*` variable you already set, keeps its own storage and port. The command serves Studio when the package contains the built interface, or when `frontend/dist` exists. The same wheel is also attached to the [v0.3.8 GitHub Release](https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.3.8).

### Use the command line

`deltarag` is the package command and uses the same version as the service. Every command accepts `--json` and `--quiet`.

```sh
deltarag kb create notes
deltarag sync ./docs --kb notes
deltarag search "lease timeout" --kb notes
deltarag doc history docs/lease.md --kb notes
deltarag version
deltarag mcp --print-config
```

`sync` leaves each file where it is and uses the relative path as the document id. A file whose bytes match the stored source digest does not create a new version. `sync --pull` writes text files back and will not overwrite a local file that has also changed. If both sides changed, the command exits 3 and uploads nothing. `--prune` requires `--yes`.

Sign in to the official cloud, or point one command at a self-hosted server:

```sh
deltarag login
deltarag --host https://rag.example.com login
deltarag context create team --host https://rag.example.com
deltarag context use team
deltarag kb list
deltarag logout
```

`login` without `--host` uses `https://app.deltarag.org`. `--host` must be HTTPS except for `127.0.0.1`, `localhost`, and `::1`. A browser opens only in an interactive terminal. Otherwise pass `--api-key` or set `DELTARAG_API_KEY`. The key is stored in the system keychain, or in a mode `0600` file under `~/.deltarag/credentials/` when the keychain is unavailable. It is not written into `contexts.json`. Login does not change the current context.

`deltarag serve --port 8080` is the same local Studio as a bare `deltarag`, on the port you choose. `--host` sets the listen address. `deltarag mcp` speaks MCP to the local library even after a remote login. `deltarag eval CORPUS QUESTIONS` writes `./deltarag-eval.json`. Remote writes require the same major.minor as this package. Pass `--allow-version-skew` to override that check.

| Exit code | Meaning |
| ---: | :--- |
| 0 | Success |
| 1 | Invalid argument |
| 2 | Not found |
| 3 | Conflict |
| 4 | Unauthorized |
| 5 | Forbidden |
| 6 | Server unavailable |
| 7 | Partial result |
| 8 | Incompatible server version |

### Run the published image with Docker

No repository checkout is required. Docker keeps the SQLite database and attachments in the `deltarag_data` volume. Published host ports use a conflict-free `+10000` range by default (`18080` Studio, `15432` ParadeDB, `16333`/`16334` Qdrant, `16379` Redis, `19000`/`19001` RustFS, `18001`–`18003` vLLM, `21434` Ollama).

```sh
docker run -d --name deltarag -p 18080:8080 -v deltarag_data:/app/data ghcr.io/deltarag-studio/deltarag:latest
```

Open `http://localhost:18080`. Get the first administrator's setup token with `docker exec deltarag cat /app/data/.bootstrap-token`. Add `127.0.0.1:` before the port mapping to restrict this HTTP quickstart to your machine. Two multi-version examples are ready offline. The four compact BEIR/HotpotQA packs download from the matching GitHub tag on first import and are cached in the data directory.

### Example data and research in Studio

The Overview page imports optional [sample packs](release/public-samples/) from the matching GitHub tag. Self-hosted instances cache verified bytes under their data directory. Use `DELTARAG_PUBLIC_SAMPLE_CACHE` to change the cache location or supply existing extracts through `DELTARAG_SAMPLE_DATASETS_DIR`.

The Benchmarks page links the full BEIR corpora at their upstream source and provides verified research replays for LivingDocBench and QASPER. For Docker deployments, store the extracted BEIR folders in the mounted data directory and point `DELTARAG_SAMPLE_DATASETS_DIR` to the corresponding container path, such as `/app/data/benchmarks/datasets`. Research commands and raw-data provenance are available with each recorded result. The optional benchmark evidence archive is attached to the GitHub Release.

### Deploy with Compose

Run from the repository root with Docker Compose installed. The wizard guides you through selecting Lite, Full or Demo, choosing a model provider, and configuring the port or HTTPS domain.

```sh
sh scripts/deploy.sh --wizard

# Start the minimal PostgreSQL stack
sh scripts/deploy.sh --full --components postgres

# Start the Full stack with automatic HTTPS after pointing DNS at this server
sh scripts/deploy.sh --full --domain rag.example.com --proxy caddy

# Start Lite with Ollama and select your installed model in Studio
sh scripts/deploy.sh --lite --ollama

# Save and restore a Lite backup. Replace the path with the directory printed by --backup.
sh scripts/deploy.sh --lite --backup
sh scripts/deploy.sh --lite --restore "./data/lite/backups/<timestamp>"
```

On Windows, use `.\scripts\deploy.ps1` with `-Full -Components postgres`, `-Full -Domain rag.example.com -Proxy caddy`, `-Ollama`, `-Backup`, or `-Restore <path>`. Use the same deployment mode, data directory, and proxy flags for upgrades and restores. [Docker Compose installation guide](https://docs.docker.com/compose/install/)

Caddy needs public DNS and inbound TCP ports 80 and 443 for automatic certificates. `--proxy nginx` provides an HTTP proxy for local access or for a deployment with separately configured TLS. Public deployments store generated credentials in the data directory's restricted `.env.deploy`. Use its `DELTARAG_BOOTSTRAP_TOKEN` to create the first administrator. When moving an existing local PostgreSQL volume to a public deployment, rotate its database password and supply the new password before starting the public stack.

### Upgrade, auto-update, or extend a deployment

`scripts/deploy.sh` applies to **Lite (`--lite`), Full (`--full`), Demo (`--demo`), Demo on Full (`--demo-full`), and Lite-to-Full** deployments. Reuse the same port and data directory as the running stack (include `--full` or `--demo` when targeting those modes):

```bash
# Upgrade in place to the latest published GHCR release (or pin a tag such as --version v0.2.5)
sh scripts/deploy.sh --upgrade --version latest
sh scripts/deploy.sh --full --latest

# Preserve Lite data and migrate selected components to Full
sh scripts/deploy.sh --lite-to-full --components postgres,redis

# Enable background auto-update (polls GitHub Releases every 60 min; asks for confirmation first)
sh scripts/deploy.sh --auto-update
# Optional: also fetch origin/main and merge it into this checkout on the same schedule
sh scripts/deploy.sh --auto-update --auto-sync
sh scripts/deploy.sh --auto-sync
sh scripts/deploy.sh --auto-update-status
sh scripts/deploy.sh --auto-update-disable
```

Omit `--version` (or pass `--latest`) to pull `latest`. Full mode defaults to PostgreSQL, Qdrant, RustFS and Redis. Lite-to-Full keeps a SQLite snapshot and local attachments. Upgrades save a pre-upgrade backup and restart the previous app image if the new one fails its health check. Full and `--demo-full` backups are PostgreSQL dumps (`deltarag.dump`). Lite and `--demo` backups copy the SQLite file. Auto-update skips a release tag after three failed attempts, and `--auto-update-status` names those tags. `--auto-sync` fetches `origin/main` and merges it into this checkout. A dirty tree, a detached HEAD, or a merge conflict is left unchanged, and a second run waits while the first holds the lock. `data/lite`, `data/dev`, `data/demo`, `data/demo-production`, and `data/demo-full` are gitignored, so a running deployment's databases, backups, and keys do not count as uncommitted changes. Use `--plan` to preview a deployment or update schedule and `--uninstall` to remove containers while preserving data and volumes.

Full deployments can opt into Docling layout parsing without a separate app image. Include `docling` alongside the backing components you want to keep:

```bash
sh scripts/deploy.sh --full --components postgres,qdrant,rustfs,redis,docling --upgrade
```

The app container stays the standard image (`latest` or `vX.Y.Z`). The `docling` component starts `ghcr.io/docling-project/docling-serve:v1.41.0` on the compose network only, with no published host port, and sets `DELTARAG_DOCLING_SERVE_URL=http://docling:5001`. A source checkout can omit `--upgrade` and still pulls that sidecar. On Windows, use `-Full -Components 'postgres,qdrant,rustfs,redis,docling' -Upgrade`. An installed `docling` extra keeps using the in-process SDK. The sidecar asks Docling for JSON provenance and DeltaRAG crops PDF regions locally; scanned-page OCR and PyMuPDF fallback stay in the app. For regional visual retrieval, configure a vision-capable embedder and reranker as well. See [embedding dimensions and compatibility](docs/EMBEDDING_DIMENSIONS.md).

When upgrading a deployment that used a DeltaRAG `-docling` image, update this checkout and its deployment scripts before upgrading the app. The Docling Serve integration requires a DeltaRAG build that includes the HTTP parser.

Auto-update adapts automatically to the host OS — **macOS** (`launchd` LaunchAgent), **Linux** (`systemd --user` timer or user `crontab`), and **Windows PowerShell** (`.\scripts\deploy.ps1 -AutoUpdate` via Task Scheduler) — and always prompts for explicit user approval before registering a persistent startup/background task (pass `--yes` / `-Yes` for headless automation).

### Online Demo Mode (zero API cost, 1-click viewer sandbox)

Set `DELTARAG_DEMO_MODE=true` to add a **Demo** tab alongside **Sign in** and **Sign up**. The Demo tab is selected by default and opens a read-only sandbox in one click. The sandbox uses its own SQLite database, file storage, and mock models. It comes with a 50-page PDF in five revisions, SLA and privacy-policy diffs, financial charts, a showcase chat, and a benchmark report. Normal accounts use the deployment's own data, models, and signup policy.

```sh
# Local demo preview (http://127.0.0.1:18080)
./scripts/deploy.sh --demo

# Demo entry beside a Full deployment (PostgreSQL/Qdrant/RustFS/Redis + SQLite sandbox)
./scripts/deploy.sh --demo-full

# Public demo with Caddy (automatic HTTPS) or Nginx (multi-zone rate limiting)
./scripts/deploy.sh --demo --proxy caddy --domain demo.example.com
./scripts/deploy.sh --demo --proxy nginx --bind 0.0.0.0

# Windows PowerShell
.\scripts\deploy.ps1 -Demo
```

`--demo` runs the single-container Lite sandbox. `--demo-full` keeps the enterprise backing services for real accounts and adds the same sandbox beside them, which is the choice when production already needs PostgreSQL/ParadeDB, Qdrant, RustFS and Redis. `deploy.ps1 -Demo` covers the Lite sandbox only.

Capture a golden snapshot and schedule periodic resets with `./scripts/demo_reset.sh --snapshot` and `./scripts/demo_reset.sh --reset`. [Online Demo Mode guide](docs/ONLINE_DEMO_MODE.md)



### 1. Local Development (Zero-Docker)

From the repository root on macOS, Linux, or WSL, with `uv`, Node.js, `pnpm`, and `curl` installed:

```bash
./scripts/dev.sh
```

Open [Studio](http://127.0.0.1:5173/login) when the script reports readiness. **Demo** opens the preloaded sandbox. **Sign up** creates the first administrator in the development database. The script installs dependencies from the lockfiles, starts FastAPI on port `8000` and Vite on port `5173` with hot reload, and stops both on Ctrl+C. It stores account and sandbox data under `data/dev/`. Use `DELTARAG_DEMO_MODE=false ./scripts/dev.sh` to preview a standard login page or `./scripts/dev.sh --help` for port and data-directory overrides.

The local stack uses SQLite, local CAS, and mock embeddings by default. Models can be configured in **Settings → Models**. Install `--extra docling` for local Docling layout parsing or use the [Full deployment sidecar](#upgrade-auto-update-or-extend-a-deployment).

From **Sample Datasets** on the Overview page, normal accounts can import BEIR SciFact, NFCorpus, FiQA-2018, HotpotQA, ViDoRe TAT-DQA, and NIST FIPS 203. To prepare them ahead of time, run `uv run python benchmarks/prepare_studio_samples.py`. [Sample protocol](docs/STUDIO_SAMPLE_DATASETS.md)

### 2. Production Stack (Docker Compose)

**Storage note:** RBAC state writes use database-level CAS optimistic locking (`compare_and_put_setting`). Same-document writes take a database lease, so a Full PostgreSQL deployment can run more than one API worker against one database. Git pushes for a collection still use a process-local lock, so deliver those pushes to one worker. Lite SQLite mode should run a single API writer per database file. Schema evolution is tracked in `schema_migrations`.

GitHub document import is generally available. Google Drive, SharePoint, OneDrive, Notion, Feishu/Lark, and Confluence Cloud are Beta: responses are capped at 8 MB, polling defaults to five minutes, and deleting a source file keeps the imported copy and its history. WeChat iLink is Preview until a real-account round trip is recorded. Parser settings can use Docling, PyMuPDF, a MinerU container, or the official MinerU cloud at `https://mineru.net/api/v4`. The cloud API key is saved in Settings and is not shown again. See [Document connectors](docs/CONNECTORS.md).

The `app` service builds the React Studio and serves it alongside FastAPI on
the same origin. ParadeDB is the default storage. The `enterprise` profile
also starts the optional Qdrant, Redis and RustFS services. Default host ports avoid common service conflicts: Studio `:18080`, ParadeDB `:15432`, Qdrant `:16333`/`:16334`, Redis `:16379`, RustFS `:19000`/`:19001`, vLLM `:18001`–`:18003`, Ollama `:21434`.

```bash
# For a fresh database only, set a private one-time token for creating the first admin.
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

Open `http://127.0.0.1:18080` for Studio or `/api/v1/system/health` for the API health check.
Enter the bootstrap token when creating the first platform administrator. PostgreSQL can serve more
than one API process. Keep a single writer on a Lite SQLite file, and stop a host API process before
the Compose API writes to the same data.
The stack keeps PostgreSQL data in its named volume and reuses the host `./data` directory for
blobs and encrypted settings' master key. A different directory can be selected with
`DELTARAG_DATA_DIR`. Use HTTPS and set `DELTARAG_COOKIE_SECURE=true` before binding the
application for remote access. Database and storage service ports bind to loopback by default.

If a local proxy resolves public names to synthetic `198.18.0.0/15` addresses,
set `DELTARAG_WEB_FETCH_DOH_URL` to a trusted HTTPS JSON DNS resolver such as
`https://1.1.1.1/dns-query`. Built-in fetch uses it only for those synthetic
answers and still connects only to verified public addresses.

For releases, download the matching `deltarag-compose-vX.Y.Z.tar.gz` archive
from GitHub Releases and extract it into a deployment directory. The included
`.env` pins the matching GHCR image and enables Qdrant, RustFS and Redis.
From that directory, start the published release with:

```bash
DELTARAG_BOOTSTRAP_TOKEN='<your-first-admin-token>' docker compose -f docker-compose.yml -f compose.ghcr.yml up -d --wait --pull always
```

First-time package publication may need its GHCR visibility set to public in the repository
owner's package settings to permit anonymous pulls. Existing installs keep their PostgreSQL
volume and data directory. Current vector retrieval uses Qdrant with PostgreSQL verification;
historical and lexical retrieval use PostgreSQL. RustFS keeps content-addressed objects under
their existing keys, and local files are retained during migration and for rollback.

Or use the interactive initializer (writes `deltarag.yaml`, installs extras, and can start the stack):

```bash
uv run deltarag-setup                  # prompts: local / enterprise / vllm
uv run deltarag-setup --yes --profile enterprise --start
uv run deltarag-setup --yes --profile vllm --probe-vllm
```

`vllm` starts three OpenAI-compatible servers when an NVIDIA GPU is present: embeddings on `:18001` (`vllm serve --runner pooling`), rerank on `:18002`, and chat on `:18003` (overridable via `VLLM_EMBED_PORT`, `VLLM_RERANK_PORT`, `VLLM_LLM_PORT`). When DeltaRAG runs inside Docker and connects to a host-local vLLM or Ollama process, Compose maps `host.docker.internal:host-gateway` and local loopback URLs automatically fall back to `host.docker.internal` (ensure host vLLM listens on `--host 0.0.0.0`, not `127.0.0.1` only). DeltaRAG calls embeddings with vLLM's chat-embeddings body (`messages` + `continue_final_message`), and falls back to a plain `input` body for text-only pooling servers. On Apple Silicon the CUDA image cannot run. `uv run deltarag-setup --yes --profile vllm --probe-vllm` reports that, and `--allow-download --start-vllm` installs PyPI `vllm-metal` and serves a small chat model on `:8003`. That package does not implement `/v1/embeddings` or `/v1/rerank`, and it answers `stream: true` with one JSON body. DeltaRAG accepts that body as a single chat delta. Pass `--allow-download` only after checking disk space.

### Ollama compatibility

In **Settings → Model Services**, choose **Ollama (Compatibility)** for text embeddings or chat. Enter the local server URL (`http://127.0.0.1:11434` for host Ollama, or `http://127.0.0.1:21434` / `http://ollama:11434` when started via Docker Compose `--ollama`) and select an installed model. For embeddings, set the model's vector dimensions, such as 384 for `all-minilm`. Use a new knowledge base when switching embedding models. Chat tool calling and image input depend on the selected model.

Start the optional CPU container and pull an embedding model:

```bash
docker compose --profile ollama up -d --wait ollama
docker compose exec ollama ollama pull all-minilm
```

The Ollama adapter uses the local service without API credentials. Keep a separate provider for visual embeddings or reranking.

### 3. MCP Server

```bash
# Stdio transport (Grok Build, Claude Desktop, Windsurf, Cline)
uv run deltarag-mcp

# Streamable HTTP transport
uv run deltarag-mcp --transport streamable-http --port 8001
```

---

## Configuration

DeltaRAG loads `deltarag.yaml` (if present) and supports UI-managed encrypted overrides stored in `system_settings`. Key environment variables:

| Variable | Description |
| :--- | :--- |
| `DASHSCOPE_API_KEY` | Alibaba Cloud Bailian (DashScope) API key for `qwen3-vl-*` and chat models |
| `JINA_API_KEY` | Jina AI API key for `jina-embeddings-v4/v3` and `jina-reranker-m0/v3.5/v3` |
| `DELTARAG_ADMIN_TOKEN` | Optional static admin bearer token for headless settings API access |
| `DELTARAG_MASTER_KEY` | Optional Fernet master key for encrypting stored provider secrets |
| `DELTARAG_POSTGRES_RLS_ENABLED` | Optional PostgreSQL Row-Level Security enforcement (`true` with non-superuser `DELTARAG_POSTGRES_RLS_ROLE`) |
| `TAVILY_API_KEY` / `EXA_API_KEY` / `DEEPSEEK_API_KEY` | Optional live web search keys for AI Chat, including DeepSeek Search |

See [deltarag.example.yaml](deltarag.example.yaml) for the complete schema.

### Platform configuration snapshots

Sign in as a platform administrator and open **Settings → About** to export the current platform configuration as JSON. The snapshot omits credentials and workspace data. To import a snapshot, review the old and new values and confirm the changes. Import supports Lab, retrieval engine and parser settings, plus selected parameters for models already configured on the destination. The preview lists deployment, identity, and platform resource settings that require manual setup. Destination credentials are preserved.

---

## Project Structure

```text
DeltaRAG/
├── src/deltarag/
│   ├── auth.py               # Multi-tenant RBAC, sessions, profile & workspace ownership
│   ├── config.py             # Pydantic configuration models & YAML loader
│   ├── models.py             # API & domain schemas
│   ├── engine/               # Delta diff, retrieval, TOC semantics, chat engine, demo seeding
│   ├── interfaces/           # FastAPI REST/SSE API & FastMCP server
│   ├── parsers/              # Stage-0 page skip, Docling, PyMuPDF, and remote MinerU
│   ├── cli/                  # deltarag command: local library, remote client, sync, and eval
│   ├── providers/            # DashScope, Jina AI, vLLM, Ollama, OpenAI-compatible & mock providers
│   └── storage/              # SQLite, PostgreSQL/pgvector, CAS, Qdrant/Redis/S3 adapters
├── frontend/                 # React 19 + Vite + TypeScript + Tailwind CSS v4 Studio UI
├── benchmarks/               # Official BEIR, ViDoRe & Stage-0 evaluation harnesses
├── tests/                    # Automated pytest suite (core, algorithms, RBAC, chat, MCP)
├── docs/                     # Architecture notes, problem statement & audit roadmaps
├── CHANGELOG.md              # Release history (Keep a Changelog + SemVer)
└── docker-compose.yml        # Production infrastructure stack
```

---

## Testing & Quality

```bash
# Backend unit & integration tests
uv run pytest -q tests/

# Backend lint
uv run ruff check src/ tests/

# Frontend typecheck & production build
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

## Roadmap

DeltaRAG is in a consolidation phase. The research tracks below remain claims that can be checked. The product surface is no longer fully frozen: the official Python package in [docs/design/deltarag-python-package.md](docs/design/deltarag-python-package.md) shipped in **v0.3.6**. Other product changes stay limited to defect fixes and what an experiment needs.

| Track | Next milestone | Why it matters |
| :--- | :--- | :--- |
| **Cost boundary** | Map the incremental/rebuild cost ratio across change fraction × layout drift, and state where incremental loses | Exp 7A already shows a 1.6× loss on a heavily reflowed manual; the boundary, not the average, is the finding |
| **Identity vs location** | Report reuse ratio and citation drift as a pair on a held-out split | The 96.44% drift figure is the thesis, and it needs a number that was never used for tuning |
| **LivingDocBench** | Run the benchmark with DeltaRAG uninstalled, against at least two external systems | A benchmark that the reference implementation cannot tune against |
| **Baselines** | Promote naive full rebuild and a hash/CDC incremental pipeline to first-class comparators | Comparing only expensive graph stacks overstates the contribution |
| **Python package** | Done in v0.3.6: `pip install deltarag`, one engine for local and remote use, with the CLI, directory sync, browser login, MCP, local Studio, and `deltarag eval`. Done in v0.3.7: `deltarag login --device`, and `sync --pull` of a stored original file, including binary files. Done in v0.3.8: a Git push imports every supported file and refuses a tree over 5000 files, ingest failure is visible to the client, identical or line-ending-only text keeps the current version, an unconfirmed bound-file commit exits 7, a symlink that leaves the directory is rejected, `deltarag eval` refuses the DeltaRAG home, `deltarag doctor` reports the config file, a SQLite backup hint, and credential-file mode, and release notes record package sizes. Still open: Windows keychain and path checks. Design: [deltarag-python-package.md](docs/design/deltarag-python-package.md) | A laptop and a hosted instance share the same versioned knowledge engine. Git stays optional |
| **Product** | The package above shipped in v0.3.6. Other surface changes remain defect fixes and the demo sandbox | Unrelated features still stay outside the research claims above |

Until one of the research tracks produces a checkable result, the following stay out of scope: new connectors, authentication beyond the CLI flow in the package design, further deployment targets, and retrieval features that do not map to a track above. The Python package shipped in v0.3.6. Device-code login and original-byte pull shipped in v0.3.7. The v0.3.8 Git, sync, and doctor checks are listed in the Python package row. Windows credential and path checks remain open. The four research tracks remain open.

Every result — including the negative ones — is indexed in [docs/ALPHA_AUDIT_AND_ROADMAP.md](docs/ALPHA_AUDIT_AND_ROADMAP.md), with the protocol, evidence files and stated limits behind each number.

---

## Changelog & License

- Release history is maintained in [CHANGELOG.md](CHANGELOG.md) following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).
- Licensed under the [Apache License 2.0](pyproject.toml).
