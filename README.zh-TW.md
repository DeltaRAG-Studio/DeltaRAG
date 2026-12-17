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
  <strong>維護優先的知識引擎：為持續修訂的文件而設計</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11.5%20--%203.13-3776AB?style=flat-square" alt="Python 3.11.5-3.13" />
  <img src="https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-61DAFB?style=flat-square" alt="React 19 + Vite" />
  <img src="https://img.shields.io/badge/MCP-Stdio%20%26%20HTTP-10B981?style=flat-square" alt="支援 MCP" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-2563EB?style=flat-square" alt="Apache-2.0 授權" />
</p>

---

**DeltaRAG** 是一套為持續修訂文件而設計的「維護優先」知識引擎。主流檢索架構會在入庫階段先花生成式模型的預算，預判知識日後如何被使用，來源文件一改版就要再付一次；DeltaRAG 讓入庫維持確定性處理，把理解推遲到查詢時：單一區域修改只重算受影響的頁面，未變更的文字沿用既有向量，內容位置改變則只重建引文錨點。

它刻意把三件事分開，因為真實修訂會讓它們彼此不一致：

- **內容身分**：一段文字說了什麼。BLAKE3 內容雜湊讓完全相同的文字跨版本重用向量。
- **證據位置**：這段文字被引用在何處。在 2,551 頁的真實修訂研究中，7,019 個重用區塊中有 6,769 個（96.44%）發生頁碼或章節漂移；只重用內容而不遷移引文，會無聲地讓每個引用失效。
- **有效時間**：這段文字何時才是現行依據。雙時態分區把已廢止與尚未生效的內容擋在當前答案之外。

入庫不需要生成式模型。查詢期重排序是可選項，外部模型也可以透過 MCP 驅動檢索。託管嵌入與重排序服務仍可能計費。

**範圍。** 這是一套研究平台與參考實作，不是通用企業產品。它最強的地方是語料被持續修訂、維護成本占主導的場景：技術標準、法規、合約、工程規範、財報申報。它並不打算贏下每個排行榜：在 ViDoRe TAT-DQA 全量切分上，頁級單向量檢索的 Page Recall@4 為 78.3%，多向量 MaxSim 為 88.3%；多跳問題仍弱於圖預計算；增量維護也不總是更便宜——在一份版面大幅重排的 696 頁手冊上，它比全量重建慢 1.6 倍。這些邊界是被量測並如實報告的，而不是被藏起來。

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG 封面圖" width="680" />
</p>

## 介面展示

以下為英文淺色介面，使用公開範例文件。

| 工作臺總覽 | 歷史檢索 |
| --- | --- |
| [![工作臺總覽](docs/screenshots/overview.jpg)](docs/screenshots/overview.jpg) | [![歷史檢索](docs/screenshots/historical-search.jpg)](docs/screenshots/historical-search.jpg) |
| **目錄環形圖** | **目錄矩形樹圖** |
| [![目錄環形圖](docs/screenshots/outline-ring.jpg)](docs/screenshots/outline-ring.jpg) | [![目錄矩形樹圖](docs/screenshots/outline-treemap.jpg)](docs/screenshots/outline-treemap.jpg) |
| **版本比對** | **基準測試** |
| [![版本比對](docs/screenshots/version-comparison.jpg)](docs/screenshots/version-comparison.jpg) | [![基準測試](docs/screenshots/benchmark.jpg)](docs/screenshots/benchmark.jpg) |

## 為何選擇 DeltaRAG？

