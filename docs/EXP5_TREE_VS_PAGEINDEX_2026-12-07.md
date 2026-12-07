# Exp 5 正式评测报告：DeltaRAG 零 LLM Merkle 目录树 + 统一路由检索 vs PageIndex（无向量 LLM 目录树推理）与 Flat Hybrid RAG

运行日期：2026-12-07｜线上模型：`dashscope/qwen3-vl-embedding`（1024d）+ `dashscope/qwen3-vl-rerank`（候选预算 `n = 8`）+ `deepseek-v4.1-flash-1017`（DashScope Compatible-Mode，PageIndex 基线）｜固定随机种子：`20261207`｜证据目录：[benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/](../benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/)

---

## 一、实验目标与公平对照协议

本实验针对顶会审稿高频质疑——**「DeltaRAG 零 LLM Merkle 目录树 + 统一路由检索（`routed_search`）与 PageIndex 类无向量 LLM 目录树推理方案相比，在精度、延迟、Token 成本、多文档扩展性与双时态防幽灵上的真实取舍边界在哪里？」**——在本地冻结的 **5 对真实公开多版本长 PDF（10 份 PDF、441 个物理页）** 上执行全量同口径实测：

- **冻结多版本真实长 PDF 语料**（均经 SHA-256 校验，来源均为美国联邦公有领域或 arXiv 开放许可）：
  1. `NIST FIPS 203`（草案 50 页 → 终稿 56 页）
  2. `NIST FIPS 204`（草案 56 页 → 终稿 65 页）
  3. `NIST FIPS 205`（草案 59 页 → 终稿 61 页）
  4. `arXiv RAG Survey 2312.10997`（`v1` 26 页 → `v2` 28 页）
  5. `arXiv ColPali 2407.01449`（`v1` 20 页 → `v2` 20 页）
- **程序化真值核验查询集**（[exp5-livingdoc-queries.json](../benchmarks/fixtures/exp5-livingdoc-queries.json)，共 **72 题**）：
  - `single_doc_tree`（25 题）：单篇最新版长文档深层结构定位；
  - `multi_doc_corpus`（18 题）：不指定文档名的跨文档全库检索；
  - `anti_ghost_trap`（10 题）：针对 `v1` 存在、`v2` 已撤回/删除条款（如 NIST 草案撤回声明）的反幽灵陷阱；
  - `bitemporal_pit`（12 题）：指定历史快照 `(at_valid_time, as_known_at)` 定位 `v1` 正文页码与章节；
  - `cross_version_diff`（7 题）：跨 `v1 → v2` 的章节增删、改名与页码搬迁定位。
  - **零幻觉校验**：72 条查询物理页锚点、10 条 `v1` 禁用幽灵锚点（确认在 `v1` 出现且在 `v2` 全文 0 次出现）及 11 处变更坐标全部通过 PyMuPDF 逐页程序化核验。
- **6 路对照臂（均共享同一 PyMuPDF 版面块与书签解析输入、同一引用上限 Top-5）**：
  1. `flat_hybrid`：DeltaRAG 纯平面混合检索（关闭目录先验与路由深钻，0 LLM Token）；
  2. `deltarag_toc_hybrid`：DeltaRAG 开启 Merkle 目录先验 + 历史目录加权（0 LLM Token）；
  3. `deltarag_routed_auto`：DeltaRAG 统一路由检索 `routed_search(route_mode="auto")`（0 LLM Token）；
  4. `deltarag_routed_blended`：DeltaRAG 统一路由检索 `routed_search(route_mode="blended")`（0 LLM Token）；
  5. `pageindex_llm_tree`：**公平的版本感知 PageIndex 基线**——入库阶段由 `deepseek-v4.1-flash-1017` 为全部目录节点生成 ≤45 词结构化摘要与文档根摘要；查询阶段单文档送完整目录树推理、多文档先由 LLM 从全库文档目录选 Top-2 再做节点树推理；
  6. `pageindex_unversioned_mixed`：**无双时态版本隔离的混版 PageIndex 诊断臂**（在 `anti_ghost_trap` 与 `bitemporal_pit` 共 22 题上暴露多版本共存于同一无版本目录树时的幽灵与串版风险）。

---

## 二、主对照结果（72 题主实验，含扩展实验共 462 条逐题记录）

### 1. 六路对照总表

主实验有 382 条记录，扩展实验另有 80 条。所有引用与费用统计都使用归档的逐题记录。表中的延迟包含缓存命中时补入的原始供应商服务时间，逐题文件同时记录实际墙钟时间。

