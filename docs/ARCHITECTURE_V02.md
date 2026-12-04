# DeltaRAG v0.2 Core Engine Architecture Decision Record (ADR)

> 本架构定稿综合了两份独立的 2024–2026 前沿算法与数据库内核深度调研结论，将 DeltaRAG 从 MVP 基线升级为具备**形式化正确性边界与顶会级算法核心**的 v0.2 引擎。

---

## 1. 核心架构升级总览（v0.1 MVP → v0.2 Core）

| 核心维度 | v0.1 MVP 基线 | v0.2 定稿方案（经调研修正） |
| :--- | :--- | :--- |
| **内容身份指纹** | `xxHash64`（非密码学） | **`BLAKE3`** 256-bit 密码学内容哈希专责精确复用；`pHash` 仅作视觉对齐辅助特征 |
| **防漂移切分** | 贪心合并段落 | **AST 硬边界 + 段落优先递归切分**为主；超长无结构文本（>2000 字符）回退 **CJK/英文句界约束 FastCDC（Gear Hash）** |
| **抗双栏与顺延 PDF 预过滤** | 整页原始流字节哈希 | **页面分诊 + `Tall-Box Gated XY-Cut` 栏序重建 + 剥离页眉页脚的无序块集合差集（`ExactBlockSetDiff`）** + 局部 Myers → 仅脏页进 MIT **Docling** + **跨页表缝合** |
| **跨版本演化血缘** | 1-to-1 贪心匹配 `anchor_id` | **两阶段匹配**：Stage 1 门控 **匈牙利算法** 锁 `1:1 MODIFIED`；Stage 2 **非对称包含度（Containment Overlap）** 建 `SPLIT (1→N)` / `MERGE (N→1)` 演化血缘图 `chunk_lineage_edges` |
| **双时态与物理分区** | 热/冷两表 + 单时间轴 | **三物理分区（`chunks_active` / `chunks_staged` / `chunks_history`）** + **双时间轴（`valid_period` 业务生效期 × `tx_period` 系统记录期）** + 查询层权威可见性谓词（规避 pgvector HNSW×GiST 13× 过滤退化与定时激活时钟漂移） |
| **异步写入一致性** | 纯同步阻塞嵌入 | **LSM 双轨模式**：同步提交元数据与 BM25（`commit-visible SLA`）+ 后台微批异步补向量（`dense-ready SLA`），回写强制 **`(chunk_id, generation, exact_hash)` CAS 校验** + 查询端 `PENDING` RRF 补偿 |
| **零 LLM 目录树语义化** | 无向量纯标题 JSONB TOC | 放弃单质心（规避 PVLDB 2026 黑洞 Hubness 与 DirVec 少数模态丢召回），改用 **结构锚点向量（Title + 首段 + Keyphrases）+ 分模态 Medoid 多原型（K=2~3）+ 零 LLM 内部交叉引用边**；检索采用 **Bottom-Up MaxP + Top-Down 软范围加权（Soft Scoping）** |
| **多模态粗排与校准** | 单路混排向量 + BM25 + RRF | **三路分模态独立粗排（Text Dense + Visual Dense + BM25）** 消除 Modality Gap + 支持 **PoTAS 上尾矩校准** 与 **RRF** 切换 + 150/500 DPI 双分辨率解耦 + 预算受控跨模态精排 |
| **冷热向量精度与量化** | 冷表未压缩 / 曾设想 256d+1-bit BQ | 热表 **`1024d FP16 (halfvec)` / `SQ8`**；冷表 **`256d SQ8`**（否决无重排 256d+1-bit BQ 召回雪崩方案） |

---

## 2. 不可妥协的正确性不变量（Formal Invariants）

1. **事务层零过期不变量（Explicit Supersession）**：
   任何显式更新或删除事务 $T$ 提交成功后，所有现行视图查询满足：
   $$P(\text{return } v_{\text{old}} \mid T \text{ committed}, \text{view}=\text{current}) = 0$$
   且正确性由查询门控谓词 $t_v \in \text{valid\_period} \land t_x \in \text{tx\_period}$ 保障，不依赖 HNSW 物理删除即时完成。
2. **未来生效隔离不变量（Future-Effective Isolation）**：
   `valid_from > NOW()` 的预录文档进入 `chunks_staged`，物理隔离于热表 HNSW，在生效时刻前绝不被现行查询召回；显式指定未来时间点查询时可准确命中。
3. **异步写入世代安全不变量（Generation CAS Safety）**：
   后台异步嵌入任务回写向量时必须验证 `(chunk_id, generation, exact_hash)` 均匹配且行仍处于活跃状态，任何迟到的旧版本异步任务均被 CAS 拒绝。
4. **跨文档隐式覆盖边界声明**：
   未带显式取代元数据的新增文档（如《补充协议》）不承诺零误差自动隐藏旧文档，而是通过写时零 LLM 正则引用边 + 读时冲突标注通道呈现。