| 能力面向 | 傳統靜態 RAG | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **入庫 LLM 成本** | 低 / 無 | 極高（每次異動須抽取實體與關係） | **無需呼叫生成式模型** |
| **文件增量更新** | 全量重新切分與嵌入 | 局部或全量圖譜重建 | **略過未變頁面並複用片段** |
| **過期 / 刪除條款召回** | 常出現舊版幽靈片段 | 易殘留孤立圖譜實體 | **依雙時態篩除過期內容** |
| **圖表、表格與 PDF 頁面** | 依賴易損 OCR / VLM 描述 | 以純文字實體為主 | **零 OCR 原生視覺嵌入**（`visual_region` + CAS） |
| **歷史稽核與時間旅行** | 不支援 | 能力受限 | **任意時間點回溯（`at_time`）**與**跨版本 Diff** |
| **多租戶權限隔離** | 需外部自行封裝 | 單一工作區為主 | **內建工作區隔離與分區 RBAC 角色覆寫** |

---

## 系統架構

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / 圖片"] --> Skip["Stage-0 頁級略過\n& Docling / PyMuPDF 解析"]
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
  Fuse --> MCP["MCP Server (10 項工具)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## 基準結果

以下為 DeltaRAG 在公開測試集上的實測。只有最後一欄分數啟用重排序。增益來自相同查詢與候選集合上的 PoTAS 重排序開關對照。信賴區間使用配對 bootstrap，ViDoRe 依標註頁分組重抽樣。 [基準報告](benchmarks/BENCHMARK_REPORT.md#full-corpus-retrieval-paired-comparison)

### 全量評測

| 資料集與測試規模 | nDCG / Recall | BM25 | 純向量 | RRF | PoTAS | PoTAS（開啟重排序） | nDCG 配對增益（95% CI，百分點） |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BEIR SciFact · 5,183 篇文件 / 300 筆查詢 | nDCG@10 / Recall@10 | 67.28% / 78.97% | 75.08% / 87.47% | 73.58% / 88.19% | 76.27% / 89.30% | 78.41% / 89.97% | +2.14 [+0.39, +3.97] |
| BEIR NFCorpus · 3,633 篇文件 / 323 筆查詢 | nDCG@10 / Recall@10 | 31.05% / 15.08% | 37.36% / 18.61% | 37.88% / 18.64% | 38.38% / 18.96% | 39.94% / 18.79% | +1.56 [+0.66, +2.49] |
| ViDoRe TAT-DQA · 277 頁 / 1,663 筆查詢 (零 OCR) | nDCG@5 / Recall@5 | — | — | — | 55.51% / 68.13% | 72.55% / 79.49% | +17.04 [+14.99, +19.15] |

### 子集消融

| 基準評測集 | 評測模式 | 核心指標 | 實測結果 |
| :--- | :--- | :--- | ---: |
| BEIR SciFact | BM25 困難負例池, 142 篇文件 / 30 筆查詢, PoTAS + 重排序 | NDCG@10 / Recall@10 | 89.71% / 99.33% |
| BEIR NFCorpus | BM25 困難負例池, 233 篇文件 / 30 筆查詢, PoTAS + 重排序 | NDCG@10 / Recall@10 | 47.19% / 11.16% |
| ViDoRe TAT-DQA | 50 頁 / 50 筆查詢, 零 OCR, Fast，無重排序 | NDCG@5 / Recall@5 | 78.43% / 88.00% |
| ViDoRe TAT-DQA | 50 頁 / 50 筆查詢, 零 OCR, Visual Accurate + 重排序 | NDCG@5 / Recall@5 | 89.52% / 92.00% |

在由 40 篇 SciFact 論文摘要組成的 Markdown 文件上，人工建立修訂後有 56/60 個片段略過重新嵌入（93.33%，含 3 個移位片段）。單次修訂耗時 695.2 ms，首次匯入耗時 5,234.1 ms（比值 7.53×）。索引未呼叫生成式模型，託管嵌入服務仍可能收費。

---

## 核心特性

- **精確增量差分**：Stage-0 PDF 頁流預略過結合 BLAKE3 精確雜湊、感知圖像雜湊與跨版本錨點對齊（`reused` / `shifted` / `inserted` / `expired`）。
- **三分區雙時態隔離**：`chunks_active`、`chunks_staged` 與 `chunks_history` 原子隔離，原生支援 `latest`、`point_in_time` 與 `timeline_diff` 檢索模式。
- **原生多模態與多供應商**：支援**阿里百煉（DashScope）**、**本機 vLLM** 與 **OpenAI 相容介面**，可設定多組對話模型並加密儲存 API 金鑰。
- **DeltaRAG Studio 工作台**：涵蓋 AI 對話（含工具軌跡、內嵌媒體與側欄文件引用預覽）、互動式目錄面積圖（Treemap）與環形圖（Sunburst）、跨版本演化軌跡與多通道召回歸因分析。
- **多租戶 RBAC 與個人資料**：工作區級資料隔離、分區角色覆寫（`admin` / `member` / `viewer` / `pending`）、依角色控管設定頁子路由以及 `/settings/profile` 頭像/簡介/密碼管理。
- **MCP 生態整合**：內建 10 項 MCP 工具（`list_collections`、`list_files`、`search_latest`、`routed_search`、`time_travel_search`、`compare_versions`、`browse_doc_tree`、`upsert_document`、`delete_document`、`web_fetch`），一鍵串接 **Grok Build**、**Claude Desktop**、**Claude Code**、**VS Code**、**Windsurf** 與 **Codex CLI**，並支援聚合外部 MCP 服務與自訂 Skills。

---

## 快速開始

### 在本機直接啟動

```sh
pip install deltarag
deltarag
```

預設監聽 `http://127.0.0.1:8000`，SQLite 放在 `~/.deltarag`。工作目錄已有 `deltarag.yaml`，或環境裡已設定 `DELTARAG_*` 時，沿用原本的儲存與連接埠。套件內含建置好的介面，或目前目錄有 `frontend/dist` 時，會一併提供 Studio。同一個 wheel 也附在 [v0.3.8 GitHub Release](https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.3.8)。

### 使用命令列

`deltarag` 是套件自帶的命令，版本與服務相同。每條命令都可以加 `--json` 和 `--quiet`。

```sh
deltarag kb create notes
deltarag sync ./docs --kb notes
deltarag search "租約逾時" --kb notes
deltarag doc history docs/lease.md --kb notes
deltarag version
deltarag mcp --print-config
```

`sync` 不移動原檔，相對路徑就是文件編號。檔案位元組與已儲存的來源摘要一致時，不會產生新版本。`sync --pull` 把文字寫回本機，並且不會覆蓋本機也改過的檔案。兩邊都改過時結束代碼為 3，不會上傳。`--prune` 必須同時帶 `--yes`。

登入官方雲，或讓這一次命令指向自建服務：

```sh
deltarag login
deltarag --host https://rag.example.com login
deltarag context create team --host https://rag.example.com
deltarag context use team
deltarag kb list
deltarag logout
```

不帶 `--host` 的 `login` 使用 `https://app.deltarag.org`。`--host` 必須是 HTTPS，`127.0.0.1`、`localhost` 和 `::1` 除外。只有互動式終端會開啟瀏覽器，否則傳入 `--api-key` 或設定 `DELTARAG_API_KEY`。金鑰放在系統鑰匙圈；沒有鑰匙圈時，寫到 `~/.deltarag/credentials/` 下權限為 `0600` 的檔案。金鑰不會寫進 `contexts.json`。登入不會切換目前的 context。

`deltarag serve --port 8080` 與不帶參數的 `deltarag` 一樣，在本機開啟 Studio，並改用指定的連接埠。`--host` 設定監聽位址。`deltarag mcp` 即使已經登入遠端，也只連接本機庫。`deltarag eval CORPUS QUESTIONS` 寫出 `./deltarag-eval.json`。遠端寫入要求主版本和次版本與本套件一致，可以用 `--allow-version-skew` 跳過這個檢查。

| 結束代碼 | 含義 |
| ---: | :--- |
| 0 | 成功 |
| 1 | 參數無效 |
| 2 | 找不到 |
| 3 | 衝突 |
| 4 | 未認證 |
| 5 | 無權限 |
| 6 | 服務不可用 |
| 7 | 部分完成 |
| 8 | 服務版本不相容 |

### 一鍵啟動（輕量模式）

輕量模式透過單一 Docker 容器提供 Studio 與 API。SQLite 和附件預設儲存在 `./data/lite`。

在 Linux 安裝 Docker Engine 和 Docker Compose 外掛後，從儲存庫根目錄執行。 [Docker 安裝文件](https://docs.docker.com/compose/install/)

**Linux**

```sh
# 零克隆單一指令啟動（無需下載原始碼，預設對映至非衝突連接埠 18080）
docker run -d --name deltarag -p 18080:8080 -v deltarag_data:/app/data ghcr.io/deltarag-studio/deltarag:latest

# 或於倉庫根目錄啟動互動式部署精靈
sh scripts/deploy.sh --wizard
```

**macOS / Git Bash / WSL**

```sh
./scripts/deploy.sh --wizard
```

**Windows PowerShell**

```powershell
.\scripts\deploy.ps1 -Full -Components postgres
```

開啟 `http://127.0.0.1:18080`，用資料目錄中的 `.bootstrap-token` 建立首位平台管理員。所有 Docker 預設宿主机連接埠已改為非衝突高位段（Studio `18080`、ParadeDB `15432`、Qdrant `16333`/`16334`、Redis `16379`、RustFS `19000`/`19001`、vLLM `18001`–`18003`、Ollama `21434`，底層服務預設僅綁定 `127.0.0.1`）。兩套多版本範例支援離線使用。四套 BEIR/HotpotQA 靜態範例會在首次匯入時從相應 GitHub 標籤下載並快取。

Full 模式可在元件清單加入 `docling`，於 Compose 內部網路啟動官方 Docling Serve sidecar，應用程式映像檔維持標準版。[指令](README.zh-CN.md#快速升级自动更新与-lite-转-full)。

### 快速升級、自動更新與生命周期管理

`scripts/deploy.sh` 與 `scripts/deploy.ps1` 適用於 **Lite（`--lite`）、Full（`--full`）、Demo（`--demo`）、Full 上的 Demo（`--demo-full`）與 Lite 轉 Full** 所有部署模式，支援 `--full --components postgres`、`--ollama`、`--proxy caddy|nginx --domain`、`--backup`、`--restore` 與保留資料的 `--uninstall`：

```bash
sh scripts/deploy.sh --upgrade --version latest
sh scripts/deploy.sh --full --components postgres
sh scripts/deploy.sh --full --domain rag.example.com --proxy caddy
sh scripts/deploy.sh --lite --ollama
sh scripts/deploy.sh --lite --backup

# 開啟每 60 分鐘自動偵測 GitHub Release 並更新（升級前自動備份、失敗自動回滾，3 次失敗自動熔斷）
sh scripts/deploy.sh --auto-update
# 可選：同一排程拉取 origin/main 並合併到本地檢出
sh scripts/deploy.sh --auto-update --auto-sync
sh scripts/deploy.sh --auto-sync
sh scripts/deploy.sh --auto-update-status
sh scripts/deploy.sh --auto-update-disable
```

省略 `--version` 或使用 `--latest` 會拉取 `latest`。自動更新會依系統自動適配 macOS `launchd`、Linux `systemd --user` / `crontab` 及 Windows PowerShell Task Scheduler（`.\scripts\deploy.ps1 -AutoUpdate`），加上 `--plan` 可先預覽設定。`--auto-sync` 會拉取 `origin/main` 並合併到目前檢出。工作區有未提交變更、處於分離 HEAD，或合併發生衝突時，檢出維持原樣。`data/lite`、`data/dev`、`data/demo`、`data/demo-production` 與 `data/demo-full` 已被 Git 忽略，執行中的資料庫、備份和金鑰不會被當成未提交變更。

### 線上演示模式（零 API 費用，一鍵免註冊體驗）

設定 `DELTARAG_DEMO_MODE=true` 後，登入頁保留**登入**與**註冊**，預設選取**演示**。按一下即可免註冊進入唯讀沙箱，使用獨立的儲存空間、Mock（模擬）模型與預置範例。一般帳號沿用部署的資料、模型和註冊政策。

```sh
./scripts/deploy.sh --demo

# 在 Full 企業棧上保留演示入口（生產 PostgreSQL/Qdrant/RustFS/Redis + SQLite 沙箱）
./scripts/deploy.sh --demo-full

./scripts/deploy.sh --demo --proxy caddy --domain demo.example.com
./scripts/deploy.sh --demo --proxy nginx
```

`--demo` 是單容器 Lite 沙箱；`--demo-full` 讓正式帳號續用 PostgreSQL/ParadeDB、Qdrant、RustFS 與 Redis，並在旁邊掛同一套演示沙箱——正式環境已需要企業級後端時選它。`deploy.ps1 -Demo` 僅涵蓋 Lite 沙箱。

搭配 `./scripts/demo_reset.sh --snapshot` / `--reset` 可定期重置快照。[線上演示模式說明](docs/ONLINE_DEMO_MODE.md)


近期版本（v0.2.5–v0.2.8）提供三級作用域設定、線上演示模式、多幣別 `/usage` 費用估算、`/benchmark` 即時 SSE 管線視覺化、統一路由檢索 `routed_search`、持久化非同步解析 `ingest_jobs`、可選 19 表 PostgreSQL RLS、Jina AI 與百煉大陸/海外雙區支援、6 語種介面與骨架屏、雙視圖資料庫視覺化、RBAC CAS 樂觀鎖與版本化遷移，以及「設定 → 實驗性功能」。完整動態評測（Exp 3 / Exp 5 / Exp 6 與 LivingDocBench）見 [Exp 3](docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md)、[Exp 5](docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md) 與 [Exp 6](docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md)。 [部署與 API 文件](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

### 1. 本機零 Docker 啟動

在 macOS、Linux 或 WSL 安裝 `uv`、Node.js、`pnpm` 和 `curl` 後，從儲存庫根目錄執行下列指令。

```bash
./scripts/dev.sh
```

開啟 `http://127.0.0.1:5173/login` 可進入演示沙箱，或切換到註冊以建立首位開發環境管理員。按 Ctrl+C 一併停止兩個伺服器。概覽頁的**範例資料集**可匯入 BEIR SciFact、NFCorpus、FiQA-2018、HotpotQA、ViDoRe TAT-DQA 與 NIST FIPS 203。執行 `uv run python benchmarks/prepare_studio_samples.py` 可事先準備樣本。

### 2. 生產環境部署（Docker Compose）

`app` 服務會建置 Studio，並與 FastAPI 同源提供。預設棧是 ParadeDB。`enterprise` profile 另起 Qdrant、Redis 與 RustFS。Compose 已提供 API 時，不要再另外執行 `deltarag-api`。

同一文件寫入使用資料庫租約，PostgreSQL 可以執行多個 API worker。同一集合的 Git 推送仍使用行程內鎖，請把這些推送送到同一個 worker。Lite SQLite 仍建議每個資料庫檔案只跑一個寫入行程。GitHub 文件匯入為正式可用。Google Drive、SharePoint、OneDrive、Notion、飛書/Lark 與 Confluence Cloud 為 Beta：回應上限 8 MB，輪詢預設 5 分鐘，來源刪除仍保留已匯入副本和歷史。微信 iLink 為 Preview。解析設定可以使用 Docling、PyMuPDF、MinerU 容器，或官方 MinerU 雲 `https://mineru.net/api/v4`。雲服務的 API Key 在設定裡儲存，之後不再回顯。

```bash
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

瀏覽器開啟 `http://127.0.0.1:18080`。建立第一位平台管理員時填入該一次性權杖。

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

## 平台設定快照

以平台管理員身分登入後，可在 **設定 → 關於** 將目前平台設定匯出為 JSON 快照。快照省略憑證與工作區資料。匯入時會先預覽新舊值，再確認套用。支援實驗性功能、檢索引擎、解析器，以及目標平台已設定模型的部分參數。部署、身分驗證與平台資源設定會列入手動處理清單，並保留目標平台的憑證。

---

## 測試與品質驗證

```bash
uv run pytest -q tests/
uv run ruff check src/ tests/
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

---

## 路線圖

DeltaRAG 目前處於收斂階段。下面的研究里程碑仍然是可被檢驗的結論。產品面不再完全凍結：[docs/design/deltarag-python-package.md](docs/design/deltarag-python-package.md) 中的官方 Python Package 已在 **v0.3.6** 交付。其餘產品改動仍限於缺陷修復和實驗所需。

| 方向 | 下一個里程碑 | 為什麼重要 |
| :--- | :--- | :--- |
| **成本邊界** | 在「變更比例 × 版面漂移」上掃描增量/全量成本比，並指出增量失效的區間 | Exp 7A 已在版面大幅重排的手冊上出現 1.6 倍劣勢；結論是邊界而不是均值 |
| **身分與位置** | 在從未用於調參的留出集上，同時報告重用率與引文漂移率 | 96.44% 的漂移率是核心命題，需要一個沒有參與調參的數字 |
| **LivingDocBench** | 在未安裝 DeltaRAG 的環境下，至少評測兩個外部系統 | 參考實作無法針對自己的考卷調參 |
| **基線** | 把樸素全量重建與雜湊/CDC 增量管線提升為正式對照 | 只跟昂貴的圖方案比較，會高估貢獻 |
| **Python Package** | v0.3.6 已完成：`pip install deltarag`，同一引擎涵蓋本機與遠端，包含 CLI、目錄同步、瀏覽器登入、MCP、本機 Studio 和 `deltarag eval`。v0.3.7 已完成：`deltarag login --device`，以及在服務保存了原始位元組時把檔案（含二進位）拉回本機。v0.3.8 已完成：Git 一次匯入全部受支援檔案並拒絕超過 5000 個檔案的倉庫，入庫失敗會返回給客戶端，相同文字或只改行尾不產生新版本，提交未確認時退出碼 7，拒絕指向目錄外的符號連結，`deltarag eval` 拒絕使用 DeltaRAG 主目錄，`deltarag doctor` 報告設定檔、備份提示和憑證檔權限，發布說明記錄安裝包大小。仍待完成：Windows 鑰匙圈與路徑驗證。設計見 [deltarag-python-package.md](docs/design/deltarag-python-package.md) | 本機和託管執行個體共用同一套版本化知識引擎。Git 保持可選 |
| **產品** | 上述套件已在 v0.3.6 交付。其餘產品面改動仍是缺陷修復和示範沙箱 | 與上面研究結論無關的功能仍不擴展 |

在任一項研究里程碑產出可檢驗結果之前，以下內容仍不在範圍內：新連接器、該設計之外的認證方式、更多部署目標，以及任何無法對應到上述方向的檢索功能。Python Package 已在 v0.3.6 交付。裝置碼登入和原始位元組 pull 已在 v0.3.7 交付。v0.3.8 的 Git、同步和 doctor 檢查見上面的 Python Package 列。Windows 憑證與路徑驗證仍待完成。四條研究里程碑仍待完成。

所有結果（包括負面結果）都索引在 [docs/ALPHA_AUDIT_AND_ROADMAP.md](docs/ALPHA_AUDIT_AND_ROADMAP.md)，並附協定、證據檔案與每個數字的適用邊界。

---

## 更新日誌與授權

- 版本異動記錄維護於 [CHANGELOG.md](CHANGELOG.md)，遵循 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) 與 [語意化版本 2.0.0](https://semver.org/) 規範。
- 本專案採用 [Apache License 2.0](pyproject.toml) 授權條款。
