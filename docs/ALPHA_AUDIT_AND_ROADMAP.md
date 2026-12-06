# DeltaRAG 愿景、引擎审计与路线图

评审基线已更新至 `2da7bb1`（原首轮审计基线 `bc5539c`，更新日期 2026-12-05）。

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
| 增删改无需重构整个知识库 | 按文档谱系计算增量，模型感知的嵌入缓存、页级预过滤、片段移动复用、归档与清除路径齐备；跨版本演化对齐已重构为分块 `int32` SciPy CSR + 单次 BLAS 批量余弦 + 连通分量匈牙利匹配（NIST FIPS 203 草案→终稿对齐 `12,696 ms → 272 ms`，提速 **46.6×**，总墙钟 `14.95 s → 2.63 s`）。SQLite 与真实 Docker PostgreSQL/ParadeDB 均已跑通增量复用与双时态回归。 | SQLite 单文档固定修订已覆盖 0、1,000、10,000 份背景文档。PyMuPDF 已验证预约版本跳页，Docling/MinerU 完整版面管线和 PostgreSQL 并发改删与故障重启仍待压测。 |
| 快速响应并降低模型成本 | 同步写入跳过未变化片段嵌入；异步模式已落地事务性持久化队列 `embedding_jobs`（SQLite + PostgreSQL `FOR UPDATE SKIP LOCKED`）、指数退避重试、`PENDING/READY/FAILED` 状态跟踪、启动恢复 worker、世代 CAS 校验与版本级 TOC 回填；Stage-0 故障恢复探针与 `--strict` 已 **100% 通过**。多库联邦检索 `search_multi` 已升级为两阶段（单次查询嵌入 + 单次全局预算受控精排）。已补齐 `deltarag-setup` 与 NVIDIA vLLM / Apple `vllm-metal` 部署链路。 | 异步模式仍在提交前执行同步文件解析，长 PDF 首次解析耗时仍计入提交延迟。真实在线模型（DashScope / vLLM）的端到端延迟预算、HTTP 请求数与账单用量尚待实测采集。 |
| 原生多模态嵌入、召回与重排 | 核心链路支持文本／视觉候选、BM25、RRF/PoTAS 融合及跨模态重排；已修复 `lineage_ids` 限定检索中对无向量/`PENDING` 片段误赋 `vector_score = 0.0` 的评分失真。ViDoRe TAT-DQA 自测 nDCG@5：全量 277 页、1,663 条查询、无精排为 `55.51%`；50 页、50 条查询、开启精排的子集为 `89.52%`。 | ViDoRe 实验仍绕过真实 PDF 解析器，缺少真实 PDF 入库后的图搜图、图文组合查询、整页 vs 区域裁剪、跨页表与数字微变消融基准。纯图片在向量 `PENDING/FAILED` 期缺乏可依赖的关键词兜底。超时、无视觉能力与未就绪的统一降级口径已落地（`result_status` / `vector_readiness` / `degradations`）。 |
| 目录树、向量检索与时序版本控制 | 现行查询已有目录补召回与软加权，支持目录对比、双时态（Valid × Tx）查询与历史原文页码保留；前端已上线 `/tree` 50/50 视觉图谱、`/diff` 快速文档切换与 AI 对话多库/单文件限定检索。 | 历史目录与检索已按同一 `(valid_time, tx_time)` 对齐，目录加权支持显式启用。受控长 PDF 与 FIPS 203 两版已有章节级对照，其他语料上的稳定增益仍待验证。 |

代码入口见 [增量引擎](../src/deltarag/engine/diff_engine.py)、[PDF 解析](../src/deltarag/parsers/docling_parser.py)、[检索引擎](../src/deltarag/engine/retrieval.py)、[联邦检索](../src/deltarag/engine/service.py)、[vLLM 适配](../src/deltarag/providers/vllm.py)、[安装工具](../src/deltarag/setup_cli.py)、[核心不变量回归](../tests/test_algorithm_invariants.py)、[阶段 1 加固回归](../tests/test_stage1_hardening_and_algorithms.py)、[企业栈集成测试](../tests/test_docker_enterprise_stack.py) 与 [Stage-0 基准脚本](../benchmarks/run_stage0.py)。

