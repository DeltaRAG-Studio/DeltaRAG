# Exp 7 正式实验报告：工业级长文档扩展（2,551 页）与零 LLM 演化感知 Merkle 目录差分

运行日期：2026-12-08｜代码基线：`v0.3.0-rc.1` + 向量化 CSR 万级切片对齐与演化感知 Merkle 差分升级｜模型成本：**0 付费 API 调用 / 0 LLM Token**｜证据包：[benchmarks/evidence/exp7-scale-and-tree-diff-2026-12-08/](../benchmarks/evidence/exp7-scale-and-tree-diff-2026-12-08/)（含 SHA-256 [manifest.json](../benchmarks/evidence/exp7-scale-and-tree-diff-2026-12-08/manifest.json) 与 2 张纯矢量 PDF 图）

---

## 一、实验动机与科学问题

截至 `v0.3.0-rc.1`，LivingDocBench v1 冻结集覆盖 5 对公开 PDF（441 物理页，单篇 20–65 页），而 2026-12-08 新采集的 4 组官方版本（8 份 PDF、**2,551 物理页**，为 v1 的 **5.78×**）此前仅跑过纯页文本哈希差分与 29 页 `ICH Q9(R1)` 单组试点。同时，Exp 5 与 2026-12-07 后端改造暴露出两个核心研究缺口：

1. **工业级 500–700 页长文档扩展性（Exp 7A）**：当真实文档达到 `463–696` 页、`12,600–16,900` 切片（单次改版未匹配切片对达 `1.62 × 10⁸`）且页级跳过全面归零时：
   - **Proposition 3（内容复用与引文重建解耦）** 是否在 700 页硬件手册与 955 页安全控制目录上继续成立？
   - 万级真实切片上的 CSR 演化对齐是否暴露出新的系统瓶颈？
   - 三臂索引一致性（`rebuild ≡ parse_cache ≡ incremental`）与双时态安全不变量（零幽灵、零未来泄漏、零历史事务串版）是否严格保持？
2. **零 LLM 跨版本结构差分与变更检出（Exp 7B）**：
   - 原 `diff_toc_trees` 仅依赖精确 Merkle `node_hash` 相等判断 `renamed`，一旦章节改名/重编号的同时发生哪怕 1 词正文修改（或像 `RISC-V` 移除第 5 章导致后续 42 章级联重编号），立即退化为大量虚假 `removed + added`；
   - 原 `section_changes` 缺乏分页重排守卫（如 `ICH Q9(R1)` 第 23–29 页纯分页漂移被计为多次内容修改），且 `rank_section_changes` 固定吐出 `top_k=5` 尾部噪声，拉低 Precision 与 F1。

---

## 二、真实万级切片瓶颈发现与引擎系统优化（实证驱动）

在将原版 `DeltaDiffEngine._two_stage_evolution_align` 直接压向 `NIST SP 800-53`（463 → 492 页，未精确匹配切片 **`12,340 × 13,151`**）时，实测暴露了此前 `N=4,000` 合成压测未触发的**真实数据分布悬崖**：

- **根因诊断**：真实安全控制目录中 **31.5%–37.2%** 的切片为 `1–3` 词短表头/单元格标签（如 `P1`、`None`、`References`）。原 Stage A 仅检查单侧不对称包含率 `≥ 0.45`，导致 `39,165,612` 个 CSR 非零交集项在纯 Python 循环耗时 `12.1 s`，更产生了 **`3,731,048`** 条虚假 Split/Merge 候选（`1,648,514` split + `2,082,534` merge；单个旧切片最高关联 **`3,280`** 个短子切片，触发内部 $O(K^2)$ 集合交集卡顿 **> 4 分钟**）。同时 Stage B 一次性分配 `13K × 13K` 稠密 `float32` 余弦矩阵（~`676 MB`）。
- **系统修复（[diff_engine.py](../src/deltarag/engine/diff_engine.py)）**：
  1. **向量化 NumPy CSR 过滤**：在 C 级数组上一次性完成包含率与最小占比掩码过滤（`12.1 s → 0.66 s`，**18.3×** 提速）；
  2. **最小父占比与边际覆盖守卫**：Stage A 要求候选子/父成员至少贡献 `max(2 词, 10% 父词数)` 且带来正边际覆盖，100% 覆盖即早停，彻底清除 1 词噪声扇出；
  3. **Stage B 512 行分块 BLAS 余弦**：峰值余弦矩阵内存降至 ~`26 MB`（**25×** 降幅），保持 Stage B 匈牙利匹配结果 100% 一致。
