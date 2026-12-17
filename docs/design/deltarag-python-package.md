# DeltaRAG Python Package 功能设计

状态：Phase 0 至 Phase 6 已在 `v0.3.6` 落地。`v0.3.7` 补上设备码登录（`deltarag login --device`）和原始字节 pull（文本与二进制）。`v0.3.8` 落地这些产品项：Git 一次导入全部受支持文件、推送后的入库失败会返回给客户端、仅换行符不同或文本相同不再产生新版本、`deltarag eval` 拒绝使用用户的 DeltaRAG 主目录、发布说明记录安装包字节数、绑定文件提交失败以退出码 7 结束且清单不前进、指向目录外的符号链接被拒绝、`doctor` 报告配置文件、备份提示和凭据文件权限。下文保留 `v0.3.5`（2026-12-16）审计时的目标描述；第 25 节标明各阶段状态。Windows 凭据与路径仍未验证。研究里程碑仍未完成。

基线代码：`pyproject.toml`、`src/deltarag/`、`frontend/`、`Dockerfile`、`docker-compose.yml`、`docker-compose.lite.yml`、`.github/workflows/release.yml`。

审计约定：

| 标记 | 含义 |
| --- | --- |
| 已实现 | 当前代码已提供该行为，后续只封装或调用 |
| 可复用 | 能力存在，但入口、默认值或调用边界需要接到新的包表面 |
| 需扩展 | 现有模块要加字段、分支或迁移，不另写一套引擎 |
| 需新增 | 仓库中没有对应模块 |
| 待验证 | 设计依赖尚未用实验确认的技术判断 |

产品句子是：One Engine, One Package, Local or Remote. 一套 `DeltaRAGService` / `DeltaDiffEngine`，一个 `deltarag` 发行包，本地进程内调用与远程 HTTP 两种运行环境。

---

## 1. Executive Summary

`pip install deltarag` 安装 `v0.3.8`。CLI 与服务是同一个包。无参数的 `deltarag` 会在本机拉起完整 FastAPI 与 Studio，数据落在 `~/.deltarag`。同一命令已经覆盖目录同步、远程客户端和科研入口，版本与服务相同。

后续实现应把现有引擎原样留下来：

- 文档解析、BLAKE3 增量差异、三分区双时态提交、检索、版本对比和 MCP 工具都在 `src/deltarag/engine/`、`src/deltarag/storage/`、`src/deltarag/interfaces/mcp_server.py`。
- 本地模式直接调用 `DeltaRAGService`，使用 SQLite WAL 与本地 CAS，不要求账号、Docker 或 Git。
- 远程模式调用目标实例已经存在的 `/api/v1` 与 `/mcp`。官方云与自托管实例使用同一套客户端。`login` 省略 `--host` 时连接官方云 `https://app.deltarag.org`；`--host` 指定自建实例。
- Git 继续作为可选的智能 HTTP 远端（`src/deltarag/git_ingest.py`），不作为本地知识库的运行前提。本地目录同步是另一条摄入路径，默认只推送变更，不承诺双向合并。
- 科研评估在进程内调用同一引擎，把包版本、语料指纹、解析器、分块、模型、检索参数和证据命中写入本地回执。远程评估分开记录客户端版本与服务端版本。

不另写一个 RAG 引擎，不把包做成聊天平台、Agent 框架、推理平台或通用 Git 客户端。

---

## 2. 产品背景与目标

DeltaRAG 已经是一个带 Studio 的版本化知识引擎：增量入库不调用生成模型，现行、预约生效和历史分块物理隔离，检索可以按业务时间和事务时间回溯。README 与 `docs/ARCHITECTURE_V02.md` 把内容身份、证据位置和有效时间分成三件独立的事。Python Package 要让这套语义离开「必须打开完整 Web 产品」的前提。

Git 同步适合把一个知识库当成远端仓库推送。`git_ingest.py` 在服务端维护 bare repo，用路径作为 `external_id`，用 blob SHA 跳过未变化文件。这条路径不覆盖下面三类人：

- 只想让 Obsidian 目录保持原样，并让编程助手读到当前版本的工程师。
- 拿到一份多版本语料和 `questions.jsonl`，希望一条命令复现实验的研究者。
- 已经用 Docker 或官方实例协作，希望用浏览器授权而不是把密码交给终端的团队成员。

目标：

1. 一条安装命令：`pip install deltarag`。
2. 本地知识库、CLI、进程内 SDK、本地 MCP、本地 Studio、评估入口共用一个引擎和同一份 SQLite。
3. 远程知识库通过目标实例自己的账号、API Key 和索引完成工作。登录远程不改本地默认目标。
4. 写入、删除和同步的目标实例在命令行上可预测。远程失败不退回本地。
5. 三个用户故事可以按第 24 节的验收标准逐条测试。

非目标见第 5 节。

---

## 3. 当前系统架构及实现现状

### 3.1 已经存在的包

`pyproject.toml` 声明项目名 `deltarag`，版本 `0.3.5`，`requires-python = ">=3.11.5,<3.14"`，许可证 Apache-2.0。构建后端是 hatchling。wheel 包含 `src/deltarag`，并强制带上 `src/deltarag/studio`。仓库里该目录目前只有 `.gitkeep`；Release 工作流在构建前把 `frontend/dist` 复制进去。

控制台入口：

| 脚本 | 实现 | 实际行为 |
| --- | --- | --- |
| `deltarag` | `deltarag.quickstart:main` | 准备 `~/.deltarag`，监听 `127.0.0.1:8000`，有 Studio 静态资源时打开浏览器 |
| `deltarag-api` | `deltarag.interfaces.api:main` | 按配置启动 API。容器镜像的 `CMD` |
| `deltarag-mcp` | `deltarag.interfaces.mcp_server:main` | MCP。默认 stdio，也可选 `streamable-http` 或 `sse` |
| `deltarag-setup` | `deltarag.setup_cli:main` | 交互式写 `deltarag.yaml` 的安装向导，面向仓库部署，不是终端用户的知识库 CLI |

没有 `deltarag sync`、`login`、`eval`、`kb`、`doc` 或 `context` 子命令。

依赖上，基础安装已经包含 FastAPI、uvicorn、NumPy、Pillow、PyMuPDF、MCP SDK、aiosqlite、cryptography、PyJWT、dulwich、httpx。Docling、PyTorch、psycopg、redis、vllm-metal 在 optional extra 中。默认嵌入提供方是 `mock`（`EmbeddingModelConfig.provider`），默认重排也是 `mock`。因此基础安装可以在没有 GPU、没有供应商密钥的情况下完成确定性的本地向量投影和 BM25。这不表示 mock 模型具有生产检索质量。

2026-12-16 请求 `https://pypi.org/pypi/deltarag/json` 返回 404。该名字当时未被占用。这不是预留，发布前必须再查一次。

### 3.2 引擎与存储

`DeltaRAGService`（`src/deltarag/engine/service.py`）是 FastAPI 与 MCP 共用的门面。它持有存储、CAS、解析器、嵌入器、重排器、`DeltaDiffEngine`、RBAC、用量、设置、外部 MCP、对话和基准运行器。它不是一个可拆走 HTTP 的纯算法库，但本地模式不需要再包一层算法，直接调用这个门面即可。

`DeltaDiffEngine.upsert` 的路径是：领取文档写租约、按页指纹跳过未变 PDF 页、BLAKE3 精确集合差异、复用未变向量、原子 `commit_delta`。文本身份哈希在 `engine/hasher.py` 的 `compute_text_exact_hash`。PDF 页指纹在 `parsers/page_skip.py`。

已核实的提交语义：`storage/sqlite.py` 与 `storage/postgres.py` 的 `commit_delta` 在乐观并发检查通过后执行 `new_ver = actual_base + 1`。文本在 `upsert` 入口按 `normalize_text` 比较，内容相同且嵌入模型未变则保持当前版本。源摘要相同也会短路。元数据、标题、格式、有效期或嵌入模型变化仍会产生新版本。

版本正文：`doc_versions.source_markdown`，由 `get_version_markdown` 读出。Studio 编辑器优先返回这份原文，而不是从分块反推。分块反推只是原文缺失时的降级。

并发：`document_write_leases` 是迁移 5，租约 60 秒，按 `(collection_id, external_id)` 互斥，SQLite 与 PostgreSQL 共用 `storage/document_leases.py`。冲突类型是 `ConcurrencyConflictError`，比较 `expected_base_version`。SQLite 打开时设置 `journal_mode=WAL` 和 `busy_timeout=5000`。进程内还有一把 `_write_lock`，它不跨进程。

存储后端由 `StorageConfig.backend` 选择，默认 `sqlite`，路径默认 `./data/deltarag.db`，CAS 默认 `./data/blobs`。`quickstart.prepare_local_environment` 在没有 `deltarag.yaml` 且没有 `DELTARAG_CONFIG` 时，把二者改到 `~/.deltarag/`（可用 `DELTARAG_HOME` 覆盖）。向量默认嵌在 SQLite 或 pgvector，Qdrant 与 RustFS 是可选后端。

### 3.3 HTTP、认证与密钥

API 组装在 `interfaces/api.py`。与本包直接相关的现有路由：

| 领域 | 路由 | 代码 |
| --- | --- | --- |
| 健康与版本 | `GET /api/v1/system/health` | `SystemHealth.version` 由 `service.health()` 写成 `__version__`。模型字段默认值 `"0.2.1"` 只是占位，不能当成运行版本 |
| 知识库 | `/api/v1/collections` | `routers/collections.py` |
| 文档与入库 | `/api/v1/collections/{name}/documents/...` | `routers/documents.py`。上传上限 100 MiB |
| 版本与目录 | `/api/v1/collections/{name}/lineages/...` | `routers/versions.py` |
| 检索 | `/api/v1/collections/{name}/search` 与 `/retrieve` | `routers/retrieval.py` |
| 工具形 API | `/api/v1/tools/...` | `routers/tools.py`。与 MCP 工具对齐 |
| 基准 | `/api/v1/benchmark/runs` | `routers/benchmark.py` |
| Git | `/git/{collection}.git` | `routers/git_http.py` |
| MCP | `/mcp` | `interfaces/mcp_http_transport.py` |
| API Key | `/api/v1/api-keys` | `engine/api_keys.py` |
| 互操作 | `/api/v1/interop/manifest`、OKF、NLWeb、OpenAI 向量检索形状 | `docs/KNOWLEDGE_BASE_INTEROP_2026-12-06.md` |

认证现状：

- 账号、会话、邀请、密码、Passkey 在 `auth.py` 的 `RBACManager`。会话 TTL 默认 168 小时。会话是 cookie，不是给 CLI 持久化的令牌。
- 工作区 API Key 前缀 `dr_`，只存 SHA-256，明文只显示一次。作用域是固定集合：`search:read`、`docs:read`、`tree:read`、`time_travel:read`、`ingest:write`、`docs:delete`、`docs:purge`、`web:fetch`、`benchmark:run`、`usage:read`。创建参数没有过期时间。
- 平台 OAuth（`platform_oauth.py`、`docs/PLATFORM_CUSTOM_OAUTH.md`）里，DeltaRAG 是第三方 IdP 的客户端。
- 工作区 OIDC（`workspace_oidc.py`、`docs/ENTERPRISE_OIDC.md`）里，DeltaRAG 仍是企业 IdP 的客户端。
- CLI 授权码与 PKCE 在 `interfaces/routers/oauth_cli.py`。DeltaRAG 是 `deltarag` 命令的授权服务器，不是通用第三方 IdP。同意页不接收密码，回调只接受回环地址。
- 回环地址上、还没有用户时，注册第一个管理员不需要 bootstrap token。一旦有用户，数据面要求会话或 API Key。非回环地址创建第一个管理员需要 `DELTARAG_BOOTSTRAP_TOKEN`。容器在没有该变量时把它写到数据目录的 `.bootstrap-token`（`interfaces/container_startup.py`）。
- MCP stdio 只在「未初始化且配置绑定回环」时免密钥（`interfaces/mcp_access.py`）。HTTP MCP 始终要求工作区 API Key。远程客户端传 `file_path` 会被拒绝。

因此「本地永久免账号」和「登录后仍免密钥」都还没有实现。未初始化窗口会在第一次注册后关闭。

### 3.4 Git、连接器与检索

Git 是服务端能力，不是客户端目录同步：

