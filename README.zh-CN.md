<p align="center">
  <a href="README.md">English</a> ·
  <strong>简体中文</strong> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.fr.md">Français</a> ·
  <a href="README.de.md">Deutsch</a> ·
  <a href="README.es.md">Español</a>
</p>

<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>维护优先的知识引擎：为持续修订的文档而设计</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11.5%20--%203.13-3776AB?style=flat-square" alt="Python 3.11.5-3.13" />
  <img src="https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-61DAFB?style=flat-square" alt="React 19 + Vite" />
  <img src="https://img.shields.io/badge/MCP-Stdio%20%26%20HTTP-10B981?style=flat-square" alt="支持 MCP" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-2563EB?style=flat-square" alt="Apache-2.0 协议" />
</p>

---

**DeltaRAG** 是一套面向持续修订文档的「维护优先」知识引擎。主流检索栈的做法是在入库阶段先花生成式模型的预算去预判知识将来怎么被使用，源文件一改版就要再付一次；DeltaRAG 把入库保持为确定性处理，把理解推迟到查询时：一处局部修改只重算受影响的页面，未变的文本复用已有向量，内容位置变化则只重建引文锚点。

它刻意把三件事分开，因为真实修订会让它们互相不一致：

- **内容身份**：一段话说了什么。BLAKE3 内容哈希让完全相同的文本跨版本复用向量。
- **证据位置**：这段话被引用在何处。在 2,551 页的真实修订研究中，7,019 个复用块里有 6,769 个（96.44%）发生了页码或章节漂移；只复用内容而不迁移引文，会静默地让每个引用失效。
- **有效时间**：这段话何时才是现行依据。双时态分区把已废止与尚未生效的内容挡在当前答案之外。

入库不需要生成式模型。查询期精排是可选项，外部模型也可以通过 MCP 驱动检索。托管嵌入与精排服务仍可能计费。

**范围。** 这是一套研究平台与参考实现，不是通用企业产品。它最强的地方是语料被持续修订、维护成本占主导的场景：技术标准、法规、合同、工程规范、财报申报。它并不打算赢下每个榜单：在 ViDoRe TAT-DQA 全量切分上，页级单向量检索的 Page Recall@4 为 78.3%，多向量 MaxSim 为 88.3%；多跳问题仍弱于图预计算；增量维护也不总是更便宜——在一份版面大幅重排的 696 页手册上，它比全量重建慢 1.6 倍。这些边界是被测量并如实报告的，而不是被藏起来。

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG 封面图" width="680" />
</p>

## 界面展示

以下为英文亮色界面，使用公开示例文档。

| 工作台概览 | 历史检索 |
| --- | --- |
| [![工作台概览](docs/screenshots/overview.jpg)](docs/screenshots/overview.jpg) | [![历史检索](docs/screenshots/historical-search.jpg)](docs/screenshots/historical-search.jpg) |
| **目录环形图** | **目录面积图** |
| [![目录环形图](docs/screenshots/outline-ring.jpg)](docs/screenshots/outline-ring.jpg) | [![目录面积图](docs/screenshots/outline-treemap.jpg)](docs/screenshots/outline-treemap.jpg) |
| **版本对比** | **基准测试** |
| [![版本对比](docs/screenshots/version-comparison.jpg)](docs/screenshots/version-comparison.jpg) | [![基准测试](docs/screenshots/benchmark.jpg)](docs/screenshots/benchmark.jpg) |

## 为什么选择 DeltaRAG？

| 能力维度 | 传统静态 RAG | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **入库 LLM 成本** | 低 / 无 | 极高（每次变更需抽取实体与关系） | **无需调用生成式模型** |
| **文档增量更新** | 全量重新切分与嵌入 | 局部或全量图谱重构 | **跳过未变页面并复用片段** |
| **过期 / 删除条款召回** | 频繁出现旧版幽灵片段 | 易残留孤立图谱实体 | **按双时态过滤过期内容** |
| **图表、表格与 PDF 页面** | 依赖易损 OCR / VLM 描述 | 以纯文本实体为主 | **零 OCR 原生视觉嵌入**（`visual_region` + CAS） |
| **历史审计与时间旅行** | 不支持 | 能力受限 | **任意时间点回溯（`at_time`）**与**跨版本 Diff** |
| **多租户权限隔离** | 需外部自行封装 | 单工作区为主 | **内置工作区隔离与按区 RBAC 角色覆盖** |

---

