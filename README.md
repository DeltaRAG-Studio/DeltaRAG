<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>Incremental Multimodal RAG Engine with Three-Partition Bi-Temporal Isolation, Multi-Tenant RBAC &amp; MCP Integration</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11%20--%203.13-3776AB?style=flat-square" alt="Python 3.11-3.13" />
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
**DeltaRAG** is a production-oriented incremental multimodal retrieval engine and workbench built for rapidly evolving, visually rich document corpora (PDFs, financial reports, technical specs, policies, and runbooks). Indexing uses deterministic parsing and incremental chunk reuse, with support for bitemporal version isolation and zero-OCR visual retrieval. It runs without a generative model. Hosted embeddings may incur charges.

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG Cover" width="680" />
</p>

## Studio showcase

English interface in light mode, using public sample documents.

| Overview | Historical search |
| --- | --- |
| [![Overview](docs/screenshots/overview.png)](docs/screenshots/overview.png) | [![Historical search](docs/screenshots/historical-search.png)](docs/screenshots/historical-search.png) |
| **Outline ring** | **Outline treemap** |
| [![Outline ring](docs/screenshots/outline-ring.png)](docs/screenshots/outline-ring.png) | [![Outline treemap](docs/screenshots/outline-treemap.png)](docs/screenshots/outline-treemap.png) |

[Version comparison](docs/screenshots/version-comparison.png)

## Why DeltaRAG?

| Capability | Static RAG | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **Indexing LLM Cost** | Low / None | High (entity/relation extraction per update) | **No generative model required** |
| **Incremental Document Updates** | Full re-embed & re-index | Full / partial graph rebuild | **Page skipping and chunk reuse** |
| **Stale / Deleted Clause Recall** | Frequent ghost chunks | Orphan graph entities | **Bitemporal filtering of outdated content** |
| **Charts, Tables & PDF Visuals** | Lossy OCR / VLM captioning | Text-centric | **Zero-OCR visual embeddings** (`visual_region` + CAS) |
| **Historical Audits & Time-Travel** | Not supported | Limited | **Point-in-Time (`at_time`)** & **Cross-Version Diff** |
| **Multi-Tenant Access Control** | External wrapper needed | Single workspace | **Built-in Workspace Isolation & Per-Workspace RBAC** |

---

## Architecture

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / Images"] --> Skip["Stage-0 Page Skip\n& Docling / MinerU Parser"]
  Skip --> Diff["Exact Delta Diff Engine\nBLAKE3 + Perceptual Hash + Anchor Align"]
  Diff --> Hot["chunks_active\n(CURRENT · Hot HNSW + BM25)"]
  Diff --> Staged["chunks_staged\n(Future valid_from)"]
  Diff --> Cold["chunks_history\n(Superseded · Bi-Temporal Audit)"]
  Diff --> CAS["Content-Addressed Blob Store\n(Local CAS / RustFS S3)"]

  Query["Query (Text + Image + Temporal Mode)"] --> Recall["Multi-Channel Recall\nDense Text · Visual Multimodal · BM25"]
  Hot --> Recall
  Cold --> Recall
  Recall --> Fuse["PoTAS / RRF Fusion\n+ TOC Tree Boost + Reranker"]
  Fuse --> Studio["DeltaRAG Studio UI\nAI Chat · Playground · Treemap · Diff"]
  Fuse --> MCP["MCP Server (6 Tools)\nGrok Build · Claude · Windsurf · VS Code"]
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

---

## Key Features

- **Exact Incremental Delta Diff**: Stage-0 PDF page-stream fast skip combined with BLAKE3 exact content hashing, perceptual visual hashing, and cross-version anchor alignment (`reused`, `shifted`, `inserted`, `expired`).
- **Three-Partition Bi-Temporal Isolation**: Strict separation between `chunks_active` (live), `chunks_staged` (scheduled future effective dates), and `chunks_history` (archived versions) supporting `latest`, `point_in_time`, and `timeline_diff` retrieval modes.
- **Knowledge-base interoperability**: export a knowledge base as an OKF v0.3 bundle (Markdown + YAML frontmatter, Git-native) and import one back, plus NLWeb `/ask` and OpenAI vector-store search shapes for compatible clients.
- **Usage and benchmarks**: `/usage` attributes token spend to source, model and member (exact when the provider reports it, otherwise explicitly estimated); `/benchmark` runs BEIR-protocol evaluation on built-in and public datasets, replays each query, and compares full runs with LlamaIndex, Haystack or published BEIR baselines.
- **HTTP tool API**: `/settings/api` issues scoped workspace keys for retrieval, outlines, time travel, ingestion and benchmarks — with authentication and collection-level authorization.
- **Model pool and per-KB bindings**: configure several embedding, rerank, and chat models from different vendors, then bind each knowledge base to its own models and vector width. Bases that already hold vectors lock their embedding model, and multimodal bases require vision-capable models.
- **Model catalogue**: a curated baseline with embedding widths and vision support, enriched live from models.dev and OpenRouter (context, modalities, reasoning), importable into the pool in one click.
- **Native Multimodal & Multi-Provider**: First-class support for **Alibaba Cloud Bailian (DashScope)**, **Local vLLM**, and **OpenAI-compatible APIs** (with multi-chat-model selection and encrypted API key storage).
- **DeltaRAG Studio Workbench**:
  - **AI Chat**: Agentic streaming chat with tool-calling traces, collapsible reasoning blocks, multi-model switcher, inline Markdown media rendering, and clickable side-panel document citations.
  - **Interactive Structure Explorer (`/tree`)**: Nested proportional **Treemap** and concentric **Sunburst** views for collection composition, visual-region density, and 4-state version diffs.
  - **Diff Workbench (`/diff/:lineageId`)**: Interactive version chunk timeline with animated delta flows, scrubber, and visual region side-by-side comparison.
  - **Retrieval Playground (`/playground`)**: Live multi-channel recall & stacked score-attribution breakdown across Text Vector, Visual Multimodal, and BM25 channels.