## 分阶段计划

### 0. 固定语义与可重复基线

- [x] 定义写入状态、增删改、预约生效与双时态查询的验收口径。
- [x] 固定受控 PDF（50–52 页）和真实公开修订对（NIST FIPS 203 草案→终稿），建立三条对照并完成离线回归。
- [x] 分别记录嵌入适配器调用和实际处理条目；首轮暴露的两项故障探针（异步回填恢复、限定文档空向量评分）已全部修复，`benchmarks/run_stage0.py --strict` 现已全绿通过（离线受控 `150/150`，含公开语料 `166/166`）。
- [ ] 在线模型用量、跨后端（PostgreSQL + Docling/MinerU）语义和生产部署延迟预算随阶段 1–2 校验。

交付见 [阶段 0 验收与复跑说明](STAGE0_ACCEPTANCE.md) 和 [首轮基准报告](STAGE0_BASELINE_2026-12-05.md)。

### 1. 做稳一次增量提交

- [x] 补齐异步回填的持久化队列（`embedding_jobs`）、指数退避重试、`PENDING/READY/FAILED` 状态与启动恢复 worker，沿用世代校验防止迟到写入覆盖新版，并支持版本级 TOC 向量回填（SQLite & PostgreSQL）。
- [x] 优化大改版跨版本演化对齐（分块 CSR Token 矩阵 + 批量余弦 + 连通分量匈牙利匹配），NIST FIPS 203 对齐阶段提速 **46.6×**（`12,696 ms → 272 ms`）。
- [x] 在 SQLite 与真实 Docker PostgreSQL/ParadeDB 上通过基础增量复用、双时态回溯与异步队列集成测试，并接入 GitHub Actions CI（`.github/workflows/ci.yml`）。
- [ ] 扩展真实复杂 PDF（Docling / MinerU 完整解析）对照：覆盖 50–100 页级插页、段落跨页、跨页逻辑表格、图表单数字变化和旧内容删除，并与全量解析做人工标注差分核对。
- [ ] 解耦异步写入前的同步解析路径，单独统计事务可见与向量就绪的 P50 / P95、重解析页数、实际嵌入条目数与暂未就绪时长。
- [x] 补齐预约生效路径的页级跳过。受控 52 页 PDF 的预约修订跳过 51 页，并在生效边界后召回新增证据。
- [x] 固定修订量，在 SQLite 上对照 0、1,000、10,000 份背景文档。三组增量模式都解析 2 页、嵌入 3 项。见[增量与历史导航复测](ROADMAP_REVISION_VALIDATION.md)。
- [ ] 在 SQLite 与 PostgreSQL 上补全重复提交、并发改删、进程强杀重启的等价压测。

首组 SQLite 对照已覆盖 0、100、1,000 份同库背景文档，见 [固定修订实验](STAGE1_UPDATE_SCALE_2026-12-05.md)。

通过条件为正确性用例在双后端全部通过，复杂 PDF + 大规模背景语料下的增量收益相对全量基线可稳定复现。

### 2. 证明多模态检索的质量与成本

- [x] 多库联邦查询（`search_multi`）改为两阶段：同模型规格下每次查询仅做 1 次查询嵌入，合并后执行 1 次全局预算受控跨模态精排（已覆盖回归测试）。
- [x] 补齐本地自托管部署链路（`deltarag-setup`、Docker Compose `vllm` GPU Profile 与 `chat-embeddings` 协议适配）。
- [ ] 用真实视觉模型（DashScope `qwen3-vl-*` 与本地 NVIDIA vLLM）跑通真实 PDF 解析入库、文本搜图、图搜图、图文联合查询与跨模态重排的端到端基准，补齐目前 ViDoRe 绕过 PDF 解析器的缺口。
- [ ] 对照整页视觉 vs 区域视觉、纯文本 vs 分模态召回、精排开 vs 关；对金融表格、流程图、含文字截图分别记录 Recall@K、nDCG@K、引用准确率、P95 延迟与每查询模型用量。
- [x] 明确视觉模型超时、无视觉能力或纯图切片处于 `PENDING/FAILED` 状态时的降级行为与接口返回标识。`SearchResponse` 新增 `result_status`、`vector_readiness`、`channels`、`degradations` 与 `chunk_counts`，MCP 工具输出 `retrieval_health`；`degraded_empty` 与 `not_ready` 作为重试信号，与真正的无命中区分。见[检索降级与就绪状态](RETRIEVAL_DEGRADATION_2026-12-06.md)。