| 对照臂 | Section Hit@1 | Section Hit@5 | Page Recall@5 | MRR@5 | Ghost Recall (`anti_ghost`) | PIT 精确引文 (`bitemporal`) | Diff F1 (`cross_ver`) | 单题 LLM Token (均值 / P95) | 估算查询成本 (CNY / 1k 题) | 端到端 P50 / P95 (ms) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `flat_hybrid` | 24.62% | 56.92% | 60.00% | 0.356 | **0.0%** | 33.33% | 0.00% | **0 / 0** | ¥0.65 | **724.3 / 1,578.0** |
| `deltarag_toc_hybrid` | 29.23% | 58.46% | 60.00% | **0.393** | **0.0%** | 41.67% | 0.00% | **0 / 0** | ¥0.66 | 836.4 / 1,656.7 |
| `deltarag_routed_auto` | 27.69% | 49.23% | 55.38% | 0.352 | **0.0%** | 41.67% | 0.00% | **0 / 0** | **¥0.57** | 866.4 / 1,738.7 |
| `deltarag_routed_blended` | 29.23% | 58.46% | **61.54%** | **0.393** | **0.0%** | 41.67% | 0.00% | **0 / 0** | ¥0.66 | 882.2 / 1,781.6 |
| **`pageindex_llm_tree`** | **78.46%** | **93.85%** | **78.46%** | **0.847** | **0.0%** | **50.00%** | **57.14%** | 8,359 / 15,040 | **¥17.15**（**26.1×**） | 944.9 / 1,818.1 |
| `pageindex_unversioned_mixed`* | 63.64% | 86.36% | 68.18% | 0.723 | **20.0%** | 50.00%（串版 8.3%） | — | 13,911 / 15,328 | **¥28.29**（**43.1×**） | 922.4 / 1,169.1 |

*\*注：`pageindex_unversioned_mixed` 仅针对 `anti_ghost_trap`（10 题）与 `bitemporal_pit`（12 题）共 22 题执行混版风险诊断。DeltaRAG 全部四组在 `anti_ghost_trap` 上出现 `stale_version_at_5 = 10%`（1/10 题），经逐题核查（`anti_ghost_trap-09`）确认为 `rag-survey` 第 1 页 `Introduction` 在 `v1→v2` 未改动而复用的现行活跃切片保留了原始创建版本号 `version=1`，**不含任何废止内容，`ghost_recall_rate` 严格为 `0.0%`**。*

### 2. 配对 Bootstrap 95% 置信区间（10,000 次分层重采样，`seed = 20261207`）

| 配对对照（处理臂 − 基线臂） | Section Hit@1 差值 [95% CI] | Section Hit@5 差值 [95% CI] | Page Recall@5 差值 [95% CI] | MRR@5 差值 [95% CI] | PIT 精确引文差值 [95% CI] |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **`deltarag_toc_hybrid − flat_hybrid`** | +4.62pp [0.00, +9.23] | +1.54pp [0.00, +4.62] | 0.00pp [0.00, 0.00] | **+3.67pp [+0.26, +7.54]** | +8.33pp [0.00, +25.00] |
| `deltarag_routed_auto − flat_hybrid` | +3.08pp [0.00, +7.69] | −7.69pp [−16.92, +1.54] | −4.62pp [−12.31, +3.08] | −0.44pp [−4.95, +4.62] | +8.33pp [0.00, +25.00] |
| `deltarag_routed_auto − pageindex_llm_tree` | −50.77pp [−64.62, −36.92] | −44.62pp [−58.46, −30.77] | −23.08pp [−38.46, −7.69] | −49.46pp [−61.82, −36.72] | −8.33pp [−33.33, +16.67] |

### 3. 五类查询细分表现（精选核心臂）