- bare repo 位于 CAS 目录的同级 `git/{tenant}/{collection}.git`。
- 清单是仓库旁的 `.sync.json`，按路径记录 blob SHA。SHA 相同则跳过 `upsert`。
- 支持的后缀：`.md`、`.markdown`、`.txt`、`.pdf`、`.docx`、`.pptx`、`.png`、`.jpg`、`.jpeg`、`.webp`。
- 单文件 100 MiB。一次同步最多处理 200 个受支持文件，超出部分记入错误。
- 从 `main` 消失的路径会 `delete_document(..., hard_delete=False)`，即归档并保留历史。
- 读需要 `docs:read` 或 `ingest:write`，写需要 `ingest:write`。浏览器 cookie 不能克隆。
- Studio 写入会经 `mirror_document` 投影回 bare repo。正在从 Git 入库时用 context var 避免回环。失败只记日志，不回滚已经提交的知识版本。

连接器（GitHub、Drive、SharePoint、OneDrive、Notion、飞书、Confluence）把外部系统导入服务端知识库。它们不监视本机 Obsidian 目录。

检索已经版本化。`SearchTemporalMode` 为 `latest`、`point_in_time`、`timeline_diff`。命中里的 `ChunkRecord` 带 `external_id`、`version`、`section_path`、`page_num`、`bbox`、`exact_hash`、`valid_from`、`valid_to`、`tx_from`、`tx_to`。MCP 工具 `search_latest`、`time_travel_search`、`compare_versions`、`browse_doc_tree` 返回这些字段。现行查询不得返回已替代或尚未生效的分块，这是 `docs/ARCHITECTURE_V02.md` 的不变量，包表面不得放宽。

### 3.5 MCP、Studio 与评估

MCP 已实现 10 个工具：`list_collections`、`list_files`、`search_latest`、`routed_search`、`time_travel_search`、`compare_versions`、`browse_doc_tree`、`upsert_document`、`delete_document`、`web_fetch`。错误文本形如 `code: message`，代码表在 `mcp_server.ERROR_CODES`。

`upsert_document` 接受内联 `content` 或本机 `file_path`。它把内容送进引擎，不把修改写回调用者原来的文件。删除同样只作用于索引中的文档。

Studio 路由在 `frontend/src/App.tsx`：概览、知识库、文档、差异、检索实验台、目录树、编辑器、对话、成员、用量、基准、设置。`resolve_studio_dist()` 依次查找 `frontend/dist`、仓库内的 `frontend/dist`、安装包内的 `deltarag/studio`。找不到时 API 仍启动，只是没有界面。

评估现状分裂成两处：

- 服务内 `BenchmarkRunner`（`engine/benchmark.py`）通过 HTTP 启动，结果只留在进程内存，最多约 64 条，同时只跑一个。自定义集上限 200 篇文档、100 条查询、100 万字符。相关性是文档级 `qrels`，没有版本号和证据坐标。
- 仓库 `benchmarks/` 下的 LivingDocBench、Exp 5–10 是研究脚本，不随「一条 `deltarag eval`」暴露。`docs/LIVINGDOCBENCH_SPEC.md` 规定了版本、双时态、章节和页码的记录方式。指标函数 `ndcg_at_k`、`recall_at_k`、`mrr_at_k` 与 `dataset_fingerprint` 在 `engine/benchmark_metrics.py`，可以复用。

`MockMultimodalEmbedder` 用 xxhash 特征做确定性投影。相同文本与维度得到相同向量。外部供应商模型、GPU 非确定内核和模型服务端漂移不在这个保证内。

### 3.6 部署事实

两套端口都要按代码写，不能只沿用 README 里的示例：

| 启动方式 | 容器内监听 | 宿主机映射 | 数据 |
| --- | --- | --- | --- |
| `docker run ghcr.io/deltarag-studio/deltarag`，工作目录 `/app` 且存在容器标记，没有 `deltarag.yaml` | `container_startup` 把端口设为 8080，主机 `0.0.0.0` | README 使用 `18080:8080`。卷 `/app/data` 对应默认相对路径 `./data` | SQLite ` /app/data/deltarag.db`，CAS `/app/data/blobs`，bootstrap token 在同目录 |
| `docker-compose.yml` | 环境变量把端口固定为 8000 | `127.0.0.1:18080:8000` | PostgreSQL，不是这条命令里的 SQLite。数据卷默认 `./data:/app/data` |
| `docker-compose.lite.yml` | 8000 | 见该文件 | 显式 `DELTARAG_SQLITE_PATH=/app/data/deltarag.db` |

镜像仓库由 `release.yml` 发布为 `ghcr.io/${{ github.repository }}`，稳定版标签同时有 `latest`。当前仓库是 `DeltaRAG-Studio/DeltaRAG`，因此镜像名与 README 中的 `ghcr.io/deltarag-studio/deltarag` 一致。Compose 默认镜像名是本地标签 `deltarag-full:local`，只有设置 `DELTARAG_IMAGE` 才指向 GHCR。

Release 工作流构建多架构镜像和 GitHub Release 附件（wheel、sdist、Studio tar、compose tar、benchmark evidence）。它不发布到 PyPI。

### 3.7 能力归类

| 能力 | 归类 | 依据 |
| --- | --- | --- |
| 解析、差异、三分区提交、双时态检索、版本对比、证据字段 | 已实现 | `DeltaDiffEngine`、`TemporalRetrievalEngine`、`SearchHit` |
| SQLite 单机存储、本地 CAS、WAL | 已实现 | `storage/sqlite.py`，`quickstart.py` |
| 相同内容不产生新版本 | 需扩展 | `commit_delta` 总是 `+ 1` |
| 目录同步且不搬运原文件 | 需新增 | Git 同步的是服务端 bare repo |
| 写回 Obsidian 原文件 | 需新增 | MCP `content` 只入库 |
| 重命名保持 `lineage_id` | 需新增 | `external_id` 是身份键，没有改键 API |
| 本地免账号持续使用 | 需扩展 | 免密钥窗口在首次注册后结束 |
| CLI 子命令、context、JSON 输出 | 需新增 | 只有四个互不相干的入口脚本 |
| 浏览器授权码 + PKCE 发给 CLI | 需新增 | 现有 OAuth 都是出站客户端 |
| 远程 CRUD 与检索 | 可复用 | HTTP API 与作用域已经存在，缺客户端 |
| 远程增量同步 | 需新增 | 服务端没有「客户端清单 vs 文档摘要」协议；可以先用现有 list/get/upsert 做，但要新的客户端状态 |
| Studio 界面 | 可复用 | 同一前端构建进 wheel |
| 本地 MCP 工具 | 可复用 | `deltarag-mcp` 已连接 `DeltaRAGService` |
| MCP 绑定当前 context、与远程登录隔离 | 需扩展 | stdio 会读取 `DELTARAG_API_KEY` |
| 进程内评估与实验回执 | 需扩展 | 指标与指纹可复用；版本化问题格式、持久回执、远程执行位置都没有 |
| PyPI 发布 | 需新增 | 只有 GitHub Release |
| 官方云默认主机 | 已定 | `https://app.deltarag.org`。`--host` 覆盖为自建地址 |

---

## 4. 用户故事与使用场景

三个故事是验收依据。本节只描述目标体验。实现边界在后面各节，验收条目在第 24 节。

### Story A：本地知识管理与 AI 协作

工程师在 `~/vaults/api-spec` 用 Obsidian 维护接口规范。

```sh
pip install deltarag
cd ~/vaults/api-spec
deltarag sync .
deltarag serve
```

`sync` 在默认本地数据目录维护知识库、索引和版本，原目录保持在原地。`serve` 打开本地 Studio，至少能看知识库和文件树、当前正文、历史版本、版本差异、检索命中和证据位置，以及这次同步与索引是否完成。

```sh
deltarag mcp
```

Cursor 通过这个本地 MCP 检索，回答现行分页上限是 100，并给出文件与版本。助手把上限改为 200 时，MCP 写入必须改磁盘上的原文件，并形成新的 DeltaRAG 版本。之后：

- Obsidian 里该文件已是 200。
- 版本差异能看出 100 到 200。
- 默认检索返回现行的 200。
- 显式历史检索仍能返回上一版的 100。

用户在 Obsidian 改了别的段落后再次 `deltarag sync .`。未变化文件不重新解析、不重新嵌入、不新增版本。

这条路径不注册账号，不连接远程，不使用 Git，不要求 Docker。

### Story B：科研评估与实验复现

研究者持有多版本语料和 `questions.jsonl`。

```sh
pip install deltarag
deltarag eval ./corpus questions.jsonl
```

评估在进程内调用包里的引擎，不要求先 `serve`。回执包含第 17 节列出的环境与结果。相同包版本、语料、问题集和配置，在确定性后端上得到一致结果。mock 嵌入属于确定性后端。外部模型必须在回执里标成非确定性，不得写成绝对可复现。

对照远程：

```sh
deltarag eval ./corpus questions.jsonl --host https://kb.example.com
```

语料传到该主机并在那里检索。回执同时保留客户端版本、服务端版本和证据命中。版本不同就记成不同的实验环境。

### Story C：远程知识库与团队协作

团队运行与现有镜像一致的实例。裸 `docker run` 的监听是容器内 8080；Compose 文件把应用设为容器内 8000，并把宿主机 18080 转到 8000。文档与 CLI 帮助必须把这两种映射写清楚，而不是只印 README 里的一种。

```sh
pip install deltarag
deltarag login --host https://kb.example.com
deltarag sync ./vault --host https://kb.example.com
```

`login` 打开系统浏览器，使用该实例已有的账号体系。CLI 不接收密码。同步把本地文件送到指定远程知识库，原文件留在本机。之后可以用 CLI 做远程知识库和文档的创建、读取、更新、删除，并用该实例的 Studio 查看版本与检索。

再次同步只传输发生变化的文件。登录本身不切换默认目标。远程连不上时命令失败，不改写本地库。Cursor 要访问团队库时，用户显式配置远程 `/mcp`，本地 `deltarag mcp` 不因登录而改连远程。

---

## 5. 功能范围与非目标

### 5.1 范围内

- 统一 CLI，以及进程内 Python SDK。
- 本地后端与远程后端的显式选择。
- 目录同步、版本化检索、历史检索、证据位置。
- 绑定本地文件的受控写回。
- 复用 Studio 的本地 Web。
- 复用现有 MCP 工具，并补上写回与 context 隔离。
- 在目标实例上新增 CLI 使用的授权码端点。授权完成后发放的长期凭据是现有工作区 API Key。
- 多主机凭据与 context。
- 进程内评估与远程评估回执。
- PyPI wheel 与现有 GitHub Release 的衔接。

### 5.2 非目标

- 第二套解析、分块、嵌入或检索实现。
- 把 Studio 对话、成员目录、连接器、IM、计费做成 CLI 的必备功能。这些页面可以继续随同一前端出现，但不是三个故事的验收项。
- 通用 Agent 运行时、工具编排框架或模型托管。
- 通用 Git 客户端、任意分支合并、或在冲突算法完成前承诺双向同步。
- 用 Python 包取代 Docker 全栈。PostgreSQL、Qdrant、Redis、RustFS、RLS 仍由现有部署提供。
- 强制所有自托管实例把登录委托给官方云。
- 为了表面一致，宣称本地 SQLite 与远程 PostgreSQL 在并发、RLS、连接器和容量上等价。

---

## 6. 总体架构设计

```mermaid
flowchart TB
  subgraph surfaces [包表面 需新增]
    CLI[deltarag CLI]
    SDK[Python SDK]
    Eval[deltarag eval]
  end

  subgraph existing [已有表面]
    Studio[Studio 静态资源]
    MCP[MCP 工具]
    API[FastAPI /api/v1]
  end

  subgraph backends [后端接口 需新增]
    Local[LocalBackend]
    Remote[RemoteBackend]
  end

  CLI --> Local
  CLI --> Remote
  SDK --> Local
  SDK --> Remote
  Eval --> Local
  Eval --> Remote
  MCP --> Local
  Studio --> API
  API --> Engine
  Local --> Engine

  subgraph engine [已有引擎 不复制]
    Engine[DeltaRAGService]
    Diff[DeltaDiffEngine]
    Store[StorageBackend]
    Engine --> Diff
    Engine --> Store
  end

  Remote --> API
  Store --> SQLite[(本地 SQLite 与 CAS)]
  Store --> PG[(实例 PostgreSQL 与对象存储)]
```

调用方向：

1. CLI、SDK、本地 MCP、本地评估在本地 context 下构造 `LocalBackend`，在进程内 `start()` 一个 `DeltaRAGService`。它们不经过 HTTP，因此不依赖会话。
2. `deltarag serve` 继续走 `create_app()`，让浏览器使用现有 REST。它和 CLI 打开同一 SQLite 文件。
3. 远程 context 下，CLI 与 SDK 只发 HTTP。知识库内容、版本和索引都在目标实例。客户端不在本地偷偷建一份影子索引来回答远程查询。
4. 远程评估的检索发生在目标实例；打分与回执写在客户端。两套版本都进入回执。

