<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <strong>繁體中文</strong> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.fr.md">Français</a> ·
  <a href="README.de.md">Deutsch</a> ·
  <a href="README.es.md">Español</a>
</p>

<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>免 LLM 構圖的增量多模態 RAG 引擎：三分區雙時態隔離、多租戶 RBAC 與 MCP 生態整合</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11%20--%203.13-3776AB?style=flat-square" alt="Python 3.11-3.13" />
  <img src="https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-61DAFB?style=flat-square" alt="React 19 + Vite" />
  <img src="https://img.shields.io/badge/MCP-Stdio%20%26%20HTTP-10B981?style=flat-square" alt="支援 MCP" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-2563EB?style=flat-square" alt="Apache-2.0 授權" />
</p>

---

**DeltaRAG** 是專為高頻演進、圖文混排知識庫（PDF、財報、技術規範、合規政策與維運手冊）打造的增量多模態檢索引擎與工作台。不同於靜態全量重建 RAG 或高 Token 消耗的知識圖譜框架（GraphRAG / LightRAG），DeltaRAG 在索引建置階段**零 LLM Token 消耗**，同時達成精確分塊複用、嚴格雙時態版本隔離與零 OCR 視覺文件檢索。

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG 封面圖" width="680" />
</p>

## 介面展示

以下為英文淺色介面，使用公開範例文件。

| 工作臺總覽 | 歷史檢索 |
| --- | --- |
| [![工作臺總覽](docs/screenshots/overview.png)](docs/screenshots/overview.png) | [![歷史檢索](docs/screenshots/historical-search.png)](docs/screenshots/historical-search.png) |
| **目錄環形圖** | **目錄矩形樹圖** |
| [![目錄環形圖](docs/screenshots/outline-ring.png)](docs/screenshots/outline-ring.png) | [![目錄矩形樹圖](docs/screenshots/outline-treemap.png)](docs/screenshots/outline-treemap.png) |

[版本比對](docs/screenshots/version-comparison.png)

## 為何選擇 DeltaRAG？

| 能力面向 | 傳統靜態 RAG | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **入庫 LLM 成本** | 低 / 無 | 極高（每次異動須抽取實體與關係） | **0 LLM Token**（確定性版面解析 + 雜湊差分） |
| **文件增量更新** | 全量重新切分與嵌入 | 局部或全量圖譜重建 | **93.33% 精確分塊複用**（Stage-0 頁略過 + BLAKE3） |
| **過期 / 刪除條款召回** | 常出現舊版幽靈片段 | 易殘留孤立圖譜實體 | **0% 幽靈召回**（三分區雙時態原子切換） |
| **圖表、表格與 PDF 頁面** | 依賴易損 OCR / VLM 描述 | 以純文字實體為主 | **零 OCR 原生視覺嵌入**（`visual_region` + CAS） |
| **歷史稽核與時間旅行** | 不支援 | 能力受限 | **任意時間點回溯（`at_time`）**與**跨版本 Diff** |
| **多租戶權限隔離** | 需外部自行封裝 | 單一工作區為主 | **內建工作區隔離與分區 RBAC 角色覆寫** |

---