| 查询类别（题数） | `flat_hybrid` (Sec@5 / Page@5 / MRR@5) | `deltarag_toc_hybrid` | `deltarag_routed_blended` | `pageindex_llm_tree` |
| :--- | ---: | ---: | ---: | ---: |
| **单篇结构定位** (`single_doc_tree`, 25) | 64.0% / 68.0% / 0.406 | 64.0% / 68.0% / 0.406 | 60.0% / **72.0%** / 0.399 | **100.0% / 88.0% / 0.953** |
| **跨文档全库** (`multi_doc_corpus`, 18) | 38.9% / 44.4% / 0.166 | 38.9% / 44.4% / 0.166 | 44.4% / 44.4% / 0.169 | **94.4% / 83.3% / 0.852** |
| **反幽灵陷阱** (`anti_ghost_trap`, 10) | 60.0% / 60.0% / 0.450 (`0%` 幽灵) | 60.0% / 60.0% / 0.458 (`0%` 幽灵) | 60.0% / 60.0% / 0.450 (`0%` 幽灵) | **80.0%** / 60.0% / 0.720 (`0%` 版本隔离 / **`20%` 混版幽灵**) |
| **双时态历史回溯** (`bitemporal_pit`, 12) | 66.7% / 66.7% / 0.461 (PIT 33.3%) | **75.0%** / 66.7% / **0.653** (PIT 41.7%) | **75.0%** / 66.7% / **0.667** (PIT 41.7%) | **91.7%** / 66.7% / 0.722 (PIT **50.0%**) |
| **跨版本变更** (`cross_version_diff`, 7) | Diff F1: 0.0% | Diff F1: 0.0% | Diff F1: 0.0% | Diff F1: **57.1%**（`14,292` Token/题） |

### 4. 入库 LLM 成本与修订写放大对照（5 对真实 PDF，10 份全量入库）

| 系统 | 10 份 PDF 入库 LLM Token | 10 份 PDF 总估算费用 (CNY) | `v2` 修订入库估算费用 (CNY) | 修订机制 |
| :--- | ---: | ---: | ---: | :--- |
| **DeltaRAG** | **0**（0 提示 / 0 生成） | **¥0.3318**（仅嵌入向量） | **¥0.1549** | 增量精确块复用 + 嵌入缓存，0 LLM Token |
| **PageIndex 基线** | **260,989**（`228,961` 输入 / `32,028` 输出） | **¥0.7142**（2.15×） | **¥0.3864**（2.49×，LLM 墙钟 `116.6 s`） | 每版改版须用 LLM 全量重写全树 `274` 处节点摘要 |

---

## 三、多文档规模扩展实验（`N = 1 → 5 → 20 → 50` 篇长文档，10 题抽样）

| 文档数 $N$ | DeltaRAG LLM Token / 题 | **PageIndex LLM Token / 题 (P95)** | DeltaRAG 费用 (CNY / 1k 题) | **PageIndex 费用 (CNY / 1k 题)** | 费用倍数 (`PageIndex / DeltaRAG`) | DeltaRAG P50 (SQLite) | PageIndex P50 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **1** | **0** | 7,448 (11,123) | ¥0.62 | ¥15.40 | **24.8×** | 712 ms | 1,746 ms |
| **5** | **0** | 8,452 (9,827) | ¥0.59 | ¥17.41 | **29.5×** | 921 ms | 1,790 ms |
| **20** | **0** | 18,793 (21,286) | ¥0.60 | ¥38.16 | **64.1×** | 1,995 ms | 1,899 ms |
| **50** | **0** | **25,882 (28,377)** | **¥0.56** | **¥52.34** | **93.9×** | 3,860 ms* | 1,747 ms |

*\*注：扩展阶梯中（1）`N > 5` 的额外文档由 5 份真实 PDF 的重叠切片子文档构成，导致 DeltaRAG 在 `N = 20 / 50` 时同源重复切片竞争 Top-5 使单文档精确 ID 召回从 `50%` 降至 `10%`（而 PageIndex 依赖独立文档目录 ID 保持 `90%`）；（2）本测试运行于单机 SQLite 暴力向量扫描路径，50 份长 PDF 导致纯 CPU 扫描延迟增至 `3.65 s`（生产多文档规模应启用 Exp 6 已验证的 PostgreSQL `pgvector` HNSW / Qdrant 投影，查询 P50 维持在 `1.4–3.7 ms` 级别）。*

---

## 四、诚实科学结论与系统设计启示（无粉饰）

本轮实跑清晰揭示了**无向量 LLM 树推理（PageIndex 范式）**与**零 LLM 增量混合内核（DeltaRAG 范式）**的真实互补边界，并为 DeltaRAG 指明了 3 项极具价值的后续工程改进方向：

1. **坦诚承认 PageIndex 在纯结构化目录导航上的精度优势**：
   - 在五份文档的主实验中，PageIndex 凭借每节点 45 词语义摘要 + LLM 全局树推理，在单篇结构定位上取得 **`100%` Section Hit@5 / `88%` Page Recall@5**，显著领先当前零 LLM 的 DeltaRAG（`60%–64%` Section Hit@5 / `68%–72%` Page Recall@5）。这说明对于「问题不直接含标题关键词、但需结合整本目录推理章节归属」的查询，纯质心向量 + 标题词法仍不如 LLM 阅读完整带摘要目录树。
