<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG Cover" width="680" />
</p>

# DeltaRAG

**LLM-Free Incremental Multimodal RAG Engine with Bi-Temporal Version Isolation & TOC Tree Navigation.**

DeltaRAG solves the core failure modes of static RAG and heavy graph-ingestion frameworks (GraphRAG / LightRAG / LLM Wiki) on rapidly evolving, visually rich document corpora:

- **Zero Full Re-Index (Exact Delta Diff)**: Stage-0 PDF page-stream fast skip + Docling regional extraction + exact content hash (`xxHash64`) reuse. Unchanged sections and shifted charts incur **0 embedding calls** and **0 LLM tokens**.
- **Bi-Temporal Version Isolation (Hot/Cold Partitioning)**: Active chunks (`CURRENT`) live in a clean hot table (`chunks_active`); superseded/deleted chunks move atomically to `chunks_history` with `[valid_from, valid_to)` intervals—guaranteeing **0% stale ghost recall** while supporting `Point-in-Time` time-travel audits and `Timeline Diff` evolution chains.
- **Native Multimodal + Multi-Provider**: First-class support for **Alibaba Cloud Bailian (DashScope `qwen3-vl-embedding` 1024d / `qwen3-vl-rerank`)**, **Local vLLM (`Qwen3-VL-Embedding-2B` / `Qwen3-VL-Reranker-2B`)**, and **OpenAI-compatible providers**.
- **Hybrid Vector-to-Tree + MCP**: Combines dense multimodal search + ParadeDB BM25 + zero-LLM JSONB **Temporal TOC Tree** (`compare_versions` & `browse_doc_tree`), exposed via a 6-tool **MCP Server** and a **React + Vite Studio Workbench**.

---

## Quick Start (Zero-Docker Local Demo)

```bash
# 1. Install backend dependencies (Python 3.12 via uv)
uv sync --python 3.12 --extra dev
# Optional: enable IBM Docling full PDF/DOCX/PPTX layout parser & PostgreSQL driver
uv sync --python 3.12 --extra docling --extra postgres

# 2. Start FastAPI backend (defaults to SQLite + local mock embedder if no API key set;
#    set DASHSCOPE_API_KEY or copy deltarag.example.yaml -> deltarag.yaml for Bailian/vLLM)
uv run uvicorn deltarag.interfaces.api:app --reload --port 8000

# 3. Start React + Vite Studio UI
pnpm --dir frontend install
pnpm --dir frontend dev
```

Open `http://localhost:5173` and click **Load Demo Docs (v1 → v2)** on the Overview page to inspect live delta diffing, visual chart comparison, time-travel search, and TOC tree diffing.

## Production Storage (ParadeDB: PostgreSQL + pgvector + BM25)

```bash
docker compose up -d
cp deltarag.example.yaml deltarag.yaml
# Set storage.backend: "postgres" and configure your embedding/reranker provider in deltarag.yaml
```

## MCP Server (Cursor / Claude Desktop)

```bash
# Stdio transport (default for Cursor / Claude Desktop)
uv run deltarag-mcp

# Streamable HTTP transport
uv run deltarag-mcp --transport streamable-http --port 8001
```