## 系統架構

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / 圖片"] --> Skip["Stage-0 頁級略過\n& Docling / MinerU 解析"]
  Skip --> Diff["精確增量差分引擎\nBLAKE3 + 感知雜湊 + 錨點對齊"]
  Diff --> Hot["chunks_active\n(現行熱表 · HNSW + BM25)"]
  Diff --> Staged["chunks_staged\n(預約未來生效 valid_from)"]
  Diff --> Cold["chunks_history\n(歷史冷表 · 雙時態稽核)"]
  Diff --> CAS["內容定址儲存 CAS\n(本機 / RustFS S3)"]

  Query["查詢 (文字 + 圖片 + 時態模式)"] --> Recall["多路並行召回\n語意向量 · 視覺多模態 · BM25"]
  Hot --> Recall
  Cold --> Recall
  Recall --> Fuse["PoTAS / RRF 融合\n+ 目錄樹加權 + 精排"]
  Fuse --> Studio["DeltaRAG Studio 工作台\nAI 對話 · 檢索測試 · 結構檢視 · 變更台"]
  Fuse --> MCP["MCP Server (6 項工具)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## 實測基準表現

以官方業界基準搭配 `qwen3-vl-embedding` (1024d) + `qwen3-vl-rerank` 實測，索引階段 **0 LLM Token 消耗**（完整消融數據見 [benchmarks/BENCHMARK_REPORT.md](benchmarks/BENCHMARK_REPORT.md)）：

| 基準評測集 | 評測模式 | 核心指標 | 實測結果 |
| :--- | :--- | :--- | ---: |
| **BEIR SciFact** (NeurIPS 2021) | Accurate · PoTAS + 精排 | NDCG@10 / Recall@10 | **89.71%** / **99.33%** |
| **BEIR NFCorpus** (NeurIPS 2021) | Accurate · 醫學分級相關性 | MRR@10 / NDCG@10 | **92.22%** / **47.19%** |
| **ViDoRe TAT-DQA** (ICLR 2025) | **零 OCR** 純視覺財報 PDF 頁 | NDCG@5 / Recall@5 | **89.52%** / **92.00%** |
| **增量差分更新** | 40 篇 SciFact 論文合集 (`v1 → v2`) | 分塊複用率 / 加速倍率 | **93.33%** / **7.53x 加速** |
| **雙時態隔離稽核** | 軟刪除 + 歷史時間點回溯 | 過期幽靈召回 / 未來外洩 | **0.0%** / **0** |

---

## 核心特性

- **精確增量差分**：Stage-0 PDF 頁流預略過結合 BLAKE3 精確雜湊、感知圖像雜湊與跨版本錨點對齊（`reused` / `shifted` / `inserted` / `expired`）。
- **三分區雙時態隔離**：`chunks_active`、`chunks_staged` 與 `chunks_history` 原子隔離，原生支援 `latest`、`point_in_time` 與 `timeline_diff` 檢索模式。
- **原生多模態與多供應商**：支援**阿里百煉（DashScope）**、**本機 vLLM** 與 **OpenAI 相容介面**，可設定多組對話模型並加密儲存 API 金鑰。
- **DeltaRAG Studio 工作台**：涵蓋 AI 對話（含工具軌跡、內嵌媒體與側欄文件引用預覽）、互動式目錄面積圖（Treemap）與環形圖（Sunburst）、跨版本演化軌跡與多通道召回歸因分析。
- **多租戶 RBAC 與個人資料**：工作區級資料隔離、分區角色覆寫（`admin` / `member` / `viewer` / `pending`）、依角色控管設定頁子路由以及 `/settings/profile` 頭像/簡介/密碼管理。
- **MCP 生態整合**：內建 6 項 MCP 工具，一鍵串接 **Grok Build**、**Claude Desktop**、**Claude Code**、**VS Code**、**Windsurf** 與 **Codex CLI**，並支援聚合外部 MCP 服務與自訂 Skills。

---

## 快速開始

### 一鍵啟動（輕量模式）

輕量模式透過單一 Docker 容器提供 Studio 與 API。SQLite 和附件預設儲存在 `./data/lite`。

在 Linux 安裝 Docker Engine 和 Docker Compose 外掛後，從儲存庫根目錄執行。 [Docker 安裝文件](https://docs.docker.com/compose/install/)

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

開啟 `http://127.0.0.1:8080`，用資料目錄中的 `.bootstrap-token` 建立首位管理員。完整部署使用 `--full` 或 `-Full`。

v0.2.4 新增個人與工作區用量、可逐題檢視的檢索評測、具作用域的 API 金鑰、知識庫互通、Markdown 編輯與對話分享。「關於」可查看待更新版本的說明，知識庫的基本設定與權限共用一個視窗。 [部署與 API 文件](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

### 1. 本機零 Docker 啟動

```bash
# 1. 安裝後端相依套件（Python 3.12 + uv）
uv sync --python 3.12 --extra dev
# 選用：啟用 Docling 完整版面解析與 PostgreSQL 驅動
uv sync --python 3.12 --extra docling --extra postgres

# 2. 以熱重載模式啟動 FastAPI 後端
uv run uvicorn deltarag.interfaces.api:app --reload --port 8000

# 3. 安裝並啟動 React + Vite 前端工作台
pnpm --dir frontend install
pnpm --dir frontend dev
```

開啟 `http://localhost:5173`，註冊首位管理員帳號後，可在概覽頁點擊**範例資料集**匯入 6 組公開樣本：BEIR SciFact、NFCorpus、FiQA-2018、HotpotQA、ViDoRe TAT-DQA 與 NIST FIPS 203。先執行 `uv run python benchmarks/prepare_studio_samples.py` 準備樣本。

### 2. 生產環境部署（Docker Compose）

`app` 服務會建置 Studio，並與 FastAPI 同源提供。預設棧是 ParadeDB。`enterprise` profile 另起 Qdrant、Redis 與 RustFS。Compose 已提供 API 時，不要再另外執行 `deltarag-api`。

```bash
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

瀏覽器開啟 `http://127.0.0.1:8080`。建立第一位管理員時填入該一次性權杖。

已發布版本可下載 `deltarag-compose-vX.Y.Z.tar.gz` 後啟動：

```bash
DELTARAG_BOOTSTRAP_TOKEN='<your-first-admin-token>' docker compose -f docker-compose.yml -f compose.ghcr.yml up -d --wait --pull always
```

或使用初始化程式：

```bash
uv run deltarag-setup
uv run deltarag-setup --yes --profile enterprise --start
```

### 3. 啟動 MCP Server

```bash
# Stdio 傳輸
uv run deltarag-mcp

# Streamable HTTP 傳輸
uv run deltarag-mcp --transport streamable-http --port 8001
```

---

## 測試與品質驗證

```bash
uv run pytest -q tests/
uv run ruff check src/ tests/
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

---

## 更新日誌與授權

- 版本異動記錄維護於 [CHANGELOG.md](CHANGELOG.md)，遵循 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) 與 [語意化版本 2.0.0](https://semver.org/) 規範。
- 本專案採用 [Apache License 2.0](pyproject.toml) 授權條款。