- **实测结果**：`NIST SP 800-53`（`12,340 × 13,151`）真实演化对齐耗时由 **> 240 s** 降至 **`5.85–7.63 s`**（**> 31×–41×** 实测提速），`RISC-V ISA`（`6,886 × 11,181`）仅耗时 **`5.94–7.60 s`**。

---

## 三、Exp 7A：4 组工业级官方 PDF 全量扩展实测（2,551 物理页）

全部 8 份 PDF 均按 [livingdocbench-acquired-batch-2026-12-08.json](../benchmarks/fixtures/livingdocbench-acquired-batch-2026-12-08.json) 核验 SHA-256 与物理页数（状态严格标记 `draft_only` / `formal_truth: false`，时间戳明确注明为基于公开日期/月份构造的场景时钟）。每组均完整运行 `rebuild`、`parse_cache`、`incremental` 三臂及独立预约生效（`staged`）隔离测试。

### 1. Proposition 3 解耦验证、写入放大与对齐耗时总表

| 官方文档家族（旧 → 新页数） | v2 总切片 | 版面跳页 | 精确块复用率（复用数） | **复用切片引文漂移率** (`shifted / reused`) | 嵌入项（Rebuild → Inc） | 嵌入项降幅 | 万级 CSR 对齐耗时 (`align_ms`) | 三臂逐块一致性 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| **ICH Q9(R1) 勘误** (`29 → 29`) | 351 | 0 / 29 (`0.0%`) | **96.58%** (339) | **26.55%** (90 / 339) | 343 → **13** | **−96.21%** | 1.41 ms | **100% 一致** |
| **NIST SP 800-63** (`76 → 96`) | 1,669 | 0 / 96 (`0.0%`) | **6.89%** (115) | **100.00%** (115 / 115) | 1,461 → **1,358** | **−7.05%** | 266.75 ms | **100% 一致** |
| **NIST SP 800-53** (`463 → 492`) | 13,954 | 0 / 492 (`0.0%`) | **5.75%** (803) | **100.00%** (803 / 803) | 10,514 → **10,136** | **−3.60%** | 7,627.00 ms | **100% 一致** |
| **RISC-V Unpriv ISA** (`670 → 696`) | 16,943 | 0 / 696 (`0.0%`) | **34.01%** (5,762) | **99.98%** (5,761 / 5,762) | 13,333 → **9,644** | **−27.67%** | 5,944.85 ms | **100% 一致** |
| **合计 / 汇总（2,551 物理页）** | **32,917** | **0 / 1,313 (`0.0%`)** | **21.32%** (7,019) | **96.44%** (6,769 / 7,019) | **25,651 → 21,151** | **−17.54%** | — | **4/4 全通** |

### 2. 双时态安全不变量与原件锚点探针验证

| 文档家族 | 双时态安全不变量（零幽灵 / 零未来泄漏 / 零事务串版 / 零历史错版 / 原件页可见性） | Mock 嵌入 Top-5 召回 | 关键原件验证锚点 |
| :--- | :---: | :---: | :--- |
| **ICH Q9(R1)** | **4 / 4 (100%)** | 4 / 4 | 勘误 `15 january 2025`（v2 p.2）仅生效后可见；正文锚点 PIT p.23 → 最新 p.24 |
| **NIST SP 800-63** | **6 / 6 (100%)** | 4 / 5 | v1 独有 `trust framework`（p.28）最新 `0` 幽灵、PIT 命中；v2 新节 `AI & ML`（p.62）预约前 `0` 泄漏 |
| **NIST SP 800-53** | **6 / 6 (100%)** | 4 / 5 | v1 独有 `AU-2 Audit Events` 最新 `0` 幽灵；v2 新增 `SR-2`（p.391/492）事务与预约前 `0` 泄漏 |
| **RISC-V Unpriv ISA** | **6 / 6 (100%)** | 4 / 5 | 已删第 5 章 `RV128I`（p.62）最新 `0` 幽灵、PIT 命中；v2 新增 `Zicfiss` 预约前 `0` 泄漏 |
| **合计** | **22 / 22 (100.0%)** | **16 / 19** | **0 幽灵、0 未来泄漏、0 历史串版、三臂 60,311 切片零偏差** |