`DeltaRAGService` 今天同时包含对话、设置和外部 MCP。第一阶段不拆类。本地后端只调用文档、检索、版本、入库和健康相关方法。以后若要减掉本地进程的导入成本，再把这些方法后面的对象延迟构造。那是打包优化，不是新引擎。

---

## 7. 核心引擎复用与模块划分

### 7.1 保持不动的核心

下列模块是唯一的知识实现。本地、服务端和评估都调用它们：

| 模块 | 职责 |
| --- | --- |
| `parsers/factory.py`、`parsers/docling_parser.py`、`parsers/base.py` | 选择 Docling、Docling Serve 或 PyMuPDF，产出 `ParseResult` |
| `engine/hasher.py`、`parsers/page_skip.py` | 文本 BLAKE3 与 PDF 页指纹 |
| `engine/diff_engine.py` | 租约、差异、复用、提交 |
| `storage/base.py` 及 sqlite/postgres 实现 | 知识库、谱系、版本、三分区、检索 |
| `storage/migrations.py` | 有序迁移。新列只能追加迁移号 |
| `engine/retrieval.py`、`engine/routed_retrieval.py` | 现行、时点、目录路由检索 |
| `engine/service.py` 中的 upsert/search/compare/list 方法 | 对上的稳定门面 |
| `models.py` 中的 `DiffReceipt`、`SearchResponse`、`DocVersion` | 跨 HTTP 与 MCP 的数据语义 |
| `engine/benchmark_metrics.py` | nDCG、Recall、MRR、数据集指纹 |

研究脚本继续调用这些模块。禁止把 `benchmarks/run_*.py` 复制进包内再改一版算法。

### 7.2 建议的新模块

名称是实施时的建议，验收看行为不看类名。若落地时改名，必须保持本节的依赖方向。

| 建议路径 | 职责 | 不得做的事 |
| --- | --- | --- |
| `deltarag/backends/base.py` | 操作接口与能力声明 | 不实现检索算法 |
| `deltarag/backends/local.py` | 打开本机数据目录并调用 `DeltaRAGService` | 不复制 `DeltaDiffEngine` |
| `deltarag/backends/remote.py` | 调用现有 REST，附带 API Key | 不在本地重建索引来冒充远程结果 |
| `deltarag/cli/` | 参数、context、输出、退出码 | 不写业务规则 |
| `deltarag/sync/directory.py` | 扫描目录、清单、推送、写回绑定 | 不实现第二套 diff |
| `deltarag/oauth/cli_flow.py` | 仅客户端的 PKCE 与回环回调 | 不收集密码 |
| `deltarag/eval/runner.py` | 语料、问题、回执 | 不内嵌另一套召回 |
| 服务端 `interfaces/routers/cli_oauth.py` | 授权码、同意页、签发 API Key | 不引入新的账号库 |

依赖只允许从上表的表面指向 `DeltaRAGService` 或 HTTP。`engine/` 不导入 `cli/`。

### 7.3 与基础设施的边界

| 基础设施 | 本地包 | 完整实例 | 解耦方式 |
| --- | --- | --- | --- |
| 数据库 | SQLite | PostgreSQL，可选 RLS | 已有 `StorageBackend`。本地后端拒绝在未安装 `postgres` extra 时把 backend 设为 postgres |
| 任务队列 | 进程内嵌入补齐与入库租约 | 同样的代码；Redis 只在配置了 `cache_backend=redis` 时出现 | 评估与 CLI 使用同步 `upsert_*`，不依赖 Redis |
| 认证 | 回环所有者，或根本不走 HTTP | 会话、API Key、OIDC、Passkey | 本地进程内调用使用 `tenant_scope("default")`。远程只带 API Key |
| Web | 可选的 `serve` | 同一 `create_app` | SDK 与 eval 不启动 uvicorn |
| 对象存储 | 本地 CAS 目录 | 本地 CAS 或 S3 | 沿用 `create_cas` |
| 模型 | 默认 mock，可改为 Ollama、vLLM 或供应商 | 实例自己的模型池 | 模型标识进入版本绑定与评估回执。换模型必须视为新的实验环境 |

### 7.4 需要加在引擎上的最小扩展

这些扩展改现有函数，不新增平行的入库路径。

1. **源摘要短路。** 在 `DeltaDiffEngine.upsert` 解析之前，若调用者给出文件字节的 BLAKE3，且与该 `external_id` 上次成功提交的 `source_digest` 相同，并且 `valid_from` 使用默认的「现在」、标题与格式未变，则返回当前版本的收据且 `version` 不增加。摘要存入 `doc_lineages`，经 `migrations.py` 追加迁移。Git 的 blob SHA 清单可以保留为传输层优化；引擎短路保证任何入口重复提交都幂等。
2. **谱系改名。** 新增存储方法，在同一 `collection_id` 内把 `external_id` 改成新路径，保持 `lineage_id` 与版本号。目标路径已存在时返回冲突。
3. **来源绑定。** 为目录同步增加绑定记录：数据目录内的清单，字段包括知识库、`external_id`、相对路径、源摘要、同步根的规范路径。不把绝对路径写进可导出的 OKF 包。
4. **回环所有者。** `RequestAccess` 与 `authorize_mcp_tool` 增加仅由 `deltarag serve` 打开的开关。详见第 14 与第 19 节。
5. **SQLite `busy_timeout`。** 在 `SqliteStorage.init` 设置忙等，使 CLI 与 `serve` 同时写时等待租约而不是立刻 `database is locked`。具体毫秒数待验证，初值 5000，由测试在双进程下调整。

`mirror_document` 在文档属于目录绑定时直接返回。目录绑定的工作副本是用户的原文件，不再投影到 `~/.deltarag/git`。服务端 Git 知识库保持现有镜像行为。

---

## 8. 本地及远程运行模式

### 8.1 后端接口

两种后端暴露同一组操作名。每个方法返回现有 Pydantic 模型的 JSON 兼容字典，远程侧解析服务器的响应模型。操作包括：

- `capabilities() -> set[str]`
- 知识库：`list_collections`、`create_collection`、`get_collection`、`update_collection`、`delete_collection`
- 文档：`list_documents`、`get_document`、`get_content`、`upsert_text`、`upsert_file`、`delete_document`、`list_versions`、`compare_versions`、`restore_version`
- 检索：`search`、`time_travel_search`
- 同步：`sync_directory`（本地直接扫描；远程先读服务器摘要再上传变化）
- 诊断：`health`、`whoami`

`restore_version` 今天没有路由。语义是读出目标版本的 `source_markdown`，再调用现有 `upsert_text` 生成一个新的现行版本。历史行不改写。软删除的文档用同一次 upsert 清除 `is_deleted`。没有 `source_markdown` 的 PDF 不能用文本恢复，命令返回明确错误。

### 8.2 能力边界

| 操作 | 本地 | 远程 | 差异 |
| --- | --- | --- | --- |
| Markdown/文本入库与检索 | 支持 | 支持 | 远程由实例的解析器和模型执行 |
| PDF 页跳过与视觉区域 | 支持到本机解析器能力 | 支持到实例解析器能力 | 基础安装没有 Docling 时，`active_parser_backend()` 为 `pymupdf` |
| 历史检索与差异 | 支持 | 支持 | 都走现有时态查询 |
| 目录同步 | 读写本地文件 | 只上传，默认不覆盖本地 | 见第 12 节 |
| MCP | 本进程 stdio | 客户端直连实例 `/mcp` | 不设默认代理 |
| Studio | `serve` 拉起本进程 | 用户打开该实例的网站 | 本地不代理远程 UI |
| 评估 | 进程内引擎 | 实例上检索，客户端打分 | 回执分开记录版本 |
| Git 智能 HTTP | 不作为本地默认 | 已有，用 API Key 作 Basic 密码 | CLI 不把它包装成必须步骤 |
| 连接器、OIDC 管理、RLS、对话 | 不在 CLI 范围 | 留在 Studio | 不为了对称去实现 |
| 多租户 | 固定 `default` 租户 | 密钥所属工作区 | 远程密钥不能读其他工作区 |

远程调用失败时，`RemoteBackend` 抛出带 HTTP 状态的错误并结束。它不捕获连接错误再去打开 `LocalBackend`。

### 8.3 本地数据目录

默认目录是 `~/.deltarag`，与 `quickstart.prepare_local_environment` 一致：

```text
~/.deltarag/
  deltarag.db
  blobs/
  sync/                 # 目录同步清单，需新增
  contexts.json         # 非秘密的 context，需新增
  credentials/          # 仅当操作系统钥匙串不可用时，0600，需新增
```

环境变量 `DELTARAG_HOME` 改变这个根。某个 context 可以指向别的目录，供实验隔离。正在被 Docker 卷使用的目录可以被选为 context，但 CLI 必须在 `doctor` 里报告「另一个进程可能是权威写入者」。

---

## 9. CLI 命令规范

### 9.1 全局约定

建议实现为 `deltarag` 的子命令，保留现有无参数行为一个小版本：无参数等价于 `deltarag serve`，并在 stderr 写一行说明。`deltarag-api`、`deltarag-mcp`、`deltarag-setup` 保持原入口，避免打断容器与已有 MCP 配置。

全局选项：

| 选项 | 作用 |
| --- | --- |
| `--context NAME` | 使用该 context，高于当前 context |
| `--host URL` | 仅本次命令指向该实例。不写入 context，不改变下次默认 |
| `--json` | 机器可读结果写到 stdout |
| `--quiet` | 人读进度关掉。错误仍在 stderr |

优先级：命令行 `--host` 或 `--context` > 环境变量 `DELTARAG_CONTEXT` > 当前 context > 内置 `local`。`DELTARAG_API_KEY` 只作为该次进程的远程凭据，不写入磁盘，也不把 context 改成远程。密钥与 URL 同时存在时才使用密钥。只有密钥、没有主机，命令失败。

stdout 与 stderr：成功的机器输出只在 `--json` 时进入 stdout。进度、提示和日志进入 stderr。stdout 在 `--json` 下是一个 JSON 对象，不夹杂日志。禁止把令牌、密码、文档正文以外的机密写入任一输出；正文只在用户执行 `doc get` 或同步详情时出现。

退出码：

| 码 | 含义 |
| --- | --- |
| 0 | 成功 |
| 1 | 参数不合法 |
| 2 | 目标不存在 |
| 3 | 版本冲突或同步冲突 |
| 4 | 未认证 |
| 5 | 已认证但无权限 |
| 6 | 远程不可达，且没有回退 |
| 7 | 部分文件失败，清单已保存成功项 |
| 8 | 客户端与服务端不兼容 |

人读错误一行：`error: <code>: <sentence>`。`--json` 时 stderr 仍是这行，stdout 是 `{"ok":false,"error":{"code":"...","message":"..."}}`。`code` 与 MCP 的 `not_found`、`unauthorized`、`forbidden`、`invalid_argument`、`conflict` 对齐，并增加 `unavailable`、`incompatible`。

非交互：所有命令在没有 TTY 时不得等待确认。破坏性命令要求 `--yes`。没有 `--yes` 且没有 TTY 时退出 1。

### 9.2 身份

#### `deltarag login`

用浏览器向一台实例申请工作区 API Key。流程见第 10 节。

| 项 | 约定 |
| --- | --- |
| 参数 | `--host URL` 指定自建实例。省略时：当前 context 已是远程则用它的主机，否则用官方云 `https://app.deltarag.org` |
| 默认 | 不改变当前 context。默认作用域：`docs:read`、`tree:read`、`search:read`、`time_travel:read`、`ingest:write`、`docs:delete` |
| 选项 | `--scopes a,b` 覆盖默认。拒绝未知作用域。`docs:purge` 必须显式出现 |
| 本地 | 当前 context 为 `local` 时，`login` 仍登录官方云，不把 context 改成远程 |
| 远程 | 官方云与自托管使用同一客户端。主机必须是 https URL；回环允许 http |
| 输出 | 人读：主机、用户名、工作区、密钥前缀。`--json` 含这些字段，不含密钥明文 |
| 权限 | 浏览器里完成该实例已有的登录。同意页再签发密钥 |
| 错误 | 用户关闭浏览器、state 不匹配、实例不是 DeltaRAG、非 https：退出 4 或 1。不落盘半成品密钥 |
| 示例 | `deltarag login --host https://kb.example.com` |

