# DeltaRAG 愿景、引擎审计与路线图

评审基线为 `v0.2.6`（`06ad4c2`），并纳入 2026-12-07 工作区的统一路由检索与异步入库验收。

## 终局目标（North Star）

**成为面向 AI Agent 与企业知识体系的「版本化多模态知识内核」（Git + Database for Living Knowledge）。**

DeltaRAG 不追求成为又一个通用聊天套壳或重型 Workflow 编排平台，而是补齐当前 RAG 生态长期缺失的底层内核能力：让持续演进的真实富媒体知识（合同、财报、API 规范、运维手册、工程图纸）像代码一样支持**增量提交、精准 Diff、按时态生效与可审计回溯**；在 **0 LLM 写入成本** 的硬约束下，通过统一的工作台与 **MCP / REST** 协议，为任何 Agent、IDE 与企业应用提供**零过期污染、原生多模态、可追溯到具体版本与页码图块**的权威上下文。

## 要解决的六类实际问题

| 实际痛点 | 传统 RAG / GraphRAG 的典型失效 | DeltaRAG 的目标解法 |
| :--- | :--- | :--- |
| **1. 「活文档」高频修订的写放大与成本失控** | 80 页 PDF 改两个数字或插一段话，传统方案整篇重解析重算向量；图谱派还要重烧大量 LLM Token 抽实体与摘要。 | Stage-0 页级跳过 + BLAKE3 精确指纹 + FastCDC 防边界漂移 + 可恢复异步微批队列，把写入工作量压在 $O(\Delta)$ 且入库 **0 LLM Token**。 |
| **2. 过期条款「幽灵召回」与新政「提前泄漏」** | 删除/改版后向量库或图谱残留旧节点，把废止价格、旧合规条款或下月才生效的政策当现行事实答复用户。 | 热/预发布/冷三分区物理双时态隔离（`Active / Staged / History`）：现行检索 0% 过期污染、支持未来定时生效、支持按 `(业务时间 × 记录时间)` 复现历史真相。 |
| **3. 复杂 PDF 图表与财报在 OCR 中的信息坍塌** | 强依赖 OCR 转纯文本或 VLM 逐页写摘要，耗时昂贵且在合并单元格表格、趋势图、架构图上频繁丢结构、漏数字。 | 原生多模态统一向量 + 分模态保底召回 + 预算受控跨模态精排，跳过有损文本转译，直接保留高清图块并回传视觉引证。 |
| **4. 「万篇大库粗排」与「百页长文精读」割裂** | 纯向量切片丢失长文章节层次；纯无向量目录树（PageIndex 类）在多文档规模化下扩展难且查询阶段多轮 LLM 又贵又慢。 | 零 LLM 的 Merkle 目录树 + 质心向量软聚焦，将跨库/多文件混合召回与单篇结构化目录导航融为一体。 |
| **5. 文档演进黑盒，无法回答「到底改了什么」** | 传统知识库只存扁平切片，无法追踪段落拆分、合并、移页与章节改名，法务与研发审阅只能人工肉眼比对。 | 将跨版本演化血缘（`REUSED / SHIFTED / MODIFIED / SPLIT / MERGED / EXPIRED`）存为一等公民，直接支撑结构 Diff、时间线回溯与变更问答。 |
| **6. 从单机 Demo 到团队私有化生产的断层** | 开源原型难满足工作区隔离、角色审批、附件防越权、本地 GPU 私有部署与外部 Agent 接入需求。 | 轻量化 SQLite 开箱即用 + 平滑切换企业栈（PostgreSQL/ParadeDB + Qdrant + RustFS + Redis + 本地 vLLM），内置多租户 RBAC、Blob ACL 与标准 MCP 工具链。 |

### 刻意不做的边界（Non-Goals）

- **不做重型可视化 Workflow 编排平台**：专注做好知识增量引擎、版本演进与标准 MCP/REST 供给，由上层 Agent 或编排器调用。
- **不在同步入库链路引入重型生成式 LLM**：跨文档多跳综合推理交由查询期 Agent 多轮工具调用完成，绝不牺牲「0 LLM 入库、秒级增量、无残留删除」的核心不变量。
- **不做脱离真实链路的纸面指标**：所有核心能力必须经受真实复杂 PDF、大规模背景语料、故障恢复与真实多模态模型成本的端到端校验。

DeltaRAG 的四条技术主线共同服务于上述目标：一次文档增删改以局部事务发布，保持写入延迟和模型成本可控，并让文本、图表、目录和历史引用都指向正确的版本。复杂 PDF 是覆盖四条主线的首批验收语料。

## 四项能力的最新审计结果