> **核心实证发现（Exp 7A）**：
> 1. **Proposition 3 在 700 页工业手册上得到极致印证**：在 696 页 `RISC-V Unprivileged ISA` 两年大改版中，因移除第 5 章 `RV128I` 引发全书顺延，版面跳页率为 **`0.0%`**，但精确块级复用仍高达 **`34.01%`**（`5,762` 块）、嵌入量降低 **`27.67%`**；且 **`99.98%`**（`5,761 / 5,762`）的精确复用切片都发生了页码或章节路径漂移。跨 4 组 2,551 页汇总，复用切片引文漂移率达 **`96.44%`**——直接证明任何将“内容向量复用”与“页码/章节不变”绑定的增量方案在真实大改版中都将失效。
> 2. **诚实记录 Mock 嵌入 Top-5 召回边界**：三组大文档各有 1 条多页通用短语探针在 `mock-hash` + BM25 Top-5 下未挤入前 5（但索引可见性与原件页码 100% 精确，且所有 22/22 双时态隔离安全不变量严格全通）。

矢量图：[exp7a_proposition3_scale.pdf](../benchmarks/evidence/exp7-scale-and-tree-diff-2026-12-08/exp7a_proposition3_scale.pdf)

---

## 四、Exp 7B：零 LLM 演化感知 Merkle 目录差分与校准排序

为解决精确 Merkle 哈希无法识别“改名且改正文”以及分页重排误报问题，在 [tree_diff.py](../src/deltarag/engine/tree_diff.py) 与 [change_retrieval.py](../src/deltarag/engine/change_retrieval.py) 实现三项通用零 LLM 升级（已接入 [routed_retrieval.py](../src/deltarag/engine/routed_retrieval.py) 与 [service.py](../src/deltarag/engine/service.py)）：

1. **两阶段演化感知目录差分（Evolution-Aware Merkle Tree Diff）**：Stage 1 保持严格 1-to-1 精确 Merkle 哈希快路径；Stage 2 对剩余未匹配旧/新节点融合**块级演化流（`anchor_id` / `exact_hash` / `lineage_edges`）**、**稀疏 CSR 正文词元重叠**与**去编号标题主干（`Chapter N.` / `Appendix X` / `N.M`）**，经内容连续性门控（`≥ 0.25`）与连通分量匈牙利 1-to-1 最优匹配恢复“改名/重编号且正文同步修订”的章节，并显式区分 `content_changed=False`（纯改名）与 `content_changed=True`（改名并改写）。
2. **分页重排守卫（Pagination-Reflow Guard）**：当两版章节 `node_hash` 不同但剔除页码标记后的拼接规范词流完全一致时，将 `content_changed` 置为 `False`（同页抑制误报、换页记为纯 `moved`）。
3. **叶级 IDF、直属/继承层级特异性（`1.0` vs `0.85`）与得分间隔校准（`score_gap_ratio=0.72`）**：修复父章节漏掉子节分块与多级祖先重复计数 IDF 的缺陷，并过滤低分尾噪以提升 Precision/F1。

### 1. Part 1：Exp 5 冻结 `cross_version_diff` 7 题四臂消融（0 LLM Token）

| 实验臂 | 演化感知目录差分 | 得分间隔校准 | 单题 LLM Token | **Macro F1** | 命中题数 | 精确 F1=1.0 题数 | 平均输出变更数 | 单题均值耗时 |
| :--- | :---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `merkle_v1_uncalibrated`（基线） | 关 | 关 (`0.0`) | **0** | 14.28% | 3 / 7 | 0 / 7 | 5.00 | 18.90 ms |
| `merkle_v1_calibrated`（仅校准） | 关 | 开 (`0.72`) | **0** | 28.57% | 3 / 7 | 1 / 7 | 2.43 | 21.46 ms |
| `evo_merkle_uncalibrated`（仅演化） | 开 | 关 (`0.0`) | **0** | 23.81% | **5 / 7** | 0 / 7 | 5.00 | 67.85 ms |
| **`evo_merkle_calibrated`（完整方案）** | **开** | **开 (`0.72`)** | **0** | **35.71%** | 3 / 7 | **2 / 7** | **1.57** | **46.24 ms** |
| *参考：`pageindex_llm_tree`（Exp 5 实测）* | *LLM 全树推理* | — | *14,292* | *57.14%* | *4 / 7* | — | — | *~1,800 ms* |