`deltarag login` 不带 `--host` 时登录 `https://app.deltarag.org`。自建实例写 `--host`。登录不改当前 context。

#### `deltarag logout`

| 项 | 约定 |
| --- | --- |
| 参数 | `--host URL` 指定自建实例。省略时与 `login` 相同：远程 context 用它的主机，否则官方云 |
| 行为 | 调用 `DELETE /api/v1/api-keys/{id}`，然后删除本地副本。服务器已撤销时本地仍删除，退出 0 |
| 隔离 | 不修改本地数据库，不改当前 context |
| 示例 | `deltarag logout --host https://kb.example.com` |

#### `deltarag whoami`

| 项 | 约定 |
| --- | --- |
| 本地 | 输出 context 名、数据目录、包版本、解析器后端、嵌入提供方与模型。不访问网络 |
| 远程 | `GET /api/v1/system/health` 与当前密钥对应的身份。输出主机、密钥前缀、工作区、服务器 `version` |
| 失败 | 远程失败退出 6 或 4，不打印本地库来充数 |
| 示例 | `deltarag whoami --json` |

### 9.3 运行环境

context 的存储与优先级见第 11 节。

#### `deltarag context list`

列出 context 名称、种类（`local` 或 `remote`）、是否为当前、本地目录或主机。不含密钥。本地与远程都只是配置项，本命令不连接它们。退出 0。

#### `deltarag context use <name>`

把当前 context 设为已存在的名称。不存在则退出 2。不发起登录，不连网。

#### `deltarag context show`

输出当前 context 的非秘密字段，以及本次生效的覆盖（命令行与环境变量）。`--json` 机器可读。

创建与删除：

```sh
deltarag context create exp-a --home ~/.deltarag/exp-a
deltarag context create team --host https://kb.example.com
deltarag context delete exp-a
```

`create --home` 只创建目录配置，不复制另一份引擎。`delete` 不删除数据目录，除非另给 `--delete-data --yes`。删除当前 context 时把当前项退回 `local`。`local` 这个名字不能删除。

### 9.4 知识库

共同规则：目标由 context 决定。远程写操作在 `--json` 里回显 `host`，便于核对。删除知识库要求 `--yes`。

| 命令 | 职责 | 主要参数 | 本地 | 远程 | 权限 |
| --- | --- | --- | --- | --- | --- |
| `kb list` | 列出可见知识库 | `--json` | 本库全部 | 密钥可见的工作区库 | 远程 `docs:read` |
| `kb create <name>` | 创建 | `--description` | 调用 `ensure_collection` 的显式创建，不把「get 时自动建库」当成 create | `POST /api/v1/collections` | `ingest:write` |
| `kb get <name>` | 元数据 | | 支持 | 支持 | `docs:read` |
| `kb update <name>` | 改描述或显示名 | `--description`、`--rename` | `update_collection` | `PATCH` | `ingest:write` |
| `kb delete <name>` | 删除库及索引 | `--yes` | 支持 | 支持 | 远程需要工作区删除权限；本地回环所有者允许 |

默认知识库名是 `default`，与 `service.start()` 里确保的库一致。`sync` 在用户未指定 `--kb` 时使用 context 的 `collection`，其默认也是 `default`。

未知库退出 2。远程 403 退出 5。

```sh
deltarag kb create specs --description "API specifications"
deltarag kb list --json
```

### 9.5 文档

身份是 `external_id`，目录同步时等于相对 POSIX 路径。`lineage_id` 只在 `--lineage` 显式给出时使用。

| 命令 | 职责 | 要点 |
| --- | --- | --- |
| `doc list` | 列出文档 | `--kb`、`--include-deleted`、`--limit`、`--offset`。输出 `external_id`、`lineage_id`、`current_version`、`title` |
| `doc get <external_id>` | 当前正文 | 文本返回 `source_markdown`。`--version N` 读该版。PDF 输出元数据与「正文不可当作 Markdown」 |
| `doc add <file>` | 新文件 | `--external-id` 默认文件名。已存在退出 3，除非 `--upsert` |
| `doc update <external_id>` | 新版本 | `--file` 或 `--text`。可带 `--expect-version`。不匹配抛出现有 `ConcurrencyConflictError`，退出 3 |
| `doc delete <external_id>` | 归档 | 默认软删除。`--purge --yes` 才永久删除，远程要求 `docs:purge` |
| `doc history <external_id>` | 版本列表 | `version`、`committed_at`、`valid_from`、`valid_to`、差异摘要计数 |
| `doc diff <external_id>` | 两版差异 | `--from`、`--to`，默认上一版到现行。调用 `compare_versions` |
| `doc restore <external_id>` | 正向恢复 | `--version N`。生成新版本，不改历史。要 `--yes` |

本地 `doc update` 若该文档有目录绑定，先写原文件再入库，顺序见第 15 节。远程 `doc update` 只改实例，不改本地文件，除非该命令同时处于一次显式 `sync --pull` 中。

```sh
deltarag doc history specs/pagination.md --json
deltarag doc diff specs/pagination.md --from 3 --to 4
deltarag search "pagination limit" --kb specs --json
```

### 9.6 同步与检索

#### `deltarag sync [PATH]`

把目录纳入当前目标。细节在第 12 节。

| 项 | 约定 |
| --- | --- |
| 默认 | `PATH` 默认 `.`。模式是单向推送。不删除服务器上多出来的文档 |
| 选项 | `--kb`、`--prune`、`--pull`、`--dry-run`、`--host` |
| `--prune` | 工作副本中消失的绑定文件在目标上软删除。需要 `--yes` |
| `--pull` | 只从目标拉取绑定文件。本地有未推送修改则整次退出 3，不写文件 |
| 同时给出 `--pull` 与默认推送 | 非法，退出 1。双向同步不在本设计中 |
| 幂等 | 源摘要未变的文件计为 `skipped`，不产生版本 |
| 输出 | `updated`、`skipped`、`pruned`、`conflicts`、`errors` |
| 退出 | 全部成功或全部跳过为 0。有文件级错误为 7。冲突为 3 |

```sh
deltarag sync .
deltarag sync ./vault --host https://kb.example.com
deltarag sync ./vault --pull --kb specs
```

#### `deltarag search QUERY`

| 项 | 约定 |
| --- | --- |
| 默认 | 现行检索，`temporal_mode=latest`。`--kb` 默认 context 的 collection |
| 选项 | `--top-k`（1–50）、`--at-time`、`--as-known-at`、`--version`、`--lineage`、`--json` |
| `--version` | 客户端读该版 `valid_from` 与 `committed_at`，再调用现有 point-in-time：`at_time=valid_from`，`as_known_at=committed_at`。不新增检索引擎模式 |
| 输出 | 每条含 `external_id`、`lineage_id`、`version`、`section_path`、`page_num`、`text` 摘录、分数、`degradations` |
| 权限 | 远程 `search:read`；带时间参数时还要 `time_travel:read` |
| 示例 | `deltarag search "pagination limit" --version 3 --json` |

检索降级沿用 `SearchDegradation`，不得在 CLI 里把 `degraded_empty` 说成「没有相关知识」而不带 `code`。

### 9.7 服务与科研

#### `deltarag serve`

等于今天的 `quickstart.main`，并打开第 14 节的回环所有者开关。

| 项 | 约定 |
| --- | --- |
| 选项 | `--host` 默认 `127.0.0.1`，`--port` 默认 8000，`--no-browser`，`--home` |
| 绑定 | 只有用户显式 `--host 0.0.0.0` 才监听所有接口，此时关闭回环所有者并在 stderr 警告 |
| 远程 context | 拒绝启动，退出 1。远程实例已经有自己的 Web，本命令不转发 |
| 端口占用 | 退出 6，不自动换端口 |
| 示例 | `deltarag serve --no-browser` |

#### `deltarag mcp`

| 项 | 约定 |
| --- | --- |
| 当前 context 为 local | 以 stdio 启动现有 MCP 服务器，数据目录是该 context 的 home。不读取 `DELTARAG_API_KEY` |
| 当前 context 为 remote | 默认不启动代理。退出 1，提示使用 `--print-config` |
| `--print-config` | 打印一段 JSON。本地是 stdio 命令；远程是该主机的 `https://host/mcp` 与「从钥匙串取出密钥放到客户端环境变量」的说明。标准输出里不打印密钥 |
| `--transport` | 仅本地，且仅 `stdio`。HTTP 传输留给已经在跑的 `serve` / 实例 |

```sh
deltarag mcp
deltarag --context team mcp --print-config
```

#### `deltarag eval CORPUS QUESTIONS`

见第 17 节。`--host` 表示远程检索。没有 `--host` 时即使当前 context 是远程，也拒绝执行，退出 1。评估必须显式选择目标，避免当前 context 把语料送到团队实例。

#### `deltarag doctor`

只读检查：包版本、Python、数据目录权限、SQLite 是否可打开、迁移版本是否与本包一致、Studio 资源是否存在、解析器后端、嵌入提供方、当前 context、远程 health 是否可达。远程检查失败不改变退出码以外的状态；本地故障退出 1，远程不可达在用户指定了 `--host` 时退出 6。不打印密钥。

#### `deltarag version`

stdout 打印包版本。`--json` 增加 Python、平台、`storage_backend` 能力。指定 `--host` 时附加服务器 `SystemHealth.version`，并在二者不同时把 `compatible` 设为按第 23 节规则计算的布尔值。版本不同本身不是失败。

---

## 10. OAuth 认证与授权设计

### 10.1 结论

标准授权码流程加 PKCE S256 可以做，而且应该做。它要新增的是「DeltaRAG 作为本实例的授权服务器」这一小段端点。现有平台 OAuth 与工作区 OIDC 继续负责「用户如何登录 Studio」，CLI 不替换它们，也不把密码交给终端。

长期凭据沿用工作区 API Key，而不是另存一套 refresh token。理由：API Key 已经绑定工作区、作用域和撤销；`create_api_key` 没有过期字段；会话 cookie 是为浏览器设计的，TTL 与 `HttpOnly` 都不适合多主机 CLI。授权码交换完成时，服务器创建一把密钥，明文只经回环回调交给 CLI 一次。授权码本身 60 秒、一次性。CLI 不保存授权码或访问令牌。

设备码流程对无浏览器的 CI 有用，但三个故事都不依赖它。本设计把它列为后续可选端点，不进入第一批验收。`v0.3.7` 把它做成可选命令 `deltarag login --device`：终端打印短码，用户在已经登录的浏览器里确认，命令轮询直到拿到 API Key。浏览器回环登录仍是默认路径。CI 继续使用已经签发的 `DELTARAG_API_KEY`。

自托管实例在自己的源上完成全部步骤。客户端不向其他主机交换令牌。

### 10.2 时序

```mermaid
sequenceDiagram
  participant CLI
  participant Loop as 回环回调
  participant Browser
  participant AS as 目标实例

  CLI->>AS: GET /api/v1/system/health
  CLI->>AS: GET /api/v1/interop/manifest
  CLI->>Loop: 监听 127.0.0.1 随机端口
  CLI->>Browser: 打开 /api/v1/oauth/cli/authorize
  Browser->>AS: 若无会话则走现有登录页
  AS->>Browser: 同意页显示主机、作用域、工作区
  Browser->>AS: 用户同意
  AS->>Loop: 重定向带 authorization code 与 state
  CLI->>AS: POST /api/v1/oauth/cli/token 带 code 与 code_verifier
  AS->>CLI: 一次性返回 dr_ API Key 与 key_id
  CLI->>CLI: 写入钥匙串，内存中的明文丢弃
```

### 10.3 端点

全部挂在目标实例上，由新增路由实现：

| 端点 | 行为 |
| --- | --- |
| `GET /api/v1/oauth/cli/authorize` | 参数：`response_type=code`、`client_id=deltarag-cli`、`redirect_uri`、`state`、`code_challenge`、`code_challenge_method=S256`、`scope`。`redirect_uri` 只允许 `http://127.0.0.1` 或 `http://[::1]`，且端口与本次注册一致 |
| 同意页 | 已有会话则显示。没有会话则转到现有 `/login`，成功后回到同意页。登录手段是该实例已经启用的密码、Passkey、平台 OAuth 或工作区 SSO |
| `POST /api/v1/oauth/cli/token` | 校验 code、PKCE、redirect_uri。成功则 `generate_key()`，返回 `access_token`（即 API Key）、`token_type=Bearer`、`key_id`、`scope`、`workspace`。响应不写访问日志的正文 |
| `POST /api/v1/oauth/cli/revoke` | 登录用户撤销自己签发的 CLI 密钥。CLI 的 `logout` 直接调用已有的密钥删除接口 |