## 系统架构

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / 图片"] --> Skip["Stage-0 页级跳过\n& Docling / PyMuPDF 解析"]
  Skip --> Diff["精确增量差分引擎\nBLAKE3 + FastCDC + CSR 对齐"]
  Diff --> Hot["chunks_active\n(现行热表 · HNSW + BM25)"]
  Diff --> Staged["chunks_staged\n(预约未来生效 valid_from)"]
  Diff --> Cold["chunks_history\n(历史冷表 · 双时态审计)"]
  Diff --> CAS["内容寻址存储 CAS\n(本地 / RustFS S3)"]

  Query["查询 (文本 + 图片 + 时态模式)"] --> Recall["多路并行召回\n语义向量 · 视觉多模态 · BM25"]
  Hot --> Recall
  Cold --> Recall
  Recall --> Fuse["PoTAS / RRF 融合\n+ Merkle 目录与路由检索 + 精排"]
  Fuse --> Studio["DeltaRAG Studio 工作台\nAI 对话 · 检索测试 · 结构视图 · 变更台"]
  Fuse --> MCP["MCP Server (10 个工具)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## 基准结果

以下为 DeltaRAG 在公开测试集上的实测。仅最后一列分数开启精排。增益来自相同查询和候选池上的 PoTAS 精排开关对照。置信区间使用配对 bootstrap，ViDoRe 按标注页分组重采样。 [基准报告](benchmarks/BENCHMARK_REPORT.md#full-corpus-retrieval-paired-comparison)

### 全量评测

| 数据集与测试规模 | nDCG / Recall | BM25 | 纯向量 | RRF | PoTAS | PoTAS（开精排） | nDCG 配对增益（95% CI，百分点） |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BEIR SciFact · 5,183 篇文档 / 300 条查询 | nDCG@10 / Recall@10 | 67.28% / 78.97% | 75.08% / 87.47% | 73.58% / 88.19% | 76.27% / 89.30% | 78.41% / 89.97% | +2.14 [+0.39, +3.97] |
| BEIR NFCorpus · 3,633 篇文档 / 323 条查询 | nDCG@10 / Recall@10 | 31.05% / 15.08% | 37.36% / 18.61% | 37.88% / 18.64% | 38.38% / 18.96% | 39.94% / 18.79% | +1.56 [+0.66, +2.49] |
| ViDoRe TAT-DQA · 277 页 / 1,663 条查询 (零 OCR) | nDCG@5 / Recall@5 | — | — | — | 55.51% / 68.13% | 72.55% / 79.49% | +17.04 [+14.99, +19.15] |

### 子集消融

| 基准评测集 | 评测模式 | 核心指标 | 实测结果 |
| :--- | :--- | :--- | ---: |
| BEIR SciFact | BM25 难负例池, 142 篇文档 / 30 条查询, PoTAS + 精排 | NDCG@10 / Recall@10 | 89.71% / 99.33% |
| BEIR NFCorpus | BM25 难负例池, 233 篇文档 / 30 条查询, PoTAS + 精排 | NDCG@10 / Recall@10 | 47.19% / 11.16% |
| ViDoRe TAT-DQA | 50 页 / 50 条查询, 零 OCR, Fast，无精排 | NDCG@5 / Recall@5 | 78.43% / 88.00% |
| ViDoRe TAT-DQA | 50 页 / 50 条查询, 零 OCR, Visual Accurate + 精排 | NDCG@5 / Recall@5 | 89.52% / 92.00% |

在一份由 40 篇 SciFact 论文摘要组成的 Markdown 文档上，人工构造修订后有 56/60 个片段跳过重新嵌入（93.33%，含 3 个移位片段）。单次修订耗时 695.2 ms，首次入库耗时 5,234.1 ms（比值 7.53×）。索引未调用生成式模型，托管嵌入服务仍可能计费。

### 动态演进、多模态与规模扩展评测（LivingDocBench & Exp 3 / 5 / 6）

静态语料集无法衡量修订写放大、过期条款泄漏与长期索引退化。以下为保留完整逐题日志并明确披露负结果与适用边界的实测汇总：

| 实验 | 评测范围与口径 | 已验证正向结果 | 诚实边界与负结果 |
| :--- | :--- | :--- | :--- |
| **Exp 3 · 真实 PDF 端到端多模态**（[报告](docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md)） | 9 份公开 PDF、216 道盲审题 × 18 臂（`qwen3-vl-*`，入库 0 LLM Token） | **Docling 2.156.0** 区域裁剪 + 精排（`n=8`）通过主门禁：区域引文 Hit@4 **69.44%** vs 整页 3.70%（`+65.74pp`），页级 Recall@4 **85.11%** vs 78.55%，页级 nDCG@4 `+5.90pp`，本轮在 `n=8` 取得较好的质量与成本平衡（**¥2.53/千题**，P95 `1,855 ms`） | **MinerU 2.7.6** 全库视觉区域检出较少（`135` vs `172`），财务表格覆盖较弱，未过严格 `−3pp` 页级下界守卫（`−7.18pp`）；多控件 UI 截图区域 IoU ≥ 0.5 仅约 `42%` |
| **Exp 5 · Merkle 目录树与 PageIndex 风格基线**（[报告](docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md)） | 5 对真实多版本长 PDF（441 页，72 题，另取 10 题做规模扩展） | `deltarag_toc_hybrid` 较无树基线显著提升 MRR@5 **`+3.67pp [+0.26, +7.54]`**（历史 PIT 首位章节 `33.3% → 58.3%`）；全程 **0 LLM Token**、**0.0%** 幽灵召回（混版 PageIndex 幽灵 **20.0%** / 错版 **8.3%**）；PageIndex 风格基线的估算费用在主实验中为 DeltaRAG 的 **26.1×**（¥17.15 对 ¥0.66/千题），在 50 项扩展子集为 DeltaRAG `auto` 的 **93.9×**（¥52.34 对 ¥0.56/千题） | 主实验的五份文档中，版本隔离的 PageIndex 风格适配器定位精度更高（Section Hit@5 `93.85%` / Page Recall@5 `78.46%` vs DeltaRAG blended `58.46%` / `61.54%`）；`auto` 弱于 `blended`，50 项扩展子集含五份源 PDF 的重叠摘录 |
| **Exp 6 · 引擎消融、25K 稀释与 100 轮高 Churn**（[报告](docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md)） | FastCDC/CSR 消融、25K BEIR 文本稀释（`151.4:1`）、100 轮 Docker PG/Qdrant 压测 + PG `0→10K` | FastCDC 头部编辑复用 **99.48%**（英文 FIPS 203）与 **97.06%**（中文掩码调优后），SciFact Recall@10 为 `76.05%`，nDCG@10 差值的区间跨零；CSR 提速 **11×–118.4×**（`N=4,000` `474.2 s → 5.5 s`，峰值内存 `−63.8%`，消融中 FIPS 203 四态一致率 `92.97%`）；PoTAS 独立抗 `151.4:1` 稀释（领先 RRF `+13.89pp ~ +20.37pp`）；PG HNSW 三分区维持 **97.1%–99.1%** R@10 / `0%` 枯竭 / `1.13–1.60×` 体积 vs 单表跌至 **78.1%** / `58%` 枯竭 / `6.33×` 膨胀；PG `0→10K` 固定修订 P50 稳定 `243.8–257.7 ms` | Qdrant 懒删除在未触发压缩前滞留 `31.2%` 墓碑（R@10 降至 `91.3%`，已接入可配 `qdrant_deleted_threshold=0.1` 缓解）；视觉名额保底仅在 RRF 下显著有效（`+5.09pp ~ +8.80pp`），此实验的 PoTAS 对照未见显著保底收益 |

动态文档评测规范见 [LivingDocBench 规范](docs/LIVINGDOCBENCH_SPEC.md)，基于行业公开数据的真实落地场景评估见 [产业落地场景调研](docs/REAL_WORLD_SCENARIOS_2026-12-07.md)。

---

## 核心特性

- **精确增量差分**：Stage-0 PDF 页流预跳过结合 BLAKE3 精确哈希、感知图像哈希与跨版本锚点对齐（`reused` / `shifted` / `inserted` / `expired`）。
- **正式资料库（可选）**：创建时启用 `formal_only: true`，每次写入（包括同 ID 更新）都要确认 `publication_status: "published"` 并填写 `valid_from`（建议包含时区）。系统会检查标题、文件名和可提取的封面文字，发现明显草案标识则拒绝提交。标识检查不能替代人工核对来源。已有库和默认新库仍为普通库；草案请另存普通库，检索不做同库过滤。
- **三分区双时态隔离**：`chunks_active`（现行热表）、`chunks_staged`（预约未来生效）、`chunks_history`（历史归档）原子隔离，原生支持 `latest`、`point_in_time` 与 `timeline_diff` 检索模式。
- **知识库互操作**：可导出为 OKF v0.3 bundle（Markdown + YAML frontmatter，可直接进 Git），导入同样格式；提供 NLWeb `/ask` 形状与 OpenAI vector store 检索形状，外部平台可按支持范围配置接入。
- **用量与基准**：`/usage` 按来源、模型与成员统计 token 消耗（真实值或带标记的估算值）；`/benchmark` 用 BEIR 协议跑内置与公开数据集，逐题还原检索过程，内置样例可对比 LlamaIndex 与 Haystack，全量 BEIR 可对比论文基线。
- **HTTP 工具 API**：`/settings/api` 管理工作区 API Key，按作用域调用检索、目录、时间旅行、入库与基准测试，服务端逐项校验作用域与知识库归属。
- **模型池与按库绑定**：模型服务支持来自不同供应商的多个嵌入、重排与对话模型，可按知识库绑定独立模型与向量维度（PostgreSQL `pgvector` 当前上限为 `1024` 维）；已有向量的知识库会锁定嵌入模型，多模态知识库强制使用多模态模型。
- **模型大全**：内置精选模型库（含向量维度与多模态能力），并实时拉取 models.dev 与 OpenRouter 的上下文长度、模态与思考能力，一键加入模型池。
- **原生多模态与多模型商**：开箱支持**阿里百炼（DashScope）**、**Jina AI**（`jina-embeddings-v4` / `v3`、`jina-reranker-m0` / `v3.5` / `v3`）、**本地 vLLM**、**Ollama** 与 **OpenAI 兼容接口**，支持配置多个对话模型并加密存储 API 密钥。
- **DeltaRAG Studio 工作台**：
  - **AI 对话**：支持 MCP 工具调用轨迹、可折叠深度思考、多对话模型切换、回答内联渲染知识库图表与侧栏点击预览引用文档。
  - **交互式目录结构视图（`/tree`）**：支持嵌套比例**面积图（Treemap）**与双层**环形图（Sunburst）**，一眼看清文档体量、视觉块密度与四色版本变更面。
  - **版本变更工作台（`/diff/:lineageId`）**：跨版本分块演化轨迹、版本时间轴滑块与视觉图表双栏对比。
  - **检索测试（`/playground`）**：多通道召回分布与堆叠分数归因可视化，直观排查语义、视觉与 BM25 贡献度。
- **多租户 RBAC、可选 PostgreSQL RLS 与个人资料**：工作区级知识库与对话隔离、按工作区角色覆盖（`admin` / `member` / `viewer` / `pending`）、可选 19 张表 PostgreSQL 行级安全隔离（`DELTARAG_POSTGRES_RLS_ENABLED=true`，见[RLS 设计](docs/POSTGRES_RLS_DESIGN.md)）、按角色裁剪设置页子路由、直接添加/移除成员以及 `/settings/profile` 个人资料/头像/密码管理。
- **知识库、对话与更新检查**：`/kb` 管理当前工作区的知识库，可查看创建者、改名、改简介和删除。侧栏「对话」按时间列出最近记录，并可改标题或删除。对话页可将当前对话导出为 TXT、JSON 或 Markdown。**设置 → 关于**会读取 [GitHub Releases](https://github.com/DeltaRAG-Studio/DeltaRAG/releases) 检查新版本。
- **命令行**：`deltarag` 管理本地库或远程服务，包括 `kb`、`doc`、`search`、`sync`、`context`、`login`、`mcp` 和 `eval`。版本与服务相同。安装命令是 `pip install deltarag`。
- **MCP 生态集成**：内置 10 个标准 MCP 工具（`list_collections`、`list_files`、`search_latest`、`routed_search`、`time_travel_search`、`compare_versions`、`browse_doc_tree`、`upsert_document`、`delete_document`、`web_fetch`），一键接入 **Grok Build**、**Claude Desktop**、**Claude Code**、**VS Code**、**Windsurf** 与 **Codex CLI**，并支持聚合外部 MCP 服务与自定义 Skills。

---

近期版本（`v0.2.5–v0.2.8`）新增三级作用域设置、加密凭据池轮询、零费用在线演示模式（`DELTARAG_DEMO_MODE=true`）、多币种 `/usage` 费用估算、`/benchmark` 实时 SSE 反黑盒流水线、统一路由检索 `routed_search`、持久化异步解析队列 `ingest_jobs`、可选 PostgreSQL RLS、Jina AI 与百炼大陆/海外双区适配、6 语种界面与全站骨架屏、双视图数据库可视化、开箱即用内置静态/动态示例集、RBAC CAS 乐观锁与版本化数据库迁移，以及 **设置 → 实验性功能**。

## 快速开始

### 在本机直接启动

```sh
pip install deltarag
deltarag
```

默认监听 `http://127.0.0.1:8000`，SQLite 数据放在 `~/.deltarag`。工作目录里已有 `deltarag.yaml`，或者已经设置了 `DELTARAG_*`，就继续用那套存储和端口。安装包带有构建好的界面，或者当前目录有 `frontend/dist` 时，这条命令会打开 Studio。同一个 wheel 也附在 [v0.3.8 GitHub Release](https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.3.8)。

### 使用命令行

`deltarag` 是安装包自带的命令，版本与服务相同。每条命令都可以加 `--json` 和 `--quiet`。

```sh
deltarag kb create notes
deltarag sync ./docs --kb notes
deltarag search "租约超时" --kb notes
deltarag doc history docs/lease.md --kb notes
deltarag version
deltarag mcp --print-config
```

`sync` 不移动原文件，相对路径就是文档编号。文件字节与已保存的源摘要一致时，不会产生新版本。`sync --pull` 把文本写回本地，并且不会覆盖本地也改过的文件。两边都改过时退出码为 3，不会上传。`--prune` 必须同时带 `--yes`。

登录官方云，或让这一次命令指向自建服务：

```sh
deltarag login
deltarag --host https://rag.example.com login
deltarag context create team --host https://rag.example.com
deltarag context use team
deltarag kb list
deltarag logout
```

不带 `--host` 的 `login` 使用 `https://app.deltarag.org`。`--host` 必须是 HTTPS，`127.0.0.1`、`localhost` 和 `::1` 除外。只有交互式终端会打开浏览器，否则传入 `--api-key` 或设置 `DELTARAG_API_KEY`。密钥放在系统钥匙串里；没有钥匙串时，写到 `~/.deltarag/credentials/` 下权限为 `0600` 的文件。密钥不会写进 `contexts.json`。登录不会切换当前 context。

`deltarag serve --port 8080` 与不带参数的 `deltarag` 一样，在本机打开 Studio，并改用你指定的端口。`--host` 设置监听地址。`deltarag mcp` 即使已经登录远程，也只连接本地库。`deltarag eval CORPUS QUESTIONS` 写出 `./deltarag-eval.json`。远程写入要求主版本和次版本与本包一致，可以用 `--allow-version-skew` 跳过这个检查。

| 退出码 | 含义 |
| ---: | :--- |
| 0 | 成功 |
| 1 | 参数无效 |
| 2 | 找不到 |
| 3 | 冲突 |
| 4 | 未认证 |
| 5 | 无权限 |
| 6 | 服务不可用 |
| 7 | 部分完成 |
| 8 | 服务版本不兼容 |

### 一条 Docker 命令启动（无需克隆）

SQLite 数据及附件保存在 Docker 的 `deltarag_data` 卷中。为避免与宿主机常见服务端口冲突，Docker 宿主机默认端口统一使用非冲突高位段（Studio `18080`、ParadeDB `15432`、Qdrant `16333`/`16334`、Redis `16379`、RustFS `19000`/`19001`、vLLM `18001`–`18003`、Ollama `21434`）。

```sh
docker run -d --name deltarag -p 18080:8080 -v deltarag_data:/app/data ghcr.io/deltarag-studio/deltarag:latest
```

打开 `http://localhost:18080`，用 `docker exec deltarag cat /app/data/.bootstrap-token` 获取首个平台管理员的注册令牌。只在本机试用时，可将端口映射改为 `127.0.0.1:18080:8080`。两套多版本示例支持离线使用。四套 BEIR/HotpotQA 静态示例首次导入时从对应 GitHub 标签下载，随后使用数据目录中的缓存。

### 示例数据与科研评测

概览页首次导入[可选示例包](release/public-samples/)时会从对应 GitHub 标签获取并校验。可用 `DELTARAG_PUBLIC_SAMPLE_CACHE` 调整缓存目录，或用 `DELTARAG_SAMPLE_DATASETS_DIR` 指向已有样本。

基准测试页提供全量 BEIR 的官方来源链接，以及 LivingDocBench 和 QASPER 的已记录逐题结果。Docker 部署可将解压后的 BEIR 语料放入数据卷，并将 `DELTARAG_SAMPLE_DATASETS_DIR` 指向容器中的对应目录，例如 `/app/data/benchmarks/datasets`。科研记录包含复现命令与来源，完整证据可从 GitHub Release 单独下载。

### 使用 Compose 部署

安装 Docker Compose 后，在仓库根目录运行。向导会引导选择 Lite、Full 或 Demo，配置模型服务、端口和 HTTPS 域名。

```sh
sh scripts/deploy.sh --wizard

# 仅启动 PostgreSQL 所需组件
sh scripts/deploy.sh --full --components postgres

# 将域名解析到服务器后，通过 Caddy 自动启用 HTTPS
sh scripts/deploy.sh --full --domain rag.example.com --proxy caddy

# 启动 Lite 与 Ollama，在 Studio 中选用已安装的模型
sh scripts/deploy.sh --lite --ollama

# 备份及恢复 Lite，将路径替换为备份命令输出的目录
sh scripts/deploy.sh --lite --backup
sh scripts/deploy.sh --lite --restore "./data/lite/backups/<timestamp>"
```

Windows 使用 `.\scripts\deploy.ps1`，支持 `-Full -Components postgres`、`-Full -Domain rag.example.com -Proxy caddy`、`-Ollama`、`-Backup` 和 `-Restore <path>`。升级和恢复时沿用原部署的模式、数据目录及代理参数。[Docker Compose 安装文档](https://docs.docker.com/compose/install/)

Caddy 需通过公网 DNS 解析，并可从公网访问 TCP 80 和 443 端口，以自动签发证书。`--proxy nginx` 提供 HTTP 代理，适合本地使用或搭配单独配置的 TLS 入口。公网部署会将生成的凭据保存在数据目录的受限文件 `.env.deploy`，首个平台管理员使用其中的 `DELTARAG_BOOTSTRAP_TOKEN` 注册。将已有的本地 PostgreSQL 卷转为公网部署前，先轮换数据库密码，并在启动时提供新密码。

### 本地开发（无需 Docker）

在 macOS、Linux 或 WSL 上安装 `uv`、Node.js、`pnpm` 和 `curl` 后，从仓库根目录运行：

```bash
./scripts/dev.sh
```

脚本提示就绪后打开[登录页](http://127.0.0.1:5173/login)。点击**演示**下的入口可体验预置沙箱，切换到**注册**可以创建开发环境的首个平台管理员。脚本根据锁文件安装依赖，以热重载方式启动 FastAPI 后端（`8000`）和 Vite 前端（`5173`），按 Ctrl+C 一并停止。开发账号和沙箱数据存放在 `data/dev/` 下。运行 `DELTARAG_DEMO_MODE=false ./scripts/dev.sh` 可预览普通登录页，运行 `./scripts/dev.sh --help` 可查看端口和数据目录配置。

开发环境默认使用 SQLite、本地 CAS（内容寻址存储）和模拟向量模型，可在**设置 → 模型服务**中配置模型。需要 Docling 版面解析时，可安装本地 `--extra docling`，或使用 [Full 部署的 Docling 服务](#快速升级自动更新与-lite-转-full)。

正常账号可在概览页的**示例数据集**中导入 BEIR SciFact、NFCorpus、FiQA-2018、HotpotQA、ViDoRe TAT-DQA 与 NIST FIPS 203。运行 `uv run python benchmarks/prepare_studio_samples.py` 可提前准备样本。见 [示例数据与评测方法](docs/STUDIO_SAMPLE_DATASETS.md)。

### 快速升级、自动更新与 Lite 转 Full

`scripts/deploy.sh` 统一适用于 **Lite（`--lite`）、Full（`--full`）、Demo（`--demo`）、Full 上的 Demo（`--demo-full`）及 Lite 转 Full** 所有部署模式，沿用当前端口与数据目录即可（升级 Full / Demo 时附带 `--full` / `--demo`）：

```bash
# 原地升级至最新稳定镜像（也可用 --version v0.2.5 指定版本，--latest 为 --upgrade --version latest 简写）
sh scripts/deploy.sh --upgrade --version latest
sh scripts/deploy.sh --full --latest

# 保留 Lite 数据并按需迁移组件至 Full
sh scripts/deploy.sh --lite-to-full --components postgres,redis

# 开启后台自动更新（默认每 60 分钟探测 GitHub Release 并自动升级；安装前会请求用户确认）
sh scripts/deploy.sh --auto-update
# 可选：同一计划里拉取 origin/main 并合并到本地检出
sh scripts/deploy.sh --auto-update --auto-sync
sh scripts/deploy.sh --auto-sync
sh scripts/deploy.sh --auto-update-status
sh scripts/deploy.sh --auto-update-disable
```

省略 `--version` 或使用 `--latest` 默认拉取 `latest`。Full 模式默认启用 PostgreSQL、Qdrant、RustFS 和 Redis。Lite 转 Full 会保留 SQLite 快照和本地附件。升级前自动备份，新镜像健康检查失败时会重启旧镜像。Full 与 `--demo-full` 的备份是 PostgreSQL 转储（`deltarag.dump`），Lite 与 `--demo` 备份 SQLite 文件。同一标签连续升级失败三次后，自动更新会跳过该标签，`--auto-update-status` 会列出这些标签。`--auto-sync` 会拉取 `origin/main` 并合并到当前检出。工作区有未提交改动、处于游离 HEAD，或合并发生冲突时，检出保持原样；另一次同步会等到当前任务释放锁。`data/lite`、`data/dev`、`data/demo`、`data/demo-production` 和 `data/demo-full` 已被 Git 忽略，运行中的数据库、备份和密钥不会被当成未提交改动。用 `--plan` 预览部署或自动更新计划，用 `--uninstall` 移除容器并保留数据与卷。

Full 部署可以把 `docling` 加入组件清单，启用官方 Docling Serve sidecar，而不再构建单独的应用镜像。

```bash
sh scripts/deploy.sh --full --components postgres,qdrant,rustfs,redis,docling --upgrade
```

应用容器仍使用标准镜像（`latest` 或 `vX.Y.Z`）。`docling` 组件只在 Compose 网络内启动 `ghcr.io/docling-project/docling-serve:v1.41.0`，不映射宿主机端口，并设置 `DELTARAG_DOCLING_SERVE_URL=http://docling:5001`。源码部署可省略 `--upgrade`，sidecar 仍会拉取该固定镜像。Windows 对应参数为 `-Full -Components 'postgres,qdrant,rustfs,redis,docling' -Upgrade`。本机已安装 `docling` extra 时继续走进程内 SDK。Sidecar 返回带 provenance 的 JSON，PDF 区域图由 DeltaRAG 本地裁切；扫描页 OCR 与 PyMuPDF 回退仍在应用内。使用区域视觉检索时，还需配置支持视觉的嵌入和精排模型。见[嵌入维度与兼容性](docs/EMBEDDING_DIMENSIONS.md)。

自动更新会按操作系统自动适配持久化调度器——**Linux**（优先 `systemd --user` timer，回退 `crontab`）、**macOS**（`launchd` LaunchAgent，登录/开机自启）、**Windows PowerShell**（`.\scripts\deploy.ps1 -AutoUpdate` 注册 Task Scheduler）——安装后台/自启任务前必须经用户明确确认（无人值守场景可显式传入 `--yes` / `-Yes`）。

### 线上演示模式（零 API 费用，一键免注册体验）

设置 `DELTARAG_DEMO_MODE=true` 后，登录页保留**登录**和**注册**，并默认选中**演示**。点击进入即可免注册访问只读沙箱，体验 50 页五版 PDF、SLA 与隐私条款的版本变化、财报图表、示范对话和评测报告。沙箱使用独立的 SQLite 数据库、文件存储和 Mock（模拟）多模态模型。正常账号继续使用部署配置中的数据、模型和注册策略。

```sh
# 本地或服务器单容器演示预览（http://127.0.0.1:18080）
./scripts/deploy.sh --demo

# Full 企业栈上同时保留演示入口（生产 PostgreSQL/Qdrant/RustFS/Redis + SQLite 沙箱）
./scripts/deploy.sh --demo-full

# 公网部署：搭配 Caddy（自动 HTTPS）或 Nginx（多级限流反代）
./scripts/deploy.sh --demo --proxy caddy --domain demo.example.com
./scripts/deploy.sh --demo --proxy nginx --bind 0.0.0.0

# Windows PowerShell
.\scripts\deploy.ps1 -Demo
```

`--demo` 是单容器 Lite 沙箱；`--demo-full` 让生产账号继续使用 PostgreSQL/ParadeDB、Qdrant、RustFS 与 Redis，并在旁边挂同一套演示沙箱——生产已经需要企业级后端时选它。`deploy.ps1 -Demo` 只覆盖 Lite 沙箱。

配套 `./scripts/demo_reset.sh --snapshot` / `--reset` 支持黄金快照抓取与 Cron 定时重置。[线上演示模式文档](docs/ONLINE_DEMO_MODE.md)


### 3. 生产环境栈（Docker Compose）

**存储说明**：RBAC 状态写入已升级为数据库层 CAS 乐观锁（`compare_and_put_setting`）；Lite SQLite 模式仍建议单写入进程，Full PostgreSQL 部署通过 `schema_migrations` 跟踪版本化结构迁移。

`app` 服务会构建 Studio，并与 FastAPI 同源提供页面。默认栈是 ParadeDB。`enterprise` profile 另起 Qdrant、Redis 与 RustFS。默认宿主机端口已避开常见端口冲突：Studio `:18080`、ParadeDB `:15432`、Qdrant `:16333`/`:16334`、Redis `:16379`、RustFS `:19000`/`:19001`、vLLM `:18001`–`:18003`、Ollama `:21434`。不要在 Compose 已经提供 API 时再另起一个 `deltarag-api`。

同文档写入使用数据库租约，PostgreSQL 可以运行多个 API worker。同一集合的 Git 推送仍使用进程内锁，请把这些推送送到同一个 worker。Lite SQLite 仍建议每个数据库文件只跑一个写入进程。GitHub 文档导入为正式可用。Google Drive、SharePoint、OneDrive、Notion、飞书/Lark 与 Confluence Cloud 为 Beta：响应上限 8 MB，轮询默认 5 分钟，源端删除仍保留已导入副本和历史。微信 iLink 为 Preview。解析设置可以使用 Docling、PyMuPDF、MinerU 容器，或官方 MinerU 云 `https://mineru.net/api/v4`。云服务的 API Key 在设置里保存，之后不再回显。详见 [连接器说明](docs/CONNECTORS.md)。

```bash
# 全新数据库可设置一次性令牌，用于创建第一位管理员。已有用户后不再需要。
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

浏览器打开 `http://127.0.0.1:18080`。创建第一位管理员时填入上面的令牌。数据库及底层组件端口默认仅绑定本机回环地址 `127.0.0.1`。对外暴露前请使用随机强凭据（`deploy.sh` 公网模式自动生成），并设置 `DELTARAG_COOKIE_SECURE=true`。

发布包可从 GitHub Releases 下载对应的 `deltarag-compose-vX.Y.Z.tar.gz`，解压后启动已发布镜像：

```bash
DELTARAG_BOOTSTRAP_TOKEN='<your-first-admin-token>' docker compose -f docker-compose.yml -f compose.ghcr.yml up -d --wait --pull always
```

也可以用交互式初始化写入 `deltarag.yaml` 并启动所选栈：

```bash
uv run deltarag-setup
uv run deltarag-setup --yes --profile enterprise --start
uv run deltarag-setup --yes --profile vllm --probe-vllm
```

`vllm` 在有 NVIDIA GPU 时启动嵌入 `:18001`、重排 `:18002` 和对话 `:18003`（可通过 `VLLM_EMBED_PORT` / `VLLM_RERANK_PORT` / `VLLM_LLM_PORT` 覆盖）。当 DeltaRAG 运行于 Docker 容器内并连接宿主机本地 vLLM / Ollama 时，Compose 已注入 `host.docker.internal:host-gateway` 且本地回环地址会自动回退至 `host.docker.internal`（请确保宿主机 vLLM 使用 `--host 0.0.0.0` 监听而非仅 `127.0.0.1`）。Apple Silicon 不能运行该 CUDA 镜像；`--allow-download --start-vllm` 会安装 PyPI `vllm-metal`，只在 `:8003` 提供小型对话模型，不提供嵌入或重排。

### Ollama 兼容选项

在 **设置 → 模型服务**的嵌入或对话配置中选择 **Ollama（兼容）**，填写本地服务地址（宿主机默认 `http://127.0.0.1:11434`，Docker Compose `--ollama` 宿主机端口默认 `http://127.0.0.1:21434` 或容器内 `http://ollama:11434`）并选择已安装的模型。嵌入维度需匹配模型，例如 `all-minilm` 为 384 维。切换嵌入模型时使用新的知识库。工具调用和图像输入取决于所选对话模型。

可用以下命令运行 CPU 容器并拉取嵌入模型：

```bash
docker compose --profile ollama up -d --wait ollama
docker compose exec ollama ollama pull all-minilm
```

Ollama 适配器连接本地服务，无需 API 密钥。视觉嵌入和重排可分别配置其他供应商。

### 4. 启动 MCP Server

```bash
# Stdio 传输（适用于 Grok Build、Claude Desktop、Windsurf、Cline）
uv run deltarag-mcp

# Streamable HTTP 传输
uv run deltarag-mcp --transport streamable-http --port 8001
```

---

## 环境变量配置

DeltaRAG 自动加载 `deltarag.yaml`（如存在）并叠加界面保存的加密配置。常用环境变量如下：

| 环境变量 | 说明 |
| :--- | :--- |
| `DASHSCOPE_API_KEY` | 阿里百炼（DashScope）API 密钥，用于 `qwen3-vl-*` 与对话模型 |
| `JINA_API_KEY` | Jina AI API 密钥，用于 `jina-embeddings-v4/v3` 与 `jina-reranker-m0/v3.5/v3` |
| `DELTARAG_ADMIN_TOKEN` | 可选静态管理员 Token，用于无界面脚本访问系统设置 API |
| `DELTARAG_MASTER_KEY` | 可选 Fernet 主密钥，用于加密持久化保存的提供商密钥 |
| `DELTARAG_POSTGRES_RLS_ENABLED` | 可选 PostgreSQL 行级安全隔离开关（设为 `true` 并配合非超管 `DELTARAG_POSTGRES_RLS_ROLE`） |
| `TAVILY_API_KEY` / `EXA_API_KEY` / `DEEPSEEK_API_KEY` | 可选联网搜索密钥，供 AI 对话使用，包含 DeepSeek Search |

完整配置示例见 [deltarag.example.yaml](deltarag.example.yaml)。

### 平台配置快照

以平台管理员身份登录，在 **设置 → 关于** 可导出当前平台配置的 JSON 快照。快照省略凭据和工作区数据。导入时先预览新旧值，再确认应用。支持导入实验性功能、检索引擎、解析器设置，以及目标平台已配置模型的部分参数。部署、身份认证和平台资源设置会列入手动处理清单。导入会保留目标平台的凭据。

---

## 目录结构

```text
DeltaRAG/
├── src/deltarag/
│   ├── auth.py               # 多租户 RBAC、会话、个人资料与工作区归属隔离
│   ├── config.py             # Pydantic 配置模型与 YAML 加载器
│   ├── models.py             # API 与领域数据模型
│   ├── engine/               # 增量差分、多路检索、目录语义、对话引擎与示例导入
│   ├── interfaces/           # FastAPI REST/SSE 接口与 FastMCP Server
│   ├── parsers/              # Stage-0 页跳过、Docling、PyMuPDF 与远程 MinerU
│   ├── cli/                  # deltarag 命令：本地库、远程客户端、同步与评测
│   ├── providers/            # DashScope、Jina AI、vLLM、Ollama、OpenAI 兼容与 Mock 适配器
│   └── storage/              # SQLite、PostgreSQL/pgvector、CAS、Qdrant/Redis/S3 适配层
├── frontend/                 # React 19 + Vite + TypeScript + Tailwind CSS v4 工作台
├── benchmarks/               # 官方 BEIR、ViDoRe 与 Stage-0 回归评测脚本
├── tests/                    # Pytest 自动化测试套件
├── docs/                     # 架构设计、问题定义与阶段审计路线图
├── CHANGELOG.md              # 版本更新日志（Keep a Changelog + SemVer）
└── docker-compose.yml        # 生产级基础设施编排
```

---

## 测试与质量检查

```bash
# 后端单元与集成测试
uv run pytest -q tests/

# 后端代码规范检查
uv run ruff check src/ tests/

# 前端类型检查与生产构建
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

---

## 路线图

DeltaRAG 目前处于收敛阶段。下面的研究里程碑仍然是可被检验的结论。产品面不再完全冻结：[docs/design/deltarag-python-package.md](docs/design/deltarag-python-package.md) 中的官方 Python Package 已在 **v0.3.6** 交付。其余产品改动仍限于缺陷修复和实验所需。

| 方向 | 下一个里程碑 | 为什么重要 |
| :--- | :--- | :--- |
| **成本边界** | 在「变更比例 × 版面漂移」上扫描增量/全量成本比，并给出增量失效的区间 | Exp 7A 已在版面大幅重排的手册上出现 1.6 倍劣势；结论是边界而不是均值 |
| **身份与位置** | 在从未用于调参的留出集上，同时报告复用率与引文漂移率 | 96.44% 的漂移率是核心命题，需要一个没有参与调参的数字 |
| **LivingDocBench** | 在未安装 DeltaRAG 的环境下，至少评测两个外部系统 | 参考实现无法针对自己的考卷调参 |
| **基线** | 把朴素全量重建与哈希/CDC 增量管线提升为正式对照 | 只跟昂贵的图方案比较，会高估贡献 |
| **Python Package** | v0.3.6 已完成：`pip install deltarag`，同一引擎覆盖本地与远程，包含 CLI、目录同步、浏览器登录、MCP、本地 Studio 和 `deltarag eval`。v0.3.7 已完成：`deltarag login --device`，以及在服务保存了原始字节时把文件（含二进制）拉回本地。v0.3.8 已完成：Git 一次导入全部受支持文件并拒绝超过 5000 个文件的仓库，入库失败会返回给客户端，相同文本或只改行尾不产生新版本，提交未确认时退出码 7，拒绝指向目录外的符号链接，`deltarag eval` 拒绝使用 DeltaRAG 主目录，`deltarag doctor` 报告配置文件、备份提示和凭据文件权限，发布说明记录安装包大小。仍待完成：Windows 钥匙串与路径验证。设计见 [deltarag-python-package.md](docs/design/deltarag-python-package.md) | 本机和托管实例共用同一套版本化知识引擎。Git 保持可选 |
| **产品** | 上述软件包已在 v0.3.6 交付。其余产品面改动仍是缺陷修复和演示沙箱 | 与上面研究结论无关的功能仍不扩展 |

在任一项研究里程碑产出可检验结果之前，以下内容仍不在范围内：新连接器、该设计之外的认证方式、更多部署目标，以及任何无法对应到上述方向的检索功能。Python Package 已在 v0.3.6 交付。设备码登录和原始字节 pull 已在 v0.3.7 交付。v0.3.8 的 Git、同步和 doctor 检查见上面的 Python Package 行。Windows 凭据与路径验证仍待完成。四条研究里程碑仍待完成。

所有结果（包括负面结果）都索引在 [docs/ALPHA_AUDIT_AND_ROADMAP.md](docs/ALPHA_AUDIT_AND_ROADMAP.md)，并附协议、证据文件与每个数字的适用边界。

---

## 更新日志与开源协议

- 版本变更历史维护于 [CHANGELOG.md](CHANGELOG.md)，遵循 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) 与 [语义化版本 2.0.0](https://semver.org/) 规范。
- 本项目基于 [Apache License 2.0](pyproject.toml) 开源。