- **Multi-Tenant RBAC & Profile Management**: Logical workspace isolation for collections and conversations, per-workspace role overrides (`admin` / `member` / `viewer` / `pending`), role-gated settings routes, direct member management, and personal profile/avatar/password controls (`/settings/profile`).
- **Knowledge bases, chat, and updates**: `/kb` manages the current workspace's knowledge bases, including the creator, rename, description, and delete. Sidebar Chat lists recent conversations by time and can rename or delete them. The chat page exports the open thread as TXT, JSON, or Markdown. **Settings → About** checks [GitHub Releases](https://github.com/DeltaRAG-Studio/DeltaRAG/releases) for a newer version.
- **MCP Ecosystem**: Built-in 6-tool MCP server (`search_latest`, `time_travel_search`, `compare_versions`, `browse_doc_tree`, `list_documents`, `upsert_text`) with one-click setup for **Grok Build**, **Claude Desktop**, **Claude Code**, **VS Code**, **Windsurf**, and **Codex CLI**, plus external MCP server aggregation and custom Skills.

---

In v0.2.4, About shows release notes before upgrading and credits open-source projects. Knowledge-base settings bring editing and access control into one dialog. Studio also supports shared conversations and browser-based Markdown editing.

## Quick Start

### One command (lightweight)

With Docker only: one container serves Studio and the API with SQLite and local blobs under `./data/lite`.