| 目标 | 已有实现及证据 | 当前缺口 |
| --- | --- | --- |
| 增删改无需重构整个知识库 | 按文档谱系计算增量，模型感知的嵌入缓存、页级预过滤（含预约版本）、片段移动复用、归档与清除路径齐备；跨版本演化对齐采用分块 `int32` SciPy CSR + 批量余弦 + 连通分量匈牙利匹配（Exp 6A 完整消融：5 对真实 PDF 提速 **`11.0×–118.4×`**，受控规模 $N=4,000$ 实跑 `474.2 s → 5.5 s` / **`86.0×`** 且连通分量降峰值内存 **`63.8%`**；FastCDC 消除英文头部编辑边界级联，复用率 **`99.48%`** vs 滑动窗口 `4.38%` 且 SciFact 300 题检索无损）。SQLite 与真实 Docker PostgreSQL 均完成 `0 / 100 / 1,000 / 10,000` 份背景文档固定修订扩展性验证（PG 页级增量 P50 稳定 **`243.8–257.7 ms`**，10K 混合并发读写 **`4.86 ops/s`** 零错误零幽灵），并通过跨后端重复提交、并发改删顺序与进程强杀重启契约回归（PR #8）。已完成 **Docling 2.156.0** 与 **MinerU 2.7.6** 真实解析器对照，并在真实 Docker PG（`pgvector` HNSW）与 Qdrant 上闭环 100 轮高 Churn 三分区隔离压测（PG 单表 Post-Filter R100 Recall@10 跌至 `78.1%` / 枯竭 `58%` / 膨胀 `6.33×`，DeltaRAG 保持 `97.1%–99.1%` / `0%` 枯竭 / `0%` 幽灵与未来泄漏 / `1.13×` 索引体积）。见 [Exp 6 消融与高 Churn 压测报告](EXP6_ABLATION_AND_CHURN_2026-12-06.md)。 | 生产 MinerU 入口仍委托给 Docling；MinerU 2.7.6 在 ColPali 公开大改版上暴露出标题守卫未拦截的 `1` 处切片漂移，跨页逻辑表格与扫描件仍待验证；FastCDC 中文长句掩码、CSR 并列结果与 Qdrant 懒删除阈值已在 `v0.2.6` 更新，现场阈值可按数据规模和更新频率配置。 |
| 快速响应并降低模型成本 | 同步写入跳过未变化片段嵌入；异步模式已落地事务性持久化队列 `embedding_jobs`（SQLite + PostgreSQL `FOR UPDATE SKIP LOCKED`）、指数退避重试、`PENDING/READY/FAILED` 状态跟踪、启动恢复 worker、世代 CAS 校验与串行化 TOC 向量回填。多库联邦检索 `search_multi` 支持异构模型按唯一嵌入模型去重（1 次查询嵌入/模型）+ 跨空间按 Rank 融合 + 单次全局预算精排。已补齐 `deltarag-setup`、单容器 Lite 启动器、NVIDIA vLLM / Apple `vllm-metal` 部署、上游加密 API Key 池故障转移与 `/usage` 精细用量计量。 | 独立异步文件入口已把解析移到后台，作业记录解析、事务可见和向量就绪三个阶段。固定查询集下不同候选预算对质量、P95 延迟与真实在线账单的取舍曲线待实测补齐。 |
| 原生多模态嵌入、召回与重排 | 核心链路支持文本／视觉候选、BM25、RRF/PoTAS 融合、跨模态重排与扫描页区域 OCR 兜底。全语料配对 Bootstrap 实测已完成（`qwen3-vl-embedding` + `qwen3-vl-rerank`）：**ViDoRe TAT-DQA 全量（277 页 / 1,663 题）**无精排 `55.51%` → 精排 **`72.55%`**（`+17.04%`）；**BEIR SciFact 全量** **`78.41%`**；**BEIR NFCorpus 全量** **`39.94%`**。**Exp 3 真实 PDF 端到端多模态正式评测**（9 份公开 PDF、216 题 × 18 臂，Docling 2.156.0 与 MinerU 2.7.6 原生解析）已闭环：Docling 区域视觉+精排（预算 8）通过全部主门禁（区域引用 Hit@4 **`69.44%`** vs 整页 `3.70%` / `+65.74pp`，页级 Recall@4 **`85.11%`** / `+6.56pp`，页级 nDCG@4 **`74.46%`** / `+5.90pp`，`¥2.53/1k` 查询，P95 `1,855 ms`）；MinerU 区域引用达 `66.20%`（`+62.04pp`），但财务表检出区域偏少致页级下限未过 `−3pp` 保护线。显式降级与就绪状态契约已落地并经 8/8 故障探针验证。 | 纯图片在向量 `PENDING/FAILED` 期仍缺乏可依赖的关键词兜底；本 9 文档规模下分模态保底槽位差值为 `0.00pp`，需在更大规模文本干扰库下再测；MinerU 财务表区域漏检与截图类细粒度 IoU（~42%）及跨页逻辑表仍待专项改进。 |
| 目录树、向量检索与时序版本控制 | 现行与历史检索（`point_in_time`）及 REST/MCP 目录浏览已统一按 `(valid_time, tx_time)` 对齐，显式 `historical_tree_boost` 在 FIPS 203 两版上将章节 Hit@5 从 `26/40` 提至 `27/40`（错误修订命中为 `0`），五版受控长 PDF 三项指标均为 `10/10`。非图谱按需两跳在 523 万段 FullWiki 独立 360 题上以 `654` 次调用追平固定两跳（`720` 次）的 `149` 条完整链；混排弱结构检索已按门槛收口冻结当前稳定基线。前端已上线 `/tree` 视觉图谱、`/diff` 文档切换、`/benchmark` 评测页与 Tiptap 在线编辑器。 | REST、Scoped Tools 和 MCP 已统一支持单篇深钻与全库混合召回。弱结构混排 PDF（当前正文 Recall@5 `4/27`）与人物别名多跳保留为独立后续研究项（需新错误证据后重启）。 |

代码入口见 [增量引擎](../src/deltarag/engine/diff_engine.py)、[PDF 解析](../src/deltarag/parsers/docling_parser.py)、[标题上下文守卫](../src/deltarag/parsers/pdf_heading_context.py)、[检索引擎](../src/deltarag/engine/retrieval.py)、[联邦检索](../src/deltarag/engine/service.py)、[跨后端存储契约](../tests/test_storage_contract.py)、[检索降级回归](../tests/test_retrieval_degradation.py)、[vLLM 适配](../src/deltarag/providers/vllm.py)、[安装工具](../src/deltarag/setup_cli.py)、[企业栈集成测试](../tests/test_docker_enterprise_stack.py) 与 [全量检索基准](../benchmarks/run_full_retrieval.py)。

## 分阶段计划

### 0. 固定语义与可重复基线

- [x] 定义写入状态、增删改、预约生效与双时态查询的验收口径。
- [x] 固定受控 PDF（50–52 页）和真实公开修订对（NIST FIPS 203 草案→终稿），建立三条对照并完成离线回归。
- [x] 分别记录嵌入适配器调用和实际处理条目。首轮暴露的异步回填恢复与限定文档空向量评分已修复。公开修订基准已扩展至 FIPS 203、204、205 草案到终稿（914/914 断言全通），核对全量快照、现行与历史引用和防串版。见[公开修订试验](LIVINGDOCBENCH_NIST_PILOT_2026-12-06.md)。
- [ ] 在线模型用量、跨后端（PostgreSQL + 原生 Docling/MinerU）语义和生产部署延迟预算随阶段 1–2 校验。