`client_id` 是内置公开客户端，没有 client secret。PKCE 是必选项。不提供 `password` grant，不提供把 `client_secret` 放进 CLI 的机密客户端模式。

### 10.4 发现、范围与生命周期

发现：开浏览器之前请求健康与 `/api/v1/interop/manifest`。响应里的产品标识必须来自本包的健康字段。主机名与用户输入做规范化比较，拒绝开放重定向。非回环主机拒绝 `http://`。证书失败则退出，不降级。

首次连接一台主机时，stderr 打印主机、证书主体和服务器版本，然后才打开浏览器。`--json` 与非 TTY 下改为要求环境变量 `DELTARAG_TRUST_HOST=1`，否则退出 1。这样脚本不能在用户未见过主机时静默授权。

同意页的作用域不能超过当前用户自己的权限。`engine/api_keys.py` 已有 `account_allows_scope`。服务器再次过滤。默认范围见 `login`。用户可在同意页取消 `ingest:write` 与 `docs:delete`。

生命周期：

| 物件 | 寿命 | 存放 |
| --- | --- | --- |
| `state`、`code_verifier` | 内存，流程结束即弃 | 不写盘 |
| authorization code | 60 秒，一次 | 服务器内存或数据库，用过即删 |
| API Key | 直到撤销。现有模型无 TTL | 客户端钥匙串；服务器只存哈希 |
| 会话 cookie | 现有 168 小时 | 只在浏览器 |

刷新：没有单独的 refresh token。密钥失效时 `whoami` 得到 401，CLI 提示重新 `login`。不自动打开浏览器。

撤销：`logout` 删除服务器密钥和本地副本。用户在 Studio 的 API 设置里删除密钥后，下次远程命令退出 4。

多账号：钥匙串记录按 `(host, workspace_id, user_id)` 索引。一个主机可以有多把密钥。context 保存它选用的哪一条记录的查找键，不保存密钥。

登出与失效：本地 context 没有登出语义。远程登出不影响其他主机，不影响本地库。

无人值守：不走浏览器。操作者事先用有浏览器的环境 `login`，或在秘密管理器里注入 `DELTARAG_API_KEY`。CLI 不提供密码提示符。

回调安全：`state` 与会话绑定并常量时间比较。`redirect_uri` 在授权与兑换时必须一致。回调只接受本进程监听的那个端口。日志格式化函数剥离 `code`、`access_token`、`dr_` 开头的字符串。HTTPS 是非回环主机的硬条件。回环回调使用 HTTP，因为操作系统钥匙串与本机端口不经过网络；授权请求本身发往实例的 HTTPS。

---

## 11. 运行上下文管理

### 11.1 模型

`contexts.json` 放在 `DELTARAG_HOME`，默认 `~/.deltarag/contexts.json`。它不是密钥库。

```json
{
  "current": "local",
  "contexts": {
    "local": {"kind": "local", "home": "~/.deltarag", "collection": "default"},
    "exp-a": {"kind": "local", "home": "~/.deltarag/exp-a", "collection": "default"},
    "team": {"kind": "remote", "host": "https://kb.example.com", "credential": "kb.example.com|workspace|user", "collection": "specs"}
  }
}
```

内置 `local` 在文件缺失时生效，不需要先执行创建。

### 11.2 优先级与不变量

一次命令的目标按第 9.1 节的优先级解析，解析结果记入 `--json` 的 `target` 字段：`kind`、`home` 或 `host`、`collection`。

不变量：

1. 默认目标是本地 `local`。安装后第一条命令不访问网络。
2. `login` 只增加凭据。它不执行 `context use`。
3. 远程 DNS、TLS、连接和 5xx 失败退出 6。代码路径里不允许 `except` 之后构造 `LocalBackend`。
4. `kb delete`、`doc delete`、`sync --prune` 的 `--json` 目标必须与用户传入的 `--host` 或当前 context 一致。实现上由解析函数返回不可变目标对象，写操作只读该对象。
5. 本地 MCP 进程的配置在启动时复制本地 context 的 `home`。它不读取远程凭据环境变量。
6. 只有 `sync`、`doc add`、`doc update` 且目标为远程时，文件字节才会离开本机。`search`、`doc list`、`whoami` 不上传库文件。`eval --host` 会上传语料，帮助文本与确认规则见第 17 节。

实验用的第二套本地库通过 `context create --home` 完成。两套目录的 SQLite 文件不同，检索互不可见。

---

## 12. 文件同步及 Git 集成

### 12.1 入口如何汇合

所有入库最终调用 `DeltaRAGService.upsert_text`、`upsert_file` 或 `delete_document`。差异只在「谁决定调用、身份键从哪来」。

```mermaid
flowchart LR
  Obsidian[Obsidian 原文件] --> DirSync[目录同步 需新增]
  CLIDoc[CLI doc 命令] --> Bind[源绑定与摘要]
  MCPWrite[MCP 写入] --> Bind
  StudioEdit[Studio 编辑器] --> Svc
  GitPush[Git 智能 HTTP] --> GitIn[git_ingest.sync_repository]
  DirSync --> Bind
  Bind --> Svc[DeltaRAGService.upsert 或 delete]
  GitIn --> Svc
  API[REST upsert] --> Svc
  SDK[SDK] --> Svc
```

| 入口 | 现状 | 目标语义 |
| --- | --- | --- |
| Git 推送 | 已实现。路径即 `external_id`，SHA 相同则跳过，消失则归档 | 保持。它是可选通道 |
| 目录同步 | 已实现。`deltarag sync`，清单在数据目录，源摘要相同则不产生新版本 | 原文件留在原地。相对路径即 `external_id` |
| CLI | 已实现。`deltarag` 与服务同版本，本地库与远程 tools API 共用命令 | 与 MCP、HTTP 共用 upsert |
| Studio / REST | 已实现 | 继续。目录绑定的文档写回原文件 |
| MCP | 已实现入库，不写回 | 有绑定时写回原文件再入库 |

### 12.2 权威数据

| 数据 | 权威 | 派生 |
| --- | --- | --- |
| 目录绑定的工作副本 | 用户磁盘上的原文件 | 同步清单只记录摘要与路径 |
| 版本历史 | `doc_versions` 与三分区中的分块 | 检索索引、TOC 向量、Git bare repo |
| 未绑定文档的正文 | `source_markdown` 与分块 | Studio 编辑器显示 |
| 远程知识库 | 目标实例的存储 | 本地文件只在用户执行推送或显式 pull 时相关 |
| Git bare repo | 该通道的传输副本 | 由 `sync_repository` 变成版本。不是 Obsidian 目录的镜像 |

索引可以从版本重建。版本不能从索引重建。原文件在绑定存在时优先于「再从分块反推一份 Markdown」。

### 12.3 目录同步规则

扫描根是用户给出的目录。忽略 `.git`、`.obsidian`、`.deltarag`、`node_modules`，以及所有点开头的路径。后缀集合与 `git_ingest._TEXT | _FILES` 相同，避免两条通道接受的文件类型漂移。单文件仍受 100 MiB 引擎上限约束。不继承 Git 的 200 文件上限；文件数很大时按批提交，进度打在 stderr。

清单放在数据目录的 `sync/<collection>.json`，不放进用户的 vault。每条记录：相对路径、源 BLAKE3、`lineage_id`、已确认的版本号、最后成功时间。清单在每个文件成功后立即原子替换，不等到整次同步结束。

变更检测：

1. 计算文件字节 BLAKE3。与清单相同则 `skipped`，不打开解析器。
2. 摘要不同则调用 `upsert_file` 或文本 `upsert_text`。PDF 进入引擎后仍使用已有页指纹跳过未变页。
3. 引擎源摘要短路使「清单丢失但内容未变」也不会增加版本。
4. 同步中断后，已写入清单的文件下次跳过；未写入的文件重试。重试因为短路而是安全的。

身份与移动：

- 稳定身份是 `lineage_id`。路径是 `external_id`。
- 同一次扫描中，旧路径消失、新路径出现、且源摘要相同：调用改名，保留谱系。不能唯一匹配时不猜测，把两条都报告为冲突，退出 3，不删除旧文档。
- 内容变化同时路径变化：不自动连到旧谱系。用户以后可以用显式 `doc` 命令处理。本设计不发明模糊匹配。

删除：默认不传播。`--prune --yes` 对「清单里有、目录里没有、且不是改名候选」的路径执行软删除。不提供同步触发的 `--purge`。

远程推送：客户端用清单与服务器上的源摘要比较。服务器需要在文档列表或内容接口返回 `source_digest`。这是第 7.4 节的字段，经现有文档 JSON 带出。摘要相同则不上传。不同则上传完整文件。不实现二进制差分协议；「增量」指跳过未变文件，以及服务器内部的分块复用。

远程 pull：仅 `--pull`。服务器版本的摘要与清单不同，且本地文件摘要也与清单不同，则该文件冲突，不覆盖。本地未变时，若该文档保存了原始字节，则写回那些字节并更新清单；否则下载 `source_markdown`。`v0.3.7` 起，`upsert_file` 把原始字节写入 CAS，并记在 `doc_lineages.source_blob_uri`。之后的文本更新清空该字段，避免旧文件覆盖后来的 Markdown。没有原始字节的二进制文件仍然报错，不会用空文本覆盖。

冲突与 Git：目录通道和 Git 通道若指向同一 `external_id`，后一次成功提交成为新版本，前一次若带着过期的 `expected_base_version` 会得到 `ConcurrencyConflictError`。CLI 把该错误显示为冲突并停止该文件。不自动三方合并。

幂等：同一目录连续两次 `sync`，第二次 `updated=0`。重复上传相同字节不增加 `current_version`。

### 12.4 时序

```mermaid
sequenceDiagram
  participant User
  participant CLI
  participant Disk as 原文件
  participant Manifest as 同步清单
  participant Engine as DeltaDiffEngine

  User->>CLI: deltarag sync .
  CLI->>Disk: 枚举受支持文件
  loop 每个文件
    CLI->>Disk: BLAKE3
    CLI->>Manifest: 比较摘要
    alt 摘要相同
      CLI->>CLI: skipped
    else 摘要不同
      CLI->>Engine: upsert
      Engine->>Engine: 页跳过、分块复用、commit_delta
      Engine-->>CLI: DiffReceipt
      CLI->>Manifest: 原子更新该文件
    end
  end
```

远程推送把 `Engine` 换成「HTTP upsert」。比较步骤仍在客户端。

---

## 13. 版本管理与索引一致性

一次成功的知识变更：

```mermaid
sequenceDiagram
  participant Writer
  participant File as 绑定文件
  participant Lease as 写租约
  participant Ver as doc_versions
  participant Idx as 三分区与向量

  alt 文档绑定了原文件
    Writer->>File: 临时文件、fsync、替换
    Writer->>Lease: claim_document_write
    Writer->>Ver: commit_delta 含 source_markdown 与 source_digest
    Writer->>Idx: 现行分块切换，旧分块进入 history
    Writer->>Lease: release
  else 无绑定
    Writer->>Lease: claim
    Writer->>Ver: commit_delta
    Writer->>Idx: 同上
  end
```

写文件成功、提交失败：清单不更新，`doctor` 与下一次 `sync` 看到文件摘要领先于 `source_digest`，再次 `upsert`。因为替换已经完成，重试是在提交磁盘上的新内容。不回滚用户文件，避免把 Obsidian 里刚写上的句子撤掉。命令退出 7，并指出「文件已更新，版本未确认」。

提交成功、清单失败：下次同步依赖引擎短路，不增加版本，然后补写清单。

索引滞后：现有 `embed_status=PENDING` 与 `SearchDegradation` 已经表达「提交可见、向量未齐」。本地 CLI、远程 `search` 和 MCP 都会带出 `index_freshness` 与 `degradations`。远程 `--version` 不在这里猜时钟，调用方改用 `doc history` 里的 `--at-time` 与 `--as-known-at`。BM25 与原文检索在向量未完成时仍按现有引擎行为工作。Story A 里「100 改为 200」的正确性来自版本过滤和词法/精确标识，不依赖外部嵌入服务。`identifier_lookup.py` 已有精确标识通道，实施时用它覆盖这类改数查询，并在验收里固定查询词。

历史可见性：新版本提交后，旧分块 `valid_to` 落在提交时刻，现行查询使用当前时间，因此只看见 200。`--version` 或 `--at-time` 走 point-in-time，在旧版本的 `valid_from` 与其 `committed_at` 上取回 100。预约生效的 `chunks_staged` 继续按架构文档隔离，CLI 不把 staged 混进默认检索。