On Linux, install Docker Engine and the Docker Compose plugin, then run from the repository root. [Docker installation guide](https://docs.docker.com/compose/install/)

**Linux**

```sh
sh scripts/deploy.sh
```

**macOS / Git Bash / WSL**

```sh
./scripts/deploy.sh
```

**Windows PowerShell**

```powershell
.\scripts\deploy.ps1
```

Open `http://127.0.0.1:8080` and use the data directory’s `.bootstrap-token` to register the first administrator. Add `--full` (`-Full` on PowerShell) for the enterprise stack. [Deployment and API details](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

### Upgrade, auto-update, or extend a deployment

`scripts/deploy.sh` applies to **Lite (`--lite`), Full (`--full`), Demo (`--demo`), and Lite-to-Full** deployments. Reuse the same port and data directory as the running stack (include `--full` or `--demo` when targeting those modes):

```bash
# Upgrade in place to the latest published GHCR release (or pin a tag such as --version v0.2.5)
sh scripts/deploy.sh --upgrade --version latest
sh scripts/deploy.sh --full --latest

# Preserve Lite data and migrate selected components to Full
sh scripts/deploy.sh --lite-to-full --components postgres,redis

# Enable background auto-update (polls GitHub Releases every 5 min; asks for confirmation first)
sh scripts/deploy.sh --auto-update
sh scripts/deploy.sh --auto-update-status
sh scripts/deploy.sh --auto-update-disable
```

Omit `--version` (or pass `--latest`) to pull `latest`. Omit `--components` to enable PostgreSQL, Qdrant, RustFS and Redis. Add `vllm` or `ollama` as needed. Selecting Qdrant also starts PostgreSQL. The transition stops Lite briefly, keeps a SQLite snapshot and preserves local attachments. Use `--plan` to preview any deployment or auto-update schedule.

Auto-update adapts automatically to the host OS — **macOS** (`launchd` LaunchAgent), **Linux** (`systemd --user` timer or user `crontab`), and **Windows PowerShell** (`.\scripts\deploy.ps1 -AutoUpdate` via Task Scheduler) — and always prompts for explicit user approval before registering a persistent startup/background task (pass `--yes` / `-Yes` for headless automation).

### Online Demo Mode (zero API cost, 1-click viewer sandbox)

Launch a public-safe read-only sandbox powered by Lite + Mock multimodal models (`DELTARAG_DEMO_MODE=true`). Startup automatically seeds a 50-page 5-revision PDF, SLA/Privacy multi-version diffs, financial charts with scheduled future guidance, a showcase chat, and a BEIR benchmark report; visitors enter in 1 click without registration, while global settings, `stdio` MCP, `web_fetch`, and open signup stay locked.

```sh
# Local demo preview (http://127.0.0.1:8080)
./scripts/deploy.sh --demo

# Public demo with Caddy (automatic HTTPS) or Nginx (multi-zone rate limiting)
./scripts/deploy.sh --demo --proxy caddy --domain demo.example.com
./scripts/deploy.sh --demo --proxy nginx

# Windows PowerShell
.\scripts\deploy.ps1 -Demo
```

Capture a golden snapshot and schedule periodic resets with `./scripts/demo_reset.sh --snapshot` and `./scripts/demo_reset.sh --reset`. [Online Demo Mode guide](docs/ONLINE_DEMO_MODE.md)



### 1. Local Development (Zero-Docker)

Defaults to embedded SQLite + FTS5 + local CAS + mock embedder so you can explore immediately without external services, then switch to Bailian / vLLM / OpenAI-compatible providers directly in **Settings → Models**.

```bash
# 1. Install backend dependencies (Python 3.12 via uv)
uv sync --python 3.12 --extra dev

# Optional: enable IBM Docling full PDF/DOCX/PPTX parser & PostgreSQL driver
uv sync --python 3.12 --extra docling --extra postgres

# 2. Start FastAPI backend with hot reload
uv run uvicorn deltarag.interfaces.api:app --reload --port 8000

# 3. Install & start React + Vite Studio UI
pnpm --dir frontend install
pnpm --dir frontend dev
```

Open `http://localhost:5173`, create the initial workspace admin account, and click **Sample Datasets** on the Overview page to import the six public samples: BEIR SciFact, NFCorpus, FiQA-2018, HotpotQA, ViDoRe TAT-DQA, and NIST FIPS 203.

Prepare the public Studio samples with `uv run python benchmarks/prepare_studio_samples.py`. [Sample protocol](docs/STUDIO_SAMPLE_DATASETS.md)

### 2. Production Stack (Docker Compose)

**Deployment limit:** Run one DeltaRAG API worker and one replica per database with RBAC enabled. Users, workspaces, and sessions share a settings record, and its write lock is process-local. Multiple workers or replicas sharing the database can lose concurrent updates.

The `app` service builds the React Studio and serves it alongside FastAPI on
the same origin. ParadeDB is the default storage. The `enterprise` profile
also starts the optional Qdrant, Redis and RustFS services.

```bash
# For a fresh database only, set a private one-time token for creating the first admin.
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

Open `http://127.0.0.1:8080` for Studio or `/api/v1/system/health` for the API health check.
Enter the bootstrap token when creating the first administrator. Keep one API instance per
database. When moving from a host API process, stop it before using the Docker API for writes.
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

`vllm` starts three OpenAI-compatible servers when an NVIDIA GPU is present: embeddings on `:8001` (`vllm serve --runner pooling`), rerank on `:8002`, and chat on `:8003`. DeltaRAG calls embeddings with vLLM's chat-embeddings body (`messages` + `continue_final_message`), and falls back to a plain `input` body for text-only pooling servers. On Apple Silicon the CUDA image cannot run. `uv run deltarag-setup --yes --profile vllm --probe-vllm` reports that, and `--allow-download --start-vllm` installs PyPI `vllm-metal` and serves a small chat model on `:8003`. That package does not implement `/v1/embeddings` or `/v1/rerank`, and it answers `stream: true` with one JSON body. DeltaRAG accepts that body as a single chat delta. Pass `--allow-download` only after checking disk space.

### Ollama compatibility

In **Settings → Model Services**, choose **Ollama (Compatibility)** for text embeddings or chat. Enter the local server URL (default `http://127.0.0.1:11434`) and select an installed model. For embeddings, set the model's vector dimensions, such as 384 for `all-minilm`. Use a new knowledge base when switching embedding models. Chat tool calling and image input depend on the selected model.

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
| `DELTARAG_ADMIN_TOKEN` | Optional static admin bearer token for headless settings API access |
| `DELTARAG_MASTER_KEY` | Optional Fernet master key for encrypting stored provider secrets |
| `TAVILY_API_KEY` / `EXA_API_KEY` / `DEEPSEEK_API_KEY` | Optional live web search keys for AI Chat, including DeepSeek Search |

See [deltarag.example.yaml](deltarag.example.yaml) for the complete schema.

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
│   ├── parsers/              # Stage-0 page skip, Docling & MinerU layout parsers
│   ├── providers/            # DashScope, vLLM, OpenAI-compatible & mock providers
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

---

## Changelog & License

- Release history is maintained in [CHANGELOG.md](CHANGELOG.md) following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).
- Licensed under the [Apache License 2.0](pyproject.toml).