> **诚实消融归因**：
> - **演化感知差分独立突破“改名并改写”盲区**：`evo_merkle_uncalibrated` 将命中题数从 `3/7` 提升至 **`5/7`**，首次在 0 LLM Token 下同时找回 `cross_version_diff-03`（FIPS 204 `Appendix B → Appendix A`）与 `cross_version_diff-06`（RAG Survey `How to Match... → Align Query and Documents`），并将 FIPS 205 `Appendix B` 正确对齐到 `3.2 Implementation Considerations`，消除干扰项使 `cross_version_diff-04` 跃升至精确首位（`F1 = 1.0`）。
> - **校准阈值存在 Precision–Recall 取舍**：`score_gap_ratio=0.72` 将 Macro F1 推升至 **`35.71%`**（基线的 **2.50×**，且仅消耗 0 LLM Token、46 ms 延迟，约为 PageIndex 精度的 62.5% 而成本接近零），但同时剪掉了 2 条排在第 2–3 位的重命名命中，表明查询期语义排序（而非结构差分本身）是剩余差距的主因。

### 2. Part 2：4 组 2,551 页留出长文档结构差分与零误报审计（零调参）

| 留出文档家族（物理页） | 基线 `add+rem` | **演化感知 `add+rem`** | **虚假增删降幅** | 基线 `renamed` | **演化感知 `renamed`（纯 / 含改写）** | 假 `modified` 变化 | **零误报改名审计** | 演化差分耗时 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| **NIST SP 800-63** (`76 → 96`) | 121 | **101** | **−16.53%** | 0 | **10** (0 / 10) | 0 → 0 | **3 / 3 (0 误报)** | 174.72 ms |
| **NIST SP 800-53** (`463 → 492`) | 1,445 | **1,087** | **−24.78%** | 0 | **109** (0 / 109) | 0 → 0 | **2 / 2 (0 误报)** | 2,280.43 ms |
| **RISC-V Unpriv ISA** (`670 → 696`) | 2,522 | **600** | **−76.21%** | 12 | **794** (72 / 722) | 2 → 2 | **2 / 2 (0 误报)** | 6,863.68 ms |
| **ICH Q9(R1)** (`29 → 29`) | 0 | 0 | — | 0 | 0 | **5 → 3 (−40%)** | — | 4.21 ms |
| **合计（2,551 物理页）** | **4,088** | **1,788** | **−56.26%** | **12** | **913 (72 / 841)** | **7 → 5** | **7 / 7 (100%)** | — |

> **留出集亮点与诚实边界**：
> - 在 696 页 `RISC-V` 级联重编号上，演化感知差分将虚假增删节点从 **`2,522` 骤降至 `600`（−76.21%）**，恢复 **`794`** 个真实重编号章节（含 `Zifencei / Zicntr / Zihintntl / Zihintpause / Zimop / Zcmop` 等 6/7 抽检扩展），同时严格保持已删 `RV128I` 为 `removed`、新增 `Zicfiss` 为 `added`；
> - 在 `NIST SP 800-63` 上自动恢复 `4.1 Overview → 2.1 Overview`、`4.2 Enrollment and Identity Proofing → 2.2 Identity Proofing and Enrollment`、`4.3 Authentication and Lifecycle Management → 2.3 Authentication and Authenticator Management` 等跨章节重组；
> - 在 `ICH Q9(R1)` 上分页重排守卫将误报 `modified` 从 **`5` 降至 `3`（−40%）**（其余 3 处含实际勘误或页眉插入词变更）；
> - **诚实边界**：`PyMuPDF` 回退解析在缺乏显式 PDF 书签或双栏复杂版面时会按字号启发式生成带换行/页眉片段的标题，影响部分顶层标题与原始书签字符串的精确一致（例如 `SP 800-53`）；接入真实 `Docling` 版面解析可进一步提升目录质量。

矢量图：[exp7b_evolution_tree_diff.pdf](../benchmarks/evidence/exp7-scale-and-tree-diff-2026-12-08/exp7b_evolution_tree_diff.pdf)

---

## 五、复现命令与归档产物

```bash
# 1. 运行 Exp 7 新增算法与回归单测
.venv/bin/python -m pytest -q tests/test_exp7_evolution_tree_diff_and_csr.py

# 2. 复跑 Exp 7A（4 组 2,551 页全量扩展实测，0 API 费用）
.venv/bin/python -u benchmarks/run_livingdocbench_scale_eval.py \
  --output benchmarks/evidence/exp7-scale-and-tree-diff-2026-12-08/exp7a_livingdocbench_scale.json

# 3. 复跑 Exp 7B（Exp 5 四臂消融 + 2,551 页留出结构差分，0 LLM Token）
.venv/bin/python -u benchmarks/run_exp7b_evolution_tree_diff.py \
  --output benchmarks/evidence/exp7-scale-and-tree-diff-2026-12-08/exp7b_evolution_tree_diff.json

# 4. 重新渲染 2 张纯矢量 PDF 图
.venv/bin/python benchmarks/plot_exp7_figures.py
```