软删除把现行分块归档到历史。`doc restore` 写入新版本，旧版本号仍可检索。`hard_delete` 沿用现有清除语义，同步命令不调用它。

乐观并发：MCP 与 CLI 更新文本时带上读到的 `current_version` 作为 `expected_base_version`。服务器返回 `ConcurrencyConflictError` 时不重试覆盖。调用者重新读取后再决定。

Git 镜像与目录绑定：目录绑定跳过 `mirror_document`，避免 `~/.deltarag/git` 成为第二工作副本。只使用 Git 的知识库保持「Studio 写入推回 bare repo」的现有行为。两条通道不要配到同一个 collection，除非用户接受版本冲突而不是自动合并。`doctor` 在发现同一库既有 Git 清单又有目录清单时打印警告。

---

## 14. 本地 Web 服务

### 14.1 交付方式

`deltarag serve` 调用现有 `create_app()` 与 `resolve_studio_dist()`。优先使用 wheel 内的 `deltarag/studio/index.html`。开发树里存在 `frontend/dist` 时仍优先于未构建的空目录，顺序保持 `api.py` 的现有查找。

不开发第二套简化前端。Story A 需要的屏幕都已有路由：`/kb`、`/documents`、`/editor`、`/diff/:lineageId`、`/playground`、`/tree`。同步与索引进度使用现有提交列表 `GET /api/v1/collections/{name}/commits` 和入库任务接口。若这些页面缺少「上次目录同步摘要」，只加一块读取本地清单的只读 API，不改视觉系统。

从源码安装且没有构建前端时，行为与今天相同：API 可用，stderr 说明如何得到 Studio。PyPI wheel 必须包含已构建资源，这是 Release 工作流已经在做的复制步骤。

### 14.2 与完整实例的差别

| 能力 | `deltarag serve` | Docker / 完整实例 |
| --- | --- | --- |
| 文档、版本、差异、检索 | 有 | 有 |
| 对话、成员、连接器、企业 SSO、用量 | 前端资源仍在，本地默认配置不提供对应基础设施 | 由该部署决定 |
| 账号 | 回环所有者，不要求注册 | 第一个管理员与 bootstrap token |
| 数据库 | 该 context 的 SQLite | Compose 全栈是 PostgreSQL |
| 监听 | 默认 `127.0.0.1:8000` | 裸镜像 8080；Compose 映射 18080→8000 |

回环所有者：`serve` 在绑定回环时设置配置开关。`RequestAccess` 见到 TCP 对端是回环、且开关打开时，把请求视为 `default` 租户的写权限，即使已经有用户记录。对端地址取连接本身，不信任 `X-Forwarded-For`。绑定非回环时开关无效。Docker 镜像与 `deltarag-api` 不打开开关，因此发布到网络上的实例仍要登录。

多进程：允许一个 `serve` 与 CLI/MCP 共享 SQLite。写路径依赖文档租约、WAL 和即将设置的 `busy_timeout`。不支持两个 `serve` 作为相互独立的权威；`doctor` 发现同一数据库文件被第二个监听进程打开时报告这个状态。嵌入补齐工人可能重复领任务，现有 `(chunk_id, generation, exact_hash)` CAS 会拒绝过期回写。这一点沿用架构不变量，仍需在双进程测试里确认没有重复计费或重复版本。版本提交本身由租约与 `expected_base_version` 保护。

本地服务安全：默认不对外。不在日志里打印会话与密钥。CORS 保持配置里的本地源，不反射任意 Origin。

---

## 15. MCP 集成

### 15.1 进程模型

`deltarag mcp` 在本地 context 下调用现有 `mcp_server.main` 的 stdio 路径，但在导入工具之前把配置固定到该 context 的数据目录。工具列表、参数和 `code: message` 错误保持不变，避免已接入的客户端失效。

与 `serve` 共享持久化：两者指向同一 SQLite 与 CAS。MCP 不启动第二份嵌入配置。

远程：`--print-config` 输出实例的 `/mcp` URL。用户把该 URL 配进 Cursor。传输是已有的 Streamable HTTP，认证是 `Authorization: Bearer dr_...`。本地 stdio 进程不读取这把密钥，也不把调用转发到远程。需要远程工具时，客户端直接连远程。这样登录团队实例不会改变本机助手所读的库。

`web_fetch` 保持现有工具。它不是三个故事的必需项。本地免账号模式下是否暴露它：默认从本地 MCP 的工具清单中保留，但执行仍走 `read_shared_web_fetch_config()`。默认配置若没有提供方，就返回现有的失败结构。不在包里新增抓取器。

### 15.2 工具与写权限

沿用 `MCP_TOOL_SCOPES`。本地回环所有者进程内调用时，读工具与写工具可用，永久删除 `docs:purge` 要求工具参数 `hard_delete=true` 且实现上再要求环境变量 `DELTARAG_ALLOW_PURGE=1`。没有该变量时返回 `forbidden`。这比当前「未初始化则全部允许」更窄，避免助手默认清空历史。

远程 HTTP MCP 的作用域就是 API Key 上的作用域。Key 没有 `ingest:write` 时，`upsert_document` 返回 `forbidden`，与现在一致。

写入协议：

1. 助手提交新的全文 `content`，并带上它读到的 `expected_version`。这个参数是需扩展项；今天的 `upsert_document` 没有它。服务器映射到 `expected_base_version`。
2. 若文档存在目录绑定，且绑定根解析后的路径仍在同步根之内：把 Markdown 写到临时文件，`fsync`，再替换原文件。路径穿越、符号链接指向根外、设备文件都拒绝。
3. 文件替换成功后调用 `upsert_text`。
4. 没有绑定的文档只入库，不在磁盘上创建用户没要求的文件。
5. `file_path` 继续只对本地 stdio 开放。HTTP 上传字节走 `content`，与现有 `host_file` 限制一致。

失败恢复与第 13 节相同。文件已替换而提交失败时，工具错误码使用 `conflict` 或新的 `commit_pending`，消息里说明原文件已是新内容、需要重试入库。禁止返回成功。

审计：本地把 `DiffReceipt` 完整返回给客户端，其中已有版本号与差异摘要。远程沿用 API Key 的 `created_by` 与现有用量记录。不新增平行审计数据库。

删除：`delete_document` 默认软删除。绑定文件的默认行为是不删除磁盘文件，只在索引中归档，并在返回值里写明 `file_removed: false`。只有 `hard_delete` 加上显式的 `remove_file=true` 才删除原文件。Story A 不要求助手删除 Obsidian 文件。

---

## 16. Python SDK

SDK 是后端接口的薄封装，供进程内嵌入。不启动 HTTP。建议模块 `deltarag.sdk`，具体类名实施时可调整。

```python
from deltarag.sdk import open_local, open_remote

async with open_local() as backend:
    receipt = await backend.upsert_text(
        collection="default",
        external_id="specs/pagination.md",
        text="# Pagination\n\nThe limit is 200.\n",
        expect_version=4,
    )
    result = await backend.search("pagination limit", collection="default")

async with open_remote("https://kb.example.com", api_key=key) as backend:
    rows = await backend.list_documents("specs")
```

约定：

- 异步是主接口，因为 `DeltaRAGService` 与 httpx 都是异步的。提供同步包装 `open_local_sync()`，内部使用单独事件循环。不在已有循环里嵌套 `asyncio.run`。
- 异常：`NotFound`、`Conflict`、`Unauthorized`、`Forbidden`、`Unavailable`、`Incompatible`。它们从 `KeyError`、`ConcurrencyConflictError` 和 HTTP 状态翻译而来。调用者不必捕获 `httpx` 与存储异常才能写正常逻辑；未预期的异常原样抛出。
- 类型：公开方法的输入输出使用 `models.py` 已有模型。SDK 不定义第二套 `Hit` 数据类。
- 生命周期：`open_local` 调用 `service.start()` 与 `service.stop()`。退出上下文时取消后台嵌入任务并关闭 SQLite。同一数据目录不要在一个进程里开两个 `open_local`。
- 远程客户端超时默认 60 秒，上传单独按文件大小放宽，上限与服务器 100 MiB 一致。
- SDK 不读取「当前 context」，除非调用 `open_context()`。库代码嵌入时显式传目录或主机，避免继承终端用户的 context。

`open_context()` 给 CLI 用，按第 11 节解析。第三方应用应使用 `open_local` 或 `open_remote`。

---

## 17. 科研评估与可复现性

### 17.1 本地执行

`deltarag eval ./corpus questions.jsonl` 在进程内：

1. 使用临时数据目录，或 context 中显式给出的实验目录。默认临时目录，结束删除。`--keep-home PATH` 才保留。
2. 按清单把语料版本顺序 `upsert` 进临时知识库。`valid_from` 使用清单中的时间。
3. 对每个问题调用同一个 `search` / point-in-time 实现。
4. 用 `benchmark_metrics.py` 计算文档级指标，并单独计算证据命中。
5. 把回执写到 `--output`，默认 `./deltarag-eval.json`。

不调用 HTTP `BenchmarkRunner`。那个运行器有 200 文档与 100 万字符上限，且结果不落盘。研究脚本里的 LivingDocBench 仍是完整协议；CLI 是它的可安装入口，指标定义引用同一份函数和 `LIVINGDOCBENCH_SPEC` 的命中口径，而不是另起一套分数。

语料布局：

```text
corpus/
  manifest.json
  files/
    spec.v1.md
    spec.v2.md
questions.jsonl
```

`manifest.json` 列出 `external_id`、按顺序的版本文件、可选 `valid_from`。`questions.jsonl` 每行一个 JSON 对象：`id`、`query`、`relevant`（`external_id`、可选 `version`、`section_path`、`page`、`quote`）、可选 `at_time`。只有 `external_id` 与相关等级时，退化为现有 `BenchmarkQuery` 的文档级 qrels。带版本或坐标的行使用证据命中，不塞进旧的自定义集校验器。

证据命中：排名前 K 的某条同时满足约定的文档、版本、章节和页码记 1，否则 0。缺省 K 为 5。页码缺失的文本问题不要求页码。这与 LivingDocBench 的引文口径对齐，但 CLI 回执使用自己的 `schema_version`，不声称自己就是某一次 Exp 的冻结分数。

### 17.2 回执字段

| 字段 | 内容 |
| --- | --- |
| `schema_version` | 从 1 开始 |
| `package_version` | 客户端 `__version__` |
| `server_version` | 本地运行时与 `package_version` 相同。远程运行时取健康检查，缺失则为 `null` 且 `ok=false` |
| `corpus_sha256` | 清单与文件字节的稳定哈希 |
| `questions_sha256` | 问题文件字节 |
| `parser` | `health_parser_backend` 的名字，加上可取得的 Docling 或 PyMuPDF 版本 |
| `chunking` | `ParserConfig` 中的 `min_text_chunk_chars`、`max_text_chunk_chars` 与实际生效值 |
| `embedding` | provider、model、dimensions、是否 mock |
| `reranker` | provider、model、`top_n_candidates`；`none` 要显式写出 |
| `retrieval` | `top_k`、`fusion_mode`、`latency_mode`、tree boost、时态参数 |
| `metrics` | 指标名与数值，分母为 0 时写 `null` 并带原因 |
| `evidence` | 每题的命中版本、`lineage_id`、章节、页码、是否命中 |
| `seed` | 若该次配置没有随机步骤，写 `"deterministic"` |
| `environment` | Python、平台、`storage_backend` |
| `limits` | 见下 |

确定性：mock 嵌入、关闭重排、SQLite、固定语料与固定配置时，回执中的指标与证据字段必须一致。外部嵌入或重排把 `limits.deterministic` 设为 false，并写入提供方与模型标识。不承诺供应商权重不变。GPU 原子加和浮点差异若在未来的本地模型 extra 中出现，同样标为 false。没有跑过的配置不写「可复现」。

随机种子：现有 mock 路径不使用随机数发生器。回执仍记录 `PYTHONHASHSEED` 与用户传入的 `--seed`。只有实现确实把种子接到了采样时，才允许声称种子影响结果。

### 17.3 远程评估

```mermaid
flowchart LR
  Corpus[本地语料] -->|HTTPS 上传到临时知识库| Remote[目标实例引擎]
  Questions[questions.jsonl] --> Client[客户端打分]
  Remote -->|检索命中| Client
  Client --> Receipt[本地回执]
  Remote --> Logs[实例上的入库与用量日志]
```

执行位置：解析、版本提交、检索在目标实例。指标计算在发起命令的机器上，使用该机器安装的包。因此回执里的检索行为属于 `server_version`，指标代码属于 `package_version`。二者不同时都保留，`environment.same_engine` 为 false。不把远程分数标成「本包版本的成绩」。