- [x] 提供可复跑的检索基准页面：按 BEIR 协议计算 nDCG@10 / MRR@10 / Recall@5,10 与 P50/P95，逐题保留召回通道、降级事件与排序来源；内置离线样例，公开数据集仅在下载到本地且为全量运行时才给出与公开基线的对比。见[用量、基准、工具 API 与一键部署](USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)。

- [ ] 固定完整语料、查询、标注和模型版本，在同一 ViDoRe 测试集对比无精排与精排。BEIR 全语料补齐 dense、RRF、PoTAS 与精排，沿用 BM25 对照。
- [ ] 保存逐题排名、指标、延迟和模型用量。用配对 bootstrap 报告指标差值及 95% 置信区间。ViDoRe 同页多题时以页为重采样单位。固定查询集后再改变候选池大小。

通过条件为真实 PDF 链路能稳定检索视觉证据，能够量化各模块的质量收益与模型成本，并清晰暴露降级状态。

### 3. 证明目录与历史检索的联合价值

本轮算法取舍和验收停止条件见 [DeltaRAG 检索方案与验收决策](RAG_SOLUTION_DECISION.md)。

- [x] 前端交互入口已初步就位：跨库/多文件检索范围选择器（AI 对话 `SearchScopeModal`）、`/tree` 目录视觉图谱与 `/diff` 跨版本对比切换。
- [x] 修复 PyMuPDF 双栏页的阅读顺序和增量页复用，使用 ACL 论文和两版 NIST FIPS 203 回归阅读顺序及标题识别。见[公开数据复测](PUBLIC_DATA_RETRIEVAL_AUDIT_2026-12-05.md#双栏修复后的同批复测)。
- [x] 在冻结的 12,649 段 HotpotQA 共享语料上完成首轮非图谱对照，按需追查和规则改写将完整证据链从 83/120 提高到 85/120，继续以单跳为默认。
- [x] 在五份公开 PDF 上验证无标题表单区域的行定位与表单后双栏说明的阅读顺序。40 题章节或行号定位从 12 提高到 39，正文 Recall@5 从 28 降至 27。见[公开检索对照](PUBLIC_RETRIEVAL_FOLLOWUP_2026-12-06.md)。
- [x] 修复 SS‑4 短字段从首位掉出前五的回退，整组正文 Recall@5 恢复至 28/40。新增八份无表单控件的 QASPER 混排论文，启用标题判断后，章节定位为 18/27，正文 Recall@5 为 4/27。
- [x] 在 5,233,329 段的 FullWiki 全量索引上对照 360 道开发题。按需改写的完整证据链为 158/360，单跳为 144/360。普通查询继续默认单跳。见[全量索引复测与方法调研](PUBLIC_FULLWIKI_AND_WEAK_LAYOUT_2026-12-06.md)。
- [x] 在同一批 FullWiki 题上将首轮池扩大到 20，并固定两次检索对照。联合重排 161/360，IRRR 式缺口追查 158/360，两者结合 164/360，两跳对照 156/360。见[等预算复测](FULLWIKI_EVIDENCE_CHAIN_COMPARISON_2026-12-06.md)。
- [x] 在独立的 360 道 FullWiki 开发题上，联合重排后按需追查与固定两跳逐题证据链判定相同（141/360）。总检索调用由 720 降至 697，普通查询仍默认单跳。见[独立样本对照](FULLWIKI_ADAPTIVE_HOLDOUT_2026-12-06.md)。
- [x] 回放旧门槛的 4 道误停题及 337 道追查题。校准门槛在新一批 360 题上将调用从 696 降至 648，相对旧门槛补齐 3 题、丢失 2 题。见[停止门槛校准](FULLWIKI_GATE_CALIBRATION_2026-12-06.md)。
- [x] 加入并列对象的独立证据覆盖与角色到演员桥接，补齐上轮两处回退。在另外 360 道独立 FullWiki 题上，完整链与当前门槛逐题持平，调用为 654 次、固定两跳为 720 次。见[结构化证据复测](FULLWIKI_STRUCTURED_EVIDENCE_2026-12-06.md)。
- [ ] 扩大弱结构解析基准，覆盖双栏跨页、窄侧栏、混排和无显式标题文档。人工标注阅读顺序、章节边界与证据所在页，按版式比较标题精度、章节定位和检索召回。
- [x] 非图谱式多跳完成整库证据链和调用对照。默认单跳，按需两跳在新 360 道题上以 654 次调用找齐 149 条完整链，固定两跳为 720 次调用。见[FullWiki 核验](FULLWIKI_BRIDGE_RELEASE_CHECK.md)。
- [x] 历史查询与 REST、MCP 目录浏览共用有效时间和事务时间。SQLite 与 PostgreSQL 回归覆盖追溯修订的前后视角及修订区间右边界。对于区间切割生成的新片段 ID，按来源版本目录重新解析章节引用。
- [x] 在 FIPS 203 草案与终稿上完成历史目录加权开关对照。40 个问题与快照组合的章节 Hit@5 从 26/40 提升到 27/40，两个方案的错误修订版文本命中均为 0。历史目录加权保留为显式选项。见[历史目录加权对照](HISTORICAL_TOC_EVALUATION.md)。
- [x] 建立带章节、页码和证据片段标注的五版长 PDF 基准，覆盖章节重命名、搬迁、预约生效与历史修订。对照历史目录加权开关并记录延迟。见[增量与历史导航复测](ROADMAP_REVISION_VALIDATION.md)。
- [ ] 统一单篇长文档深钻（按目录树结构导航）与全库混合召回的后端路由接口（REST + MCP）。

通过条件为现行和历史模式的目录、片段、引用版本严格一致，并能量化目录树相对无树基线的独立收益。

### 4. 企业级多租户与生产加固（独立主线）

- [x] 完成服务端物理租户归属（`collections.tenant_id`、`chat_conversations.(tenant_id, owner_user_id)`）与多对多 `blob_acl` 鉴权（SQLite & PostgreSQL），封堵跨库 `lineage_id` IDOR、MCP 工具越权放宽、`blobs/*` 未授权访问与路径穿越风险。
- [x] 上线 CI/CD（`ci.yml` 含实时 Docker PostgreSQL/Redis/Qdrant/RustFS 集成测试 + `release.yml`）、GitHub Releases 版本检查与首次注册交互导览。
- [ ] 推进 PostgreSQL **Row-Level Security (RLS)** 物理行级租户隔离与连接池租户上下文绑定（生产多租户深化项）。
- [x] 提供工作区级 API Key 与工具级作用域，使 REST 与 MCP 的内置能力对齐（检索、目录、时间旅行、入库、基准），密钥永不继承管理员权限。
- [x] 支持知识库互操作：OKF v0.3 bundle 导入/导出、NLWeb `/ask` 形状、OpenAI vector store 检索形状，并用能力清单暴露给外部平台。见[知识库互操作协议调研与适配](KNOWLEDGE_BASE_INTEROP_2026-12-06.md)。
- [ ] 补齐外部数据源增量连接器（Webhook / S3 / Confluence / Notion / Git 同步）及 HNSW 高频删改下的 Churn-Aware 自动压缩验证。

## 发布边界与当前验证

- **自动化测试**：离线后端测试 **180 项全部通过**（含 10 项需实时服务的用例在离线环境跳过），Docker 企业栈集成测试（PostgreSQL/ParadeDB、Redis、Qdrant、RustFS）在 GitHub Actions CI 自动执行；Stage-0 严格模式基准 **100% 通过**。
- **多租户安全状态**：此前审计指出的“服务端数据路径未绑定租户身份”已由应用层 + 物理列 + `blob_acl` 闭环修复并通过安全回归测试，已具备内测/团队试点条件；面向严格多租户 SaaS 生产部署仍建议完成 PostgreSQL RLS 物理行级隔离。
- **尚未覆盖的实测边界**包括真实 Docling/MinerU 完整版面解析、千/万级背景语料下的跨后端并发改删与恢复、真实 PDF 端到端在线多模态检索基准与生产 P95 压测。