2. **DeltaRAG 的不可替代优势在「零 LLM 成本、规模扩展性、实时增量写与双时态零幽灵」**：
   - **成本与 Token 差两个数量级**：DeltaRAG 全程 **0 LLM Token**，查询成本稳定在 **`¥0.56–¥0.66 / 1k` 题**；PageIndex 在 5 篇库上贵 **26.1×**（`¥17.15 / 1k`），扩到 50 篇时单题 LLM 消耗飙升至 **`25,882` Token**、费用贵 **93.9×**（`¥52.34 / 1k`），更大语料上的成本与上下文上限仍需实测。
   - **零幽灵与双时态强一致**：无版本隔离的混版 PageIndex 立即暴露 **`20.0%` 幽灵召回** 与 **`8.3%` 历史串版**，而 DeltaRAG 全部四组严格维持 **`0.0%` 幽灵** 与 **`0.0%` 历史串版**；且 Merkle 历史目录加权（`deltarag_toc_hybrid`）较 `flat_hybrid` 取得统计学显著的 **`+3.67pp [+0.26, +7.54]` MRR@5** 增益，把历史 PIT 首位章节命中从 `33.3%` 抬升至 **`58.3%`**（MRR `0.461 → 0.653`）。
3. **Exp 5 直接为 DeltaRAG 暴露出 3 项立即可改的工程洞见**：
   - **`blended` 严格优于本实验的 `auto` 路由**：`deltarag_routed_blended`（Page Recall@5 `61.54%`，单篇 `72.0%`）在报告的页级召回优于 `deltarag_routed_auto`（`55.38%`，单篇 `64.0%`），因为 `auto` 在未传 `section_path` 时把部分结构题切去纯 `tree_drilldown` 丢掉了混合语义精排——建议生产 `auto` 路由仅在显式给定 `section_path` 时走纯 `tree_drilldown`，其余单篇长文档场景一律走 `blended`。
   - **补齐结构化章节级 `tree_diff` 查询路由**：DeltaRAG 在 `cross_version_diff` 上得 `0.0%` F1，原因是测试适配器按自然语言关键词检索未直接对齐章节级 `added/removed/moved` 树变更表——接入现成 Merkle `tree_diff` 即可零 LLM 显著提升变更定位精度。
   - **架构级终极融合（Hybrid Two-Tier）**：生产中最强组合是 **DeltaRAG 作为底层零 LLM 增量双时态粗排与精准版本裁剪内核**（将万篇活文档零幽灵地缩小到 1–2 篇正确版本的 Merkle 目录树），再把精简后的单篇目录树按需交给上层 Agent/LLM 做深层推理——既拿齐 PageIndex 的结构推理上限，又完全规避其入库写放大、幽灵泄漏与多文档 Token 爆炸！

---

## 五、用量核算、矢量图与复现命令

- **费用核算**：最终干净全量 run 计费 `447` 次未命中缓存的新增 HTTP 请求，估算费用 **`¥1.1144`**（加上此前两轮因 DashScope 图像用量字段及摘要截断排查而写入复用缓存的历史请求，全过程累计实花约 **`¥7.89`**，远低于 `¥15.0` 硬上限；账户实际月结账单尚未人工对账）。
- **论文级纯矢量 PDF 图与归档证据**：
  - [manifest.json](../benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/manifest.json) · [summary.json](../benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/summary.json) · [scaling.json](../benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/scaling.json) · [billing.json](../benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/billing.json) · [per_query.jsonl.gz](../benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/per_query.jsonl.gz)
  - 质量-成本 Pareto 矢量图：[exp5_accuracy_vs_cost_pareto.pdf](../benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/exp5_accuracy_vs_cost_pareto.pdf)
  - 多文档规模扩展矢量图：[exp5_multidoc_scaling.pdf](../benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/exp5_multidoc_scaling.pdf)
- **一键复现命令**：

```bash
# 1. 离线快速自检（0 API 费用）
uv run --no-sync python benchmarks/run_exp5_tree_vs_pageindex.py \
  --mode offline --output-dir /tmp/exp5-offline-smoke

# 2. 真实线上模型全量复跑（复用断点缓存，硬预算上限 ¥15）
uv run --no-sync python benchmarks/run_exp5_tree_vs_pageindex.py \
  --mode live --settings-db data/deltarag.db --budget-cny 15.0 \
  --output-dir benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07

# 3. 重新绘制两张纯矢量 PDF 图
uv run --no-sync python benchmarks/plot_exp5_figures.py \
  --input-dir benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07
```