传输：逐文件调用现有 upsert API。临时知识库名称包含随机后缀。默认在结束时 `DELETE` 该库。`--keep-collection NAME` 才留下，并且 NAME 必须由用户指定，避免覆盖生产库。

隐私：语料正文会写入目标实例，并可能进入该实例的备份、CAS 和用量统计。命令在 TTY 上先打印主机再继续；非 TTY 要求 `DELTARAG_EVAL_UPLOAD=1`。本地临时文件不发往其他主机。

结果归属：回执文件属于运行命令的用户。实例管理员仍能看到自己库里的文档与日志。CLI 不能保证远程删除覆盖了备份。

失败：上传一半后进程崩溃时，回执写 `incomplete: true` 与已创建的库名，退出 7。不把半次结果当成正式分数。

本地与远程两次评估即使数字相同，也是两份回执。`doctor` 与 `eval` 都不合并它们。

---

## 18. 数据存储及生命周期

| 位置 | 内容 | 删除方式 |
| --- | --- | --- |
| 用户 vault | 原文件 | 只有带 `remove_file` 的清除会动它。同步不搬移 |
| `DELTARAG_HOME` | SQLite、CAS、清单、context | `context delete --delete-data --yes` 或用户自己删目录 |
| 钥匙串或 `credentials/` | API Key | `logout` 与卸载说明。卸载 pip 包不删 `~/.deltarag` |
| 远程实例 | 知识库与日志 | 远程删除 API。客户端不声称已清除备份 |
| 评估临时目录 | 一次实验的库 | 进程结束删除，除非 `--keep-home` |
| Git bare repo | 选择 Git 通道的库 | 仍由实例数据目录持有。目录绑定的库不再写入这里 |

迁移：升级包时 `SqliteStorage.init` 已执行 `run_schema_migrations`。新版本只追加迁移。迁移历史不一致时现有代码抛出 `RuntimeError`，CLI 把它变成退出 8，提示使用与数据库相同的包版本，不自动删库。

降级：旧包看到更长的迁移历史会按现有检查失败。这是预期行为。不提供静默降级。

备份：本地模式复制整个 `DELTARAG_HOME` 即可，复制时不要并发写入；`doctor` 可以提示使用 SQLite 的在线备份 API。实施时若要做 `deltarag backup`，它是薄封装，不属于三个故事的首批范围。

`service.start()` 今天会确保存在名为 `default` 的知识库，并清理基准租户的库。本地 CLI 复用 `start()` 时必须接受这个行为，并在文档中写明：实验临时目录里出现 `default` 是启动副作用。评估运行器使用单独 collection 名称，不把题目写进用户的 `default`，除非用户 `--kb` 指明。

---

## 19. 安全与隐私

- 本地默认不监听非回环地址，不上传文件，不要求账号。
- 远程目标始终显式出现在 context 或 `--host` 中。
- 密码只出现在浏览器与实例之间。CLI 没有密码参数。若用户把密码放进命令行，那是他们的 shell 历史；本 CLI 不设 `--password`。
- API Key 不进 stdout、stderr、`--json` 和追溯日志。日志过滤器对 `dr_` 打码。
- 钥匙串优先。检测不到钥匙串时写入 `credentials/` 且权限 `0600`，`doctor` 报告这一降级。Windows 使用当前用户的 DPAPI 或等价的每用户秘密存储；若实施时选定的库不可用，则同样降级到 ACL 限制的文件，并在 `doctor` 里说明。此平台差异标为待验证。
- 授权码、PKCE 与重定向限制见第 10 节。
- 目录写回拒绝越出同步根的路径与符号链接。
- 永久删除与 prune 需要显式标志。非 TTY 再加 `--yes`。
- 远程 eval 上传需要 TTY 确认或 `DELTARAG_EVAL_UPLOAD=1`。
- 未授权与越权继续由 `RequestAccess`、API Key 作用域和工作区隔离执行。包客户端只是把 401/403 变成稳定退出码。
- 本地回环所有者不适用于 Docker 与 `0.0.0.0`。SSH 隧道会使对端仍是回环，这等于用户把本机端口转了出去。`doctor` 在检测到非直接本地使用时无法可靠判断，因此帮助文本写明：不要把 `deltarag serve` 的端口发布到网络。需要网络访问时用现有 Docker 部署与账号。
- Demo 模式、RLS、bootstrap token 的现有保护不削弱。

---

## 20. 错误处理与异常恢复

| 场景 | 行为 |
| --- | --- |
| 参数错误 | 退出 1，不写存储 |
| 库或文档不存在 | 退出 2 |
| `ConcurrencyConflictError` | 退出 3，输出期望版本与实际版本 |
| 同步改名无法唯一判定 | 退出 3，不删除 |
| 远程 401 | 退出 4，提示 `login` 或更换密钥 |
| 远程 403 | 退出 5，提示缺少的作用域 |
| 连接、TLS、超时 | 退出 6 |
| 部分文件失败 | 已成功项在清单中，退出 7，`--json` 含 `errors[]` |
| 迁移历史不匹配或健康版本无法解析 | 退出 8 |
| 文件已替换、版本未提交 | 退出 7，消息区分磁盘与索引 |
| 用户中断 | 当前文件的租约在进程退出后 60 秒过期。清单停在上一个成功文件 |

重试：网络上传对 429 与 503 最多 3 次，带退避。409 冲突不重试。本地 `database is locked` 在 `busy_timeout` 内等待，超时后该文件失败。

远程评估中断：保留临时库名称供用户删除，不把不完整分数写成最终回执。

Git 入库在 push 已接收但 ingest 失败时返回 HTTP 500，正文只说明入库没有完成，不附带内部异常。目录同步以 `DiffReceipt` 作为该文件成功的条件。一次同步导入全部受支持文件；超过 5000 个时整次拒绝，不导入也不删除。文本文件的源摘要经过 `normalize_text`，只改行尾不会产生新版本。

---

## 21. 性能与资源消耗

本文不给出延迟或吞吐承诺。仓库里的基准数字属于各自实验条件，不能挪用来当作 CLI 的 SLA。

实施时要测量的量，测量之前不写目标值：

| 测量 | 方法 |
| --- | --- |
| 冷启动到第一次本地 `search` 返回 | 临时目录，1 篇 Markdown，mock 嵌入，记录墙钟 |
| 未变化目录的 `sync` | 固定 N 个文件，第二次同步的 `skipped` 必须等于 N，并记录墙钟与读字节数 |
| 单文件小改的入库 | 记录 `DiffReceipt.summary` 的 `reused`、`inserted`、`pages_skipped` 与 `timings` |
| 双进程写 | `serve` 运行中 CLI upsert，确认没有损坏，记录锁等待 |
| 远程同步 | 记录上传字节与跳过文件数，而不是假设差分编码 |
| 评估 | 记录入库耗时、每题检索耗时、回执大小。分母写进回执 |
| 安装体积 | 比较基础 wheel 与 `[docling]`、`[postgres]` 的体积 |

资源：基础进程加载 FastAPI 与 NumPy，即使用户只做远程 CLI。这是当前依赖树的事实。第 22 节用延迟导入减轻远程用户的解析器与模型初始化，但不能在不拆包的情况下去掉已经声明的基础依赖。是否把 FastAPI 移出基础安装标为待决策：远程客户端理论上只需要 httpx，但「一个包」且 Story A 的 `serve` 需要服务器。保持单包，服务器依赖留在基础安装中。

本地默认不下载模型。mock 不触发网络。用户把嵌入改为 Ollama 或供应商后，下载与费用由那个运行时负责，`doctor` 只报告当前配置。

---

## 22. PyPI 打包及发布策略

### 22.1 安装与 extra

默认命令：

```sh
pip install deltarag
```

建议的 extra 映射到已经存在的 optional-dependencies，而不是新引入一套重复依赖：

| 安装 | 内容 | 对应现状 |
| --- | --- | --- |
| 基础 | Story A 的 Markdown 同步、SQLite、mock 嵌入、BM25、MCP、CLI、评估调度、Studio 静态文件 | 当前 dependencies。评估指标没有额外科学计算包 |
| `deltarag[parsers]` | Docling | 现有 `docling` extra 的别名 |
| `deltarag[postgres]` | 连接 PostgreSQL 的本地或开发存储 | 现有 `postgres` |
| `deltarag[redis]` | Redis 事件总线 | 现有 `redis` |
| `deltarag[local-models]` | Apple `vllm-metal` 可选 | 现有 `metal`，且仅 Python 3.12+ |
| `deltarag[all]` | parsers、postgres、redis | 不含 metal，避免非 Apple 主机解析失败 |

`docling-container` 继续只在 Linux 与 uv 索引覆盖下使用，不进 `[all]`，因为它和 `docling` extra 在 `tool.uv` 里被声明为冲突，并带 CPU torch。GPU 轮子不进默认发布。基础包是 `py3-none-any`，与现在的 `uv build` 一致。

Story B 的进程内评估使用基础安装即可跑通 mock 路径。Story C 的远程客户端使用基础安装里的 httpx。纯远程用户仍会装上 PyMuPDF 与 FastAPI。这是单包决策的代价，记录在风险里。延迟导入：`docling`、`psycopg`、`redis`、`vllm` 只在选定对应后端时导入。`parsers/factory.py` 已经通过 `is_docling_installed()` 在缺少 Docling 时走 PyMuPDF。保持这个行为。

### 22.2 平台、数据与模型

- Python：3.11.5 至 3.13，与 `requires-python` 一致。CI 已在 3.12 上发布。增加 3.11 与 3.13 的安装与 Story A 冒烟是发行门禁。
- 操作系统：macOS、Linux、Windows 都在支持声明内。Windows 上的路径、钥匙串与文件替换必须有 CI 或等效的实机测试后才能把声明从「目标」改成「已验证」。当前审计没有 Windows 运行记录。
- CPU 是默认。GPU 只属于可选本地模型或用户自备的 vLLM，不随基础 wheel 下载。
- 前端：沿用 Release 里「pnpm build 后复制到 `src/deltarag/studio`」再 `uv build`。sdist 已包含 studio 构件规则。PyPI 与 GitHub Release 使用同一次构建的同一 wheel。
- 模型缓存：不在包内。供应商与 Hugging Face 缓存沿用各自环境变量。评估回执记录模型标识，不记录密钥。
- 配置与数据：`DELTARAG_HOME`、`DELTARAG_CONFIG`、`deltarag.yaml`、`DELTARAG_*` 覆盖的现有规则保持。context 文件是新增的一层，不取代 `deltarag.yaml` 里的服务器配置。`serve` 在存在 `deltarag.yaml` 时仍尊重它，并在 stderr 说明该文件覆盖了默认的 `~/.deltarag`。这是 `quickstart` 的现有行为，必须保留。
- 版本协商：写操作比较 `major.minor`。服务器比客户端新的 minor 时，读操作允许，写操作退出 8，除非用户 `--allow-version-skew`。服务器更旧时，写操作同样拒绝。解析失败拒绝。健康检查里的 `version` 是比较源。

### 22.3 发布与许可证

PyPI 发布接在 `.github/workflows/release.yml` 的 wheel 构建之后，使用受信任发布（OIDC）上传同一 `dist/*.whl` 与 sdist。标签规则继续是 `vX.Y.Z`。预发布标签不推 `latest` 镜像，也不应成为 PyPI 的默认 yank 策略以外的稳定版。具体 workflow 权限在实施时按 GitHub 环境配置，本设计不新增第二种版本号。

许可证是 Apache-2.0（仓库 `LICENSE`）。第三方依赖随现有锁文件。Docling 与 PyTorch 只在 extra 中，其许可证在 `[parsers]` 的文档里点名，不静默打进基础 wheel。发布作业保留现有的哈希安装路径作为镜像构建方式；PyPI 包本身由 hatchling 从同一提交构建。

发布前再次请求 PyPI JSON。若名字被占用，停止发布并改用经维护者决定的名字。不在文档里预选备用名。

---

## 23. 兼容性与迁移策略

已有用户：