交付见 [阶段 0 验收与复跑说明](STAGE0_ACCEPTANCE.md) 和 [首轮基准报告](STAGE0_BASELINE_2026-12-05.md)。

### 1. 做稳一次增量提交

- [x] 补齐异步回填的持久化队列（`embedding_jobs`）、指数退避重试、`PENDING/READY/FAILED` 状态与启动恢复 worker，沿用世代校验防止迟到写入覆盖新版，并支持版本级串行 TOC 向量回填（SQLite & PostgreSQL）。
- [x] 优化大改版跨版本演化对齐（分块 CSR Token 矩阵 + 批量余弦 + 连通分量匈牙利匹配），NIST FIPS 203 对齐阶段提速 **46.6×**（`12,696 ms → 272 ms`）。
- [x] 在 SQLite 与真实 Docker PostgreSQL/ParadeDB 上通过基础增量复用、双时态回溯与异步队列集成测试，并接入 GitHub Actions CI（`.github/workflows/ci.yml`）。
- [x] 补齐预约生效路径的页级跳过。受控 52 页 PDF 的预约修订跳过 51 页，并在生效边界后召回新增证据。
- [x] 固定修订量，在 SQLite 上对照 `0 / 100 / 1,000 / 10,000` 份背景文档：各组增量模式稳定解析 2 页、嵌入 3 项，中位延迟 `76.7–88.9 ms`。见[固定修订实验](STAGE1_UPDATE_SCALE_2026-12-05.md)与[增量与历史导航复测](ROADMAP_REVISION_VALIDATION.md)。
- [x] 用独立的 arXiv 修订对（RAG Survey & ColPali）测量失配页中的精确正文匹配，修复跳页后保留旧上级标题的问题（56/56 检查通过）。见[跨页精确复用试验](LIVINGDOCBENCH_CROSS_PAGE_REUSE_2026-12-06.md)。
- [x] 量化 ColPali 章节回退的开销。复用同一次写入的页面指纹后，PyMuPDF 解析中位数从 `2,972.3 ms` 降至 `2,338.6 ms`（`-21.3%`），切片、目录和引用与直接全量解析一致。见 [PDF 章节回退成本](LIVINGDOCBENCH_PDF_FALLBACK_COST_2026-12-06.md)。
- [x] 完成 **Docling 2.156.0** 与 **MinerU 2.7.6** 真实解析器在 ColPali 20 页修订及 50 页受控修订上的全量 vs 增量 vs 强制回退对照（50 页修订分别提速至 `1.95 s` 与 `4.69 s`）。见 [Docling 和 MinerU 真实解析对照](LIVINGDOCBENCH_REAL_PDF_PARSERS_2026-12-06.md)。
- [x] 在 SQLite 与 PostgreSQL 上补全重复提交、并发改删顺序与进程强杀重启的语义回归。两后端通过同一套契约检查，企业栈 CI 已通过。见 [DR-RM-01](https://github.com/DeltaRAG-Studio/DeltaRAG/pull/8)。
- [ ] 将原生 MinerU 2.7.6 接入生产解析入口，补齐复杂 PDF 跨页逻辑表格、扫描件与神经版面模型切片漂移校验（当前标题守卫未拦截 MinerU 在 ColPali 上的 1 处漂移）。
- [x] 将异步文件解析移到持久化 `ingest_jobs` worker，单独统计事务可见与向量就绪的 P50 / P95、重解析页数、实际嵌入条目数与暂未就绪时长。SQLite 已验证关键词先可见、向量后就绪、进程强杀后恢复及 50 页 PDF 局部修订跳过 48 页。
- [x] 用千／万级背景语料与并发负载，在真实 PostgreSQL 上测固定修订延迟与并发读写吞吐（`0 → 10,000` 背景文档页级增量 P50 稳定 `243.8–257.7 ms`，10K 并发读写 `4.86 ops/s`、`0` 错误/`0` 幽灵）。见 [Exp 6 消融与高 Churn 压测报告](EXP6_ABLATION_AND_CHURN_2026-12-06.md)。

- [x] Exp 2 新增真实写进程 SIGKILL 计时，SQLite 与 PostgreSQL 双后端各九轮三类检查点。SQLite 八路客户端 READY P50 `2.076 s`、P95 `2.282 s`，759 个已确认背景版本均可读，强杀后需暂停负载再恢复；PostgreSQL 18.7 在同一租约下 P50 `2.103 s`、P95 `2.300 s`，623 个已确认背景版本均可读，八个客户端在恢复窗口内**持续读写不停机**。两后端均 0 重复谱系、0 幽灵召回、0 未来泄漏。见 [Exp 2 故障恢复](EXP2_PG_FAULT_RECOVERY_2026-12-09.md)。

异步上传使用 `POST /api/v1/collections/{name}/documents/upsert-file-async`，返回 202 和作业回执。`GET /api/v1/collections/{name}/ingest-jobs` 返回列表与集合级统计，`GET /api/v1/collections/{name}/ingest-jobs/{job_id}` 返回单条回执。原件存于 CAS 旁的私有暂存目录，成功提交或处理失败后清理，异常退出遗留的文件达到 24 小时且作业已离开队列后由 worker 回收。多个 PostgreSQL worker 共享暂存卷，正常运行时通过数据库租约续期，超期作业由启动和周期巡检恢复。

`committed_at` 与文档修订同一事务落库，`vector_ready_at` 记录切片和 TOC 回填全部完成的时点。新修订无待嵌入项目且全部向量就绪时，这两个时点相同。`embedded_items` 计入成功回填的实际模型输入，包括 TOC 锚点。两套后端契约回归已接入企业栈 CI。

另见 [DR-RM-02 同步解析上传基线](INGEST_LATENCY_DR_RM_02.md)：在 SQLite 与 PostgreSQL 上使用 `upsert-file`（不启用实验室异步入库），分别对照同步与后台嵌入时的 HTTP 返回、词法可检索及切片向量就绪。该基线不测量 `upsert-file-async` 的作业路径。

本机使用 SQLite、PyMuPDF 与 384 维 mock 嵌入，经 ASGI 调用实际 REST 上传接口。五轮各自使用独立存储，每轮提交同一份 50 页文档的 v1 和 v2。v1 每轮重解析 50 页、跳过 0 页，v2 每轮重解析 2 页、跳过 48 页。`enqueued_return_ms` 从发送 multipart 请求计到收到 202，其余延迟取持久化回执。复跑见 [异步入库基准脚本](../benchmarks/run_async_ingest.py)。

| 延迟指标（ms） | v1 P50 | v1 P95 | v2 P50 | v2 P95 |
| --- | ---: | ---: | ---: | ---: |
| `enqueued_return_ms` | 48.51 | 73.65 | 2.45 | 2.54 |
| `parse_ms` | 112.20 | 126.42 | 52.95 | 53.26 |
| `commit_visible_ms` | 126.45 | 140.77 | 62.40 | 62.70 |
| `vector_ready_ms` | 214.02 | 227.51 | 85.32 | 85.63 |
| `not_ready_duration_ms` | 86.83 | 88.38 | 22.95 | 23.00 |

```bash
uv run python benchmarks/run_async_ingest.py --repeat 5 --output benchmarks/runs/async-ingest-2026-12-07.json
```

通过条件为正确性用例在双后端全部通过，复杂 PDF + 大规模背景语料下的增量收益相对全量基线可稳定复现。

### 2. 证明多模态检索的质量与成本

- [x] 多库联邦查询（`search_multi`）改为两阶段并支持异构模型：同模型规格下每次查询仅做 1 次查询嵌入，异构空间按 Rank 融合后执行 1 次全局预算受控跨模态精排（已覆盖回归测试）。
- [x] 补齐本地自托管与多厂商部署链路（`deltarag-setup`、Docker Compose `vllm` GPU Profile、`chat-embeddings` 协议适配、多厂商模型池与模型大全）。
- [x] 明确视觉模型超时、无视觉能力或纯图切片处于 `PENDING/FAILED` 状态时的降级行为与接口返回标识。`SearchResponse` 新增 `result_status`、`vector_readiness`、`channels`、`degradations` 与 `chunk_counts`，MCP 工具输出 `retrieval_health`；`degraded_empty` 与 `not_ready` 作为重试信号，与真正的无命中区分。见[检索降级与就绪状态](RETRIEVAL_DEGRADATION_2026-12-06.md)。
- [x] 提供可复跑的检索基准页面（`/benchmark`）：按 BEIR 协议计算 nDCG@10 / MRR@10 / Recall@5,10 与 P50/P95，逐题保留召回通道、降级事件与排序来源；内置离线样例，公开数据集仅在下载到本地且为全量运行时才给出与公开基线的对比。见[用量、基准、工具 API 与一键部署](USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)。
- [x] 在同一 ViDoRe TAT-DQA 测试集（277 页、1,663 题）上对照相同候选池的精排开关，nDCG@5 从 `55.51%` 提高到 `72.55%`。BEIR SciFact（5,183 篇、`78.41%`）／NFCorpus（3,633 篇、`39.94%`）已完成全语料 BM25、Dense、RRF、PoTAS 和精排对照。发布记录保存逐题排名、标注、延迟和配对 95% 置信区间，TAT-DQA 以标注页为重采样单位。见[全量检索报告](../benchmarks/BENCHMARK_REPORT.md)与[逐题归档](../benchmarks/evidence/full-retrieval-2026-12-06/)。
- [x] 在 ColPali v2 的同一真实 PDF 页窗用 Docling 2.156.0 和 MinerU 2.7.6 原生解析，联通 DashScope 文本搜图、图搜图、图文联合及视觉精排。两次均检索到可定位的视觉切片，入库生成模型 Token 为 0。含开发集扫描的联通用量保守上界为 ¥0.3254508。见[联通与冻结检查](MULTIMODAL_E2E_PILOT_2026-12-06.md)。
- [x] 用真实视觉模型（DashScope `qwen3-vl-*`）在 **Docling 2.156.0** 与 **MinerU 2.7.6** 上跑通 9 份公开 PDF、216 题 × 18 臂的真实 PDF 解析入库、文本搜图、图搜图、图文联合查询与跨模态重排端到端正式评测（18/18 独立盲审通过，入库 0 LLM Token，8/8 故障与时态探针通过）。见[Exp 3 正式评测报告](MULTIMODAL_E2E_FORMAL_2026-12-06.md)。
- [x] 完成整页视觉 vs 区域视觉、纯文本 vs 分模态召回、精排开 vs 关对照（财务表格、架构流程图、含文字截图分域报告 Recall@4、nDCG@4、IoU≥0.5 区域引用命中、独立 P50/P95 延迟与逐请求估算费用）：Docling 区域+精排（预算 8）通过全部主门禁（区域引用 `+65.74pp`、页级 nDCG@4 `+5.90pp`）；MinerU 财务表区域检出偏少（135 vs 172）导致页级下限未过保护线，已如实归因。
- [x] 在固定 216 题查询集上扫描候选预算 `n = 4 / 8 / 12 / 20` 并输出 Pareto 前沿图（`pareto.pdf`），验证 **`n = 8`** 为质量/延迟/费用最优甜点（Docling `¥2.53/1k`、P95 `1,855 ms`，扩到 `n = 20` 费用增至 `2.28×` 且无质量增益）。总估算费用 ¥14.94（未对账账户实际月结账单）。
- [x] 补齐 `0 / 2,000 / 10,000 / 25,000` 真实 BEIR 文本背景稀释下的分模态保底与融合消融（视觉占比稀释至 `0.66%` / `151.4:1`）：证明 Naive RRF 强依赖 `reserve=1`（`+5.09pp ~ +8.80pp`，95% CI 严格 `> 0`），而 PoTAS 分模校准已独立消除跨模态压制（领先 RRF `+13.89pp ~ +20.37pp`，`reserve=1` 差值 `0.00pp`）。见 [Exp 6 消融与高 Churn 压测报告](EXP6_ABLATION_AND_CHURN_2026-12-06.md)。
- [ ] 在本地 NVIDIA vLLM 视觉模型上复现 Exp 3 端到端矩阵，并完成账户月结账单人工核验。

通过条件为真实 PDF 链路能稳定检索视觉证据，能够量化各模块的质量收益与模型成本，并清晰暴露降级状态。

### 3. 证明目录与历史检索的联合价值

本轮算法取舍和验收停止条件见 [DeltaRAG 检索方案与验收决策](RAG_SOLUTION_DECISION.md)。

- [x] 前端交互入口已就位：跨库/多文件检索范围选择器（AI 对话 `SearchScopeModal`）、`/tree` 目录视觉图谱、`/diff` 跨版本对比切换与 Tiptap 在线文档编辑。
- [x] 修复 PyMuPDF 双栏页的阅读顺序和增量页复用，使用 ACL 论文和两版 NIST FIPS 203 回归阅读顺序及标题识别。见[公开数据复测](PUBLIC_DATA_RETRIEVAL_AUDIT_2026-12-05.md#双栏修复后的同批复测)。
- [x] 在冻结的 12,649 段 HotpotQA 共享语料上完成首轮非图谱对照，按需追查和规则改写将完整证据链从 83/120 提高到 85/120，继续以单跳为默认。
- [x] 在五份公开 PDF 上验证无标题表单区域的行定位与表单后双栏说明的阅读顺序。40 题章节或行号定位从 12 提高到 39，修复 SS-4 回退后正文 Recall@5 恢复至 28/40；新增八份无表单控件的 QASPER 混排论文，章节定位 18/27、正文 Recall@5 为 4/27。见[公开检索对照](PUBLIC_RETRIEVAL_FOLLOWUP_2026-12-06.md)。
- [x] 非图谱式多跳完成 5,233,329 段 FullWiki 整库证据链、联合重排、停止门槛校准与结构化证据复测：默认单跳，按需两跳在新 360 道独立开发题上以 654 次调用找齐 149 条完整链（固定两跳为 720 次调用）。见[FullWiki 核验](FULLWIKI_BRIDGE_RELEASE_CHECK.md)。
- [x] 历史查询与 REST、MCP 目录浏览共用有效时间和事务时间。SQLite 与 PostgreSQL 回归覆盖追溯修订的前后视角及修订区间右边界；区间切割生成的新片段 ID 按来源版本目录重新解析章节引用。
- [x] 在 FIPS 203 草案与终稿上完成历史目录加权开关对照。40 个问题与快照组合的章节 Hit@5 从 26/40 提升到 27/40（MRR `0.480 → 0.514`），错误修订版文本命中均为 0。历史目录加权保留为显式选项。见[历史目录加权对照](HISTORICAL_TOC_EVALUATION.md)。
- [x] 建立带章节、页码和证据片段标注的五版长 PDF 基准，覆盖章节重命名、搬迁、预约生效与历史修订，三项 Hit@5 均为 `10/10`。见[增量与历史导航复测](ROADMAP_REVISION_VALIDATION.md)。
- [ ] **已按收口决策冻结基线（后续研究项）**：扩大弱结构混排解析基准，覆盖双栏跨页、窄侧栏、混排和无显式标题文档，并待新错误证据后重启专项优化。见[收口验收](WEAK_RETRIEVAL_CLOSEOUT_2026-12-06.md)。
- [x] 在 12 篇公开 QASPER PDF、36 道既有冻结题上对照 PyMuPDF 与 Docling 2.156.0 的解析和检索阶段。两组入索引均保留 36/36 锚点，差距主要见于排序前候选池。在同一 mock 嵌入配置下，Docling 前五短锚点命中由 3/36 增至 9/36，首位由 1/36 降至 0/36。下一步用原 MiniLM 配置和新增公开留出文档复核。见[配对诊断与逐题结果](QASPER_HOLDOUT_PARSER_STAGES_2026-12-08.md)。
- [x] 固定已知文档范围、PyMuPDF 和 Mock 嵌入，对照候选窗口 8 与 20。短锚点进入窗口由 6/36 增至 20/36，无重排时实际前五均为 3/36。真实 MiniLM 补测中，重排前五由 12/36 增至 18/36，本地 P50 从 370.4 ms 增至 578.3 ms，默认仍为 8。见[候选预算对照及逐题证据](QASPER_HOLDOUT_CANDIDATE_BUDGET_2026-12-08.md)。
- [x] 采集四组官方多版本 PDF，验证原始字节和物理页数，单独记录 NIST 数字身份指南的撤回、通知和发布精度。见[LivingDocBench 采集与评测流程](LIVINGDOCBENCH_INTAKE_2026-12-08.md)。
- [x] 在 ICH Q9(R1) 勘误版本对验证增量更新、全量解析加缓存和全量重建。三种策略的双时态索引一致，正文页码移动与新增勘误通过回归。该候选用于覆盖同文分页漂移，保持正式评分集独立。见 [ICH 勘误结果](LIVINGDOCBENCH_INTAKE_2026-12-08.md#ich-勘误的增量入库与双时态检索)。
- [x] 完成 **Exp 7 工业级长文档全量扩展（4 组官方 PDF、2,551 物理页、60,311 切片）与零 LLM 演化感知 Merkle 目录差分**：在 `NIST SP 800-53`（`12,340 × 13,151` 未匹配切片）上定位并消除 1–3 词短表头引发的 `373 万` 条 Stage A 虚假候选扇出与 Python CSR 扫描瓶颈（向量化 NumPy + 最小父占比守卫 + 512 行分块 BLAS 余弦，实测对齐由 >240 s 降至 `5.85–7.63 s`）；4 组 2,551 页三臂逐块 100% 一致、双时态安全不变量 `22/22` 全通（零幽灵/零未来泄漏/零事务串版），并在 696 页 `RISC-V ISA` 上印证 Proposition 3（版面跳页 `0.0%`、精确块复用 `34.01%`、复用引文漂移 `99.98%`、嵌入降幅 `27.67%`）；上线零 LLM 演化感知 `diff_toc_trees` + 分页重排守卫 + 校准排序，将 Exp 5 `cross_version_diff` Macro F1 从 `14.28%` 提至 `35.71%`（2.50×，仅演化命中 `5/7`，0 LLM Token），并在 2,551 页留出集上将 `renamed` 检出从 `12` 提至 `913`（76.1×）、消除 `56.26%` 虚假增删（`RISC-V` `−76.21%`）、`ICH Q9(R1)` 假 `modified` 降 `40%`、`7/7` 零误报。见 [Exp 7 实验报告](EXP7_SCALE_AND_EVOLUTION_TREE_DIFF_2026-12-08.md)。
- [x] 统一单篇目录深钻与全库混合召回。REST `POST /api/v1/collections/{name}/retrieve`、Scoped Tools `POST /api/v1/tools/routed-search` 和 MCP `routed_search` 支持四种模式、同一双时态快照、跨库 ID 校验与独立检索健康信息。
- [x] 完成 **Exp 5 真实长文档修订集上与 PageIndex（无向量 LLM 树推理）及 Flat Hybrid RAG 正面同跑**（5 对公开 PDF / 441 页 / 72 题 × 6 路臂 + `N = 1 → 50` 多文档规模扩展，10,000 次配对 Bootstrap）：DeltaRAG `deltarag_toc_hybrid` 较无树基线显著提升 MRR@5 **`+3.67pp [+0.26, +7.54]`**（历史 PIT 首位章节命中 `33.3% → 58.3%`），全程 **0 LLM Token**、`0.0%` 幽灵召回（混版 PageIndex 幽灵 `20.0%` / 串版 `8.3%`），查询费用在 5 篇库便宜 **26.1×**、在 50 篇库便宜 **93.9×**（`¥0.56` vs `¥52.34 / 1k` 题）；同时诚实记录 PageIndex 在小规模纯目录推理上的精度优势（`93.85%` Section Hit@5）及 DeltaRAG `blended` 优于纯 `auto` 深钻回退、结构化 `tree_diff` 查询路由待接入的改进方向。见 [Exp 5 评测报告](EXP5_TREE_VS_PAGEINDEX_2026-12-07.md)。
- [x] 用官方 **LightRAG 1.5.8** 在同一 5 对 / 441 页上走 v1 → 官方删除 → v2。成功路径入库 LLM 目录价 **¥13.06**（660 次），删除 **¥0.20**；FIPS 205 关系向量一次 HTTP 500 后重跑，已花费的 **¥1.98** 另计。删除后 10 个 v1 锚点在答案和检索上下文中均为 0。双时态 12 题与差分 7 题记为不适用，不打 0 分。LLM 总账 **¥18.28** 完整；恢复进程的嵌入 **¥1.60** 不含第一次进程，合计 ¥21.84 因此低于实际花费。见 [LightRAG 改版成本](EXP_BASELINES_LIGHTRAG_2026-12-09.md)。
- [x] 用官方 **PageIndex 0.8.8** 本地模式索引同一 10 份 PDF 并回答冻结的 72 题。两版索引 LLM 目录价 **¥1.37**（348 次，192 秒）。60 道主问 **¥4.23**，10 道混版加问 **¥0.91**，进程总账 **¥6.50**。只给 v2 时冻结 v1 锚点 **0/10**，两版同时可见时 **2/10**。单文档、多文档和 v2 幽灵题的页引用命中 **49/53**；官方大纲标题上的节命中是 **22/53**，与 Exp 5 自写适配器的 Section Hit@5 不是同一指标。双时态 12 题记为不适用。见 [官方 PageIndex](EXP_BASELINES_PAGEINDEX_2026-12-09.md)。
- [x] LivingDocBench v2 SEC 五对 10-K / 10-K/A 已完成双时态实测。按财报日和 EDGAR 接受时刻回查，5/5 看见原值、0/5 提前看见修正值，修正后 5/5 可见且 0 个失效 v1 块留在当前视图。三臂切片签名一致，入库生成 token 为 0。`formal_truth: false`，双人盲标待补。见 [SEC 重述批次](LIVINGDOCBENCH_V2_SEC_2026-12-09.md)。
- [x] Exp 8B 整棵书签骨架终排在 65 道非差分题上将 Section Hit@5 从 `56.92%` 提到 `89.23%`，Page Recall@5 为 `72.31%`，差分为 `5/7`。单文档 `N=1` 修复弃权，10/10 有引用。与 PageIndex 的章节配对差 −4.62 pp，95% CI [−12.31, +3.08]。见 [Exp 8B](EXP8B_HYBRID_V2_2026-12-09.md)。
- [x] RAGFlow 1.0 核查公开增量重分块与内容哈希路径。材料未给出等价的文档双时态查询契约，本轮采用文献对照。见 [RAGFlow 增量边界](EXP_BASELINES_RAGFLOW_INCREMENTAL_2026-12-09.md)。
- [x] 在同批五对 SEC 摘录上实跑 Graphiti OSS 0.29.2 + Kuzu 0.11.3，十次写入 196 请求，61,860 生成 token，公开牌价估算 ¥0.1598246。目标原值与修正值的事实边覆盖均为 0/5，因此无法判定时态正确性，`account_invoice_verified: false`。见 [Graphiti 基线](EXP_BASELINES_GRAPHITI_2026-12-09.md)。
- [x] 在本地 MPS 上实跑官方 **ColQwen2 v1.0**（`colpali-engine 0.3.18`）对 Exp 3 冻结的 180 页 / 216 题做页级 MaxSim 检索。整库索引 `409.2 s`、`148.0 KB/页`，页级 Recall@4 总体 `81.10%`、nDCG@5 `67.70%`；文本搜图与图搜图分别高出 DeltaRAG 页臂 `12.5` 与 `16.0` pp，图文联合 RRF 低 `4.1` pp。同一协议续跑 **ViDoRe TAT-DQA 全量**（277 页 / 1,663 题）：索引 `879.3 s`、`192.7 KB/页`，Recall@4 `88.3%`、nDCG@5 `80.6%`，高出 DeltaRAG 精排臂 `10.0` 与 `8.0` pp，说明密集财报页上页级多向量仍是单向量页嵌入的上限参照。显式 eager 注意力在 MPS + FP16 下产出全 NaN，已改为 sdpa 并加入编码有限性校验。见 [ColQwen2 基线](EXP_BASELINES_COLPALI_2026-12-09.md)。
- [x] 把 Exp 7A 的复用/漂移单一数字拆成逐族成本账：漂移率接近二值（三族重编号文档 `99.98%–100%`，保持原页码的勘误 `26.55%`），`96.44%` 的加权均值由 696 页手册贡献了 `82.09%` 的复用块；重定位 2,551 页共 `14.0 s`，而重读旧版 `+24.7 s`，Mock 嵌入下嵌入节省在墙钟上为 `−2.7 s`。由此得到解耦的成本表达式 `saved_items × c_embed − (relocate + Δparse)` 与 `3.3×–54.9×` 的打平倍数区间，把内容-引文解耦与成本边界接成同一条线。见 [Exp 9 内容与引文解耦实验](EXP9_CONTENT_CITATION_DECOUPLING_2026-12-12.md)。

- [x] 完成 Exp 9 术语依赖失效的离线机制验证。ICH 与 NIST 两个公开修订家族的五个场景中，定义指纹加完整术语匹配命中 8/10 个标注复用依赖块，正文对照为 0/10。13 次依赖元数据更新无需新增正文嵌入输入，其中 5 次是编辑性改写误报。见[术语依赖失效报告](EXP9_TERM_DEPENDENCIES_2026-12-12.md)。
- [x] 在上一轮未使用的 NIST SP 800-53 修订对上对照验证双版明示缩写。四个发布版场景的复用依赖命中由 6/7 提升到 7/7，新增命中 1 个且未增加误报。两处编辑性改写误报仍存在。见[术语留出对照](EXP9_TERM_HOLDOUT_2026-12-12.md)。
- [x] 完成 Exp 9 查询分路收口。真实 bge-m3 在 11 篇 QASPER PDF、33 题上将命中由 12/33 提高到 18/33（配对 95% CI [+6.06, +30.30] pp）。只按人工题型强制路由仍为 12/33。见[查询分路收口](EXP9_INTENT_CLOSEOUT_2026-12-12.md)。
- [ ] 在更多独立留出修订上验证显式引用、普通同义表达和编辑性改写边界，并在进入生产索引前验证依赖信息按历史快照绑定。

- [x] Exp 10 按独立 AI 盲评研究口径结项。39 个家族、183 题分开报告快照检索与定点结构比较。两家模型各三次重建，精确周期查找均命中 143/143，缺记录 19/19 正确留空。目录加权收益随模型变化。见[结项报告与逐题证据](EXP10_CLOSEOUT.md)。
- [ ] 独立开展人工验证、新自然语言留出集和生产性能验收。AI 试验不计入人工标注。

通过条件为现行和历史模式的目录、片段、引用版本严格一致，并能量化目录树相对无树基线的独立收益。

### 4. 企业级多租户与生产加固（独立主线）

- [x] 完成服务端物理租户归属（`collections.tenant_id`、`chat_conversations.(tenant_id, owner_user_id)`）与多对多 `blob_acl` 鉴权（SQLite & PostgreSQL），封堵跨库 `lineage_id` IDOR、MCP 工具越权放宽、`blobs/*` 未授权访问与路径穿越风险。
- [x] 上线 `platform / workspace / personal` 三级作用域设置与 `If-Match` 乐观并发写（[设置 RBAC 设计](SETTINGS_RBAC_DESIGN.md)）、多厂商模型池与模型大全（[模型池设计](MODEL_POOL_AND_CATALOG_2026-12-06.md)）、上游加密 API Key 池轮换/故障转移及按用途路由模型。
- [x] 加固公网与企业认证安全边界：公网首装 Bootstrap Token、MCP stdio 白名单（PR #5）、OAuth / SMTP 邮箱验证 / WebAuthn Passkeys，以及用户级 IM 通道集成（Telegram / Feishu / QQ / WeChat iLink 绑定知识库）。
- [x] 提供工作区级 API Key 与工具级作用域（REST 与 MCP 能力对齐，密钥永不继承管理员权限）、Token 用量审计 `/usage`、可恢复 Qdrant 活跃向量投影（`qdrant_projection.py`）、单容器 Lite 部署脚本与 SQLite → PostgreSQL 平滑迁移工具（`scripts/migrate_lite.py` + `docker-compose.transition.yml`）。
- [x] [外部 MCP 只读查询](MCP_READONLY_QUERY.md)通过实际 HTTP 客户端验证现行与历史引用、工作区隔离和密钥吊销（SQLite & PostgreSQL）。
- [x] 支持知识库互操作：OKF v0.3 bundle 导入/导出、NLWeb `/ask` 形状、OpenAI vector store 检索形状，并用能力清单暴露给外部平台。见[知识库互操作协议调研与适配](KNOWLEDGE_BASE_INTEROP_2026-12-06.md)。
- [x] 上线 CI/CD（`ci.yml` 含实时 Docker PostgreSQL/Redis/Qdrant/RustFS 集成测试 + `release.yml`）、GitHub Releases 自动检查与首次注册交互导览。
- [x] **在线演示模式（Lite + Mock 公网体验站）**：基于现有 `mock` 模型与单容器 Lite 模式扩展 `DELTARAG_DEMO_MODE=true` 沙箱开关——启动自动预置多版本示例库（50 页 PDF 五版演进、SLA/隐私条款、财报图表、预约生效指引与内置评测报告），登录页提供「一键进入在线体验」直入只读 `Viewer` 并附带限流与大小上限，锁定全局模型配置/外部 `stdio` MCP/`web_fetch`/自由注册并保持零上游 API 费用，配套 `docker-compose.demo.yml`、Caddy/Nginx 限流反代与 `scripts/demo_reset.sh` 定时快照重置脚本。见[线上演示模式说明](ONLINE_DEMO_MODE.md)。
- [x] 实现 PostgreSQL **Row-Level Security (RLS)** 物理行级租户隔离与连接池租户上下文绑定。19 张表已接入可选策略，真实引擎验收用例已加入企业栈 CI。见 [PostgreSQL RLS 设计与验证](POSTGRES_RLS_DESIGN.md)。
- [x] 完成真实 PostgreSQL（`pgvector` HNSW）与 Qdrant（HNSW）100 轮高 Churn 三分区压测（验证 PG 物理隔离 + Churn-Aware `REINDEX` 消除 `58%` 候选枯竭与 `6.33×` 索引膨胀，同时暴露 Qdrant 懒删除墓碑需显式压缩阈值）。见 [Exp 6 消融与高 Churn 压测报告](EXP6_ABLATION_AND_CHURN_2026-12-06.md)。
- [x] 在 `v0.2.6` 接入 Qdrant Churn-Aware 懒删除段压缩阈值。集合创建和配置校准应用 `qdrant_deleted_threshold`（默认 0.1）及 `qdrant_vacuum_min_vector_number`（默认 256），由 Qdrant optimizer 按阈值压缩。见 [v0.2.6 更新记录](../CHANGELOG.md)。
- [x] 接入 GitHub 文档、Google Drive、SharePoint、OneDrive、Notion、飞书/Lark 和 Confluence Cloud 的只读导入与定期同步，按平台、工作区和个人授权。见 [v0.3.0 RC 更新记录](../CHANGELOG.md)。
- [x] RC 用 GitHub 实际来源验收首次导入、轮询修订和拒绝访问后停用同步。核验 Full 的 PostgreSQL、官方 Docling Serve、双时态页码、进程强杀恢复。见 [RC 验收记录](RC_PRODUCTION_ACCEPTANCE_2026-12-08.md)。
- [ ] 其他连接器的实际账户联调，以及 S3 和外部资源 Webhook，保留为后续项。

### 5. 官方 Python Package（v0.4.0 前）

研究里程碑仍按可检验结论推进。产品面不再完全冻结：到 **v0.4.0** 为止，新增这一条产品主线。本地与远程命令已在 v0.3.6 和 v0.3.7 交付。v0.3.8 交付完整 Git 导入、相同文本不升版、提交未确认时退出码 7、目录外符号链接拒绝，以及 doctor 的配置、备份和凭据检查。Windows 凭据与路径仍未验证。

功能设计：[Python Package 功能设计](design/deltarag-python-package.md)。原则是 One Engine, One Package, Local or Remote. 复用现有 `DeltaRAGService`，不另写一套 RAG 引擎。

- [x] 在 v0.4.0 前让 `pip install deltarag` 成为 PyPI 上的官方安装方式。v0.3.6 已发布。v0.3.7 的文件名曾被删除，PyPI 不能再次接收这个版本号。v0.3.8 用新的文件名发布 CLI 与服务的同一个包。
- [x] 本地模式：目录同步、版本化检索、本地 Studio、本地 MCP，不要求账号、Git 或 Docker。
- [x] 远程模式：浏览器授权码登录自托管或官方实例，CLI 管理远程知识库；登录不改变本地默认目标。`login --device` 在 v0.3.7 提供。
- [x] 科研入口：`deltarag eval` 在进程内调用同一引擎，并分开记录本地与远程版本。评估目录不能是用户的 DeltaRAG 主目录。

该包之外的新产品面仍不打开：新连接器、设计文档以外的认证方式、更多部署目标，以及无法对应到上面研究里程碑的检索功能。

## 发布边界与当前验证

- **自动化测试**：`uv run ruff check src tests benchmarks` 通过，`uv run pytest -q --ignore=tests/test_docker_enterprise_stack.py` 为 **251 项通过、18 项跳过、0 项失败**，`git diff --check` 通过。本轮新增 5 项 RLS 离线用例，既有 SQLite 双时态路由、REST / Scoped Tools / MCP、异步解析、租约恢复及实际 PDF 测试全部通过。当前环境拒绝访问 Docker 套接字和 PostgreSQL 端口，真实 RLS 与其余在线契约由企业栈 CI 执行。Stage-0 历史验证包括三组 NIST 公开修订的 **914 项断言**和 arXiv 跨页精确复用的 **56 项检查**。
- **多租户安全状态**：服务端物理租户列、`blob_acl`、三级作用域设置、Bootstrap Token 与工作区级作用域密钥均已闭环并通过安全回归，PostgreSQL 另提供可选的数据库行级隔离，生产启用时通过 `rls_enforced` 自检有效角色并运行真实引擎验收。
- **尚未覆盖的实测边界**：生产级原生 MinerU 接入与跨页逻辑表格/扫描件漂移校验、本地 vLLM 视觉端到端复现。本机的 PostgreSQL RLS 验证止于连接阶段，真实引擎验收待企业栈 CI。