- `pip install` GitHub wheel 后执行 `deltarag` 仍启动本地服务。无参数行为保留到下一个小版本，stderr 提示 `serve`。
- `deltarag-mcp` 在未设置新的 context 时，继续使用 `load_config()` 的现有配置查找。新的 `deltarag mcp` 使用 context。两个入口并存，避免已写入客户端的命令失效。
- 数据库向后兼容依靠追加迁移。`source_digest` 与绑定表是新迁移。旧库打开后摘要为空，第一次同步会提交一次并写下摘要；若内容与当前版本的 `source_markdown` 字节规范化结果相同，短路必须识别这种情况，避免无意义的版本加一。比较规则使用 `hasher.normalize_text` 之后的 BLAKE3，与分块哈希同一规范化。此比较在实施时用「已有库、未改文件、升级后 sync」测试锁定。
- 新客户端对旧服务器：没有 CLI OAuth 端点时，`login` 失败并提示在 Studio 创建 API Key，然后设置 `DELTARAG_API_KEY`。远程 CRUD 仍可工作，因为 REST 已经存在。
- 旧客户端对新增字段：JSON 响应只追加字段。现有 MCP 工具参数保持可选。`expected_version` 缺省时维持今天的「不检查」行为，以免旧客户端无法写入。CLI 与新 MCP 包装默认带上版本。
- `SystemHealth` 模型里的默认版本字符串 `"0.2.1"` 应在实施时改为空字符串或删除默认值，避免将来有路径忘记赋值。这是兼容性修复，不是行为变更：`service.health()` 已经写入真实版本。

配置迁移不自动把 `deltarag.yaml` 转换成 context。`doctor` 打印它发现的配置文件路径。

---

## 24. 测试方案与验收标准

### 24.1 Story A

| 编号 | 标准 |
| --- | --- |
| A1 | 新虚拟环境 `pip install` 构建出的 wheel 后，只有 `deltarag sync` 与 `deltarag serve`，不设置账号、不启动 Docker、不初始化 Git，能完成入库 |
| A2 | 同步后 vault 内文件字节与同步前一致，文件仍在原路径 |
| A3 | Studio 或等价 API 能读到文件树、当前正文、两个版本和差异 |
| A4 | 现行检索返回修改后的 200，命中含相对路径与新版本号 |
| A5 | `--version` 指向旧版或 `--at-time` 落在旧有效区间时返回 100，且版本号是旧版 |
| A6 | 第二次对未改目录 `sync`，`updated=0`，`current_version` 不变 |
| A7 | 只改一个文件时，其他文件 `skipped`，该文件版本加一。PDF 夹具还断言 `pages_skipped` 大于 0 |
| A8 | MCP `upsert_document` 后，磁盘原文件包含新句子，引擎版本与文件一致 |
| A9 | 文件替换成功后注入提交失败，命令或工具失败；修复后再次同步得到恰好一个新版本 |
| A10 | `serve`、CLI `search` 与 MCP `search_latest` 对同一查询返回同一 `lineage_id` 与版本 |

### 24.2 Story B

| 编号 | 标准 |
| --- | --- |
| B1 | 不启动服务器，`deltarag eval` 对夹具语料退出 0 并写出回执 |
| B2 | 回执含第 17.2 节的全部字段。mock 配置下 `limits.deterministic` 为 true |
| B3 | 同机重复两次，指标与证据数组一致 |
| B4 | 把嵌入配置改为外部提供方时，回执 `deterministic` 为 false，且不省略模型名 |
| B5 | `--host` 指向测试实例时，检索发生在该实例：实例日志或临时库文档数可观察；客户端回执含不同的 `server_version` 当测试故意使用另一版本时 |
| B6 | 版本不一致的两次运行不能写进同一 `run_id`，也不能把 `same_engine` 标成 true |
| B7 | 未设置上传确认时，非 TTY 的远程 eval 退出 1 且不创建远程库 |

### 24.3 Story C

| 编号 | 标准 |
| --- | --- |
| C1 | 对测试实例走完授权码与 PKCE。拦截的授权请求不含密码。回调 state 被篡改时不签发密钥 |
| C2 | `http://` 非回环主机被拒绝。自托管实例在断网到其他主机时仍能完成自己的同意页 |
| C3 | `login` 之后当前 context 仍是 `local`。本地 `search` 不返回远程文档 |
| C4 | `sync --host` 后远程可列出文档，本地原文件还在。第二次同步上传字节数为 0 |
| C5 | 远程 `kb`/`doc` 的创建、读取、更新、软删除、历史与差异与 Studio 看到的版本号一致 |
| C6 | 错误主机退出 6，本地 `current_version` 不变 |
| C7 | 两个远程 context 的密钥不能读到对方工作区的库 |
| C8 | 本地 `deltarag mcp` 在已登录远程后仍只打开本地数据目录。`--print-config` 的远程 JSON 不含密钥，URL 指向该实例 `/mcp` |
| C9 | 无 `ingest:write` 的密钥调用远程 upsert 得到 403 与退出 5 |
| C10 | 双方都修改同一文件后推送退出 3，远程正文保持推送前的版本 |

### 24.4 其他必须覆盖的测试

- 删除后现行检索不返回该文档；`--at-time` 仍能返回删除前的证据；`restore` 产生更大的版本号并恢复现行正文。
- 未授权访问本地非回环 `serve` 返回 401。越权 API Key 不能读另一工作区。
- 新旧客户端：缺省 `expected_version` 的旧 MCP 仍能写入测试库；新 CLI 默认发送期望版本。
- 迁移：带数据的 v0.3.5 SQLite 用新包打开后文档还在，随后同步未改文件不增加版本。

性能测试只记录第 21 节的测量值，不断言具体毫秒数，直到有了提交进仓库的基线文件。基线文件若添加，必须带硬件、提交号和命令，放在 `benchmarks/` 而不是写进本设计的表格。

---

## 25. 分阶段实施路线图

顺序按依赖重排。已有能力不重复建设。

### Phase 0：边界确认（v0.3.6 已完成）

目标：把本文作为实施基线。无代码变更也算完成。

交付：本文。验收：第 3 节的「已实现」条目能在代码中找到。

### Phase 1：CLI 骨架与本地后端（v0.3.6 已完成）

复用：`DeltaRAGService`、`quickstart`、`load_config`。

新增：`cli` 解析、`context`、`LocalBackend`、`version`、`doctor`、`serve` 别名、`--json` 与退出码。

依赖：无远程、无同步。

验收：A 的服务启动部分；`whoami` 在离线时只报告本地；无参数 `deltarag` 仍能打开服务。

### Phase 2：目录同步与版本化检索（v0.3.6 已完成）

复用：`upsert_file`、`upsert_text`、页指纹、`compare_versions`、检索。

扩展：`source_digest` 迁移与短路、改名、同步清单、`search --version`。

新增：`sync`、`kb`、`doc`。

验收：A2、A4、A5、A6、A7，以及重复 sync 的幂等。

### Phase 3：本地 Web 与 MCP 写回（v0.3.6 已完成）

复用：`create_app`、Studio、`mcp_server` 工具。

扩展：回环所有者、绑定文件写回、`expected_version`、目录绑定跳过 Git 镜像、`busy_timeout`。

验收：A1、A3、A8、A9、A10。本地 MCP 不读取远程密钥。

### Phase 4：远程客户端与 OAuth（v0.3.6 已完成）

复用：REST、API Key 生成与作用域、现有登录页。

新增：`RemoteBackend`、`login`/`logout`/`whoami`、授权码端点、钥匙串。

验收：C1、C2、C3、C5、C7、C9。旧服务器没有 OAuth 时退回到手动 API Key 的说明。

### Phase 5：远程同步与多 context（v0.3.6 已完成）

复用：文档列表与 upsert。

新增：远程摘要比较、pull 的文本写回、冲突退出、context 隔离测试。

验收：C4、C6、C8、C10，以及 pull 不覆盖脏文件。

### Phase 6：评估（v0.3.6 已完成）

复用：`benchmark_metrics.py`、`dataset_fingerprint`、upsert 与 search。

新增：manifest、`questions.jsonl`、回执、临时库、远程上传确认。

验收：B1–B7。

### Phase 7：发行（v0.3.6 已发布到 PyPI；Windows 凭据与路径仍未验证）

复用：`release.yml` 的 wheel 与 Studio 复制。

新增：PyPI OIDC、3.11/3.13 与 Windows 冒烟、安装体积记录。安装包字节数会写进 GitHub Release 说明。Windows 冒烟仍未做。

验收：干净环境的 `pip install deltarag` 跑通 A1 与 B1。性能数字以测量记录归档，不作为本阶段的失败阈值，除非出现功能回退（例如未变化同步仍增加版本）。

每一阶段都可以单独合并。后一阶段不开始改写前一阶段已经验收的引擎语义。

---

## 26. 风险、技术债务及待决策事项

### 26.1 风险

| 风险 | 说明 | 处理 |
| --- | --- | --- |
| 门面过重 | `DeltaRAGService.start()` 会加载设置、清理基准租户、启动嵌入工人 | Phase 1 接受。评估使用临时目录。若启动时间不可接受，再延迟构造对话与外部 MCP，而不是复制引擎 |
| 相同内容产生新版本 | 已核实 | 源摘要短路是 Phase 2 的阻断项 |
| SQLite 多进程 | `busy_timeout` 已是 5000 毫秒 | 双连接测试确认第二个写会等待 |
| 回环所有者被隧道暴露 | 对端仍像本机 | 文档与 `doctor` 警告。网络部署继续走 Docker 与账号 |
| Git 与目录双写 | 两边都会 `upsert` 同一 `external_id` | 目录绑定跳过镜像；同时配置时 `doctor` 警告；冲突不自动合并 |
| 基础包体积 | FastAPI 与 PyMuPDF 对纯远程用户偏重 | 保持单包。extra 只剥离 torch、Docling、Postgres |
| 评估被误当成 LivingDocBench 复现 | HTTP 基准与研究脚本的口径不同 | 回执使用独立 `schema_version`，引用指标函数，不打印「等价于 Exp N」 |
| 远程删除不可靠 | 备份仍在管理员处 | 回执与帮助文本写明 |
| PyPI 名字竞争 | `deltarag` 已由本项目在 2026-12-16 注册并发布 v0.3.6 | 发布前再确认该版本未被占用 |
| Windows 凭据与路径 | 尚未在本审计中运行 | Phase 7 之前不把 Windows 标成已验证 |

### 26.2 技术债务

- `SystemHealth.version` 的模型默认值已在 v0.3.6 改为空字符串，运行值来自 `deltarag.__version__`。
- Git 同步不再在 200 个文件处截断。超过 5000 个受支持文件时整次拒绝。push 已接收但入库失败时，客户端收到 HTTP 500。
- `BenchmarkRunner` 内存态与自定义集体积上限不适合作为 CLI 评估的存储。保留给 Studio 的交互式基准。
- MCP 在未初始化时整站免密钥，与「永久删除需要额外开关」的目标并存期间，以 `deltarag mcp` 新入口的更严规则为准；旧 `deltarag-mcp` 的免密钥窗口保持到 Phase 3 明确改动它的测试为止，避免同一阶段偷偷改变旧入口。

### 26.3 待决策

1. 官方云主机名已定为 `https://app.deltarag.org`。`login` 省略 `--host` 时使用它；`--host` 只表示自建地址。
2. 设备码流程。`v0.3.7` 已实现为可选的 `login --device`，不替换浏览器登录。CI 仍使用 API Key。
3. 二进制文件的远程 pull。`v0.3.7` 在保存了原始字节时写回原文件。没有原始字节的二进制文件仍然拒绝 pull。
4. 是否在未来大版本把 FastAPI 从基础依赖挪到 `[serve]`。这会让「`pip install deltarag` 后立刻 `serve`」依赖 extra，与故事 A 的一句安装冲突。在故事 A 仍要求一句安装时，不拆。
5. `deltarag` 无参数行为在哪个小版本改为帮助文本。建议保留一个小版本。

### 26.4 待验证假设

- 5000 毫秒的 SQLite `busy_timeout` 足以让 CLI 与 `serve` 的租约串行，而不会在大 PDF 解析期间误超时。租约是 60 秒，忙等只覆盖获取数据库锁，不覆盖整个解析。
- `normalize_text` 后的文件级 BLAKE3 与「用户认为没改过的 Obsidian 保存」一致。仅行尾不同的目录同步和 Git 入库都保持原版本。验收在 `test_line_endings_do_not_create_a_version` 与 `test_line_ending_only_change_keeps_the_document_version`。
- 钥匙串写入失败时降级到权限 `0600` 的 `credentials/keys.json`，`doctor` 会说明这一点。Windows 的 DPAPI 与路径仍未在实机验证。
- 本地回环所有者打开后，现有测试里「初始化之后必须 401」的用例仍针对默认配置通过。新开关只由 `serve` 打开，默认配置保持关闭。
- 临时评估库调用 `service.start()` 时会删除基准租户。`deltarag eval` 拒绝 `--keep-home` 指向 DeltaRAG 主目录或任何已有 `deltarag.db` 的目录。省略该参数时使用新建的临时目录。
