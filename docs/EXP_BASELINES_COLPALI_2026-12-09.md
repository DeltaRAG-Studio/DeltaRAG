# ColQwen2 在多模态页集上的基线（Exp 3 与 TAT-DQA）

在 arm64 macOS 的 MPS 上实跑官方 `vidore/colqwen2-v1.0-merged`（revision `8076c40`）与 `colpali-engine 0.3.18` / `transformers 5.27.0` / `torch 2.13.0`，对两套语料做**页级 MaxSim** 检索：Exp 3 冻结的 9 份文档 180 页、216 道题（文本搜图、图搜图、图文联合各 72 道），以及 ViDoRe TAT-DQA 全量的 277 页财报页、1,663 道题。两套都用同一份指标函数与同一批页图，入库与查询均无生成式调用，生成 token 为 0。

## Exp 3：同一 180 页上的三模态对照

整库索引 **409.2 s**，216 题打分中位 **0.086 s**。页级 Recall@4 总体 **81.10%**，nDCG@5 **67.70%**。

| 阶段 | 规模 | 墙钟 |
| --- | ---: | ---: |
| 整库页索引（batch 4） | 180 页 | 409.2 s |
| 归档体积 | 180 页 | 148.0 KB/页（ragged FP16 向量，不含元数据） |
| 单页重编码 | 3 页 | 2.40 / 2.50 / 2.41 s |
| 查询打分 | 216 题 | 中位 0.086 s，最大 3.22 s |

| 探针 | ColQwen2 MaxSim | DeltaRAG Docling 页臂 |
| --- | ---: | ---: |
| 文本搜图 Page Recall@4 | 94.4% | 81.9% |
| 图搜图 Page Recall@4 | 83.6% | 67.6% |
| 图文联合 Page Recall@4 | 65.3% | 69.4% |
| 文本 / 图 / 联合 nDCG@5 | 79.6 / 69.8 / 53.7 | 不适用（无第 5 名） |

ColQwen2 在单模态页检索上领先 **+12.5 pp**（文本搜图）与 **+16.0 pp**（图搜图），DeltaRAG 只在图文联合模式反超 **4.1 pp**。两边的联合臂都是对文本与图像两路排序做 RRF，所以这一栏的差异来自两路候选质量与融合前的候选集，而不是融合策略本身。

每题的相关页为 1–3 页（1 页 210 题、2 页 5 题、3 页 1 题），因此 Recall@4 实际接近“命中是否进前四”。两边使用同一份指标函数，但**候选边界不同**：ColQwen2 对全部 180 页直接排序；DeltaRAG 只归档前 4 个切片并按页去重，没有第 5 名，这也是它无法给出 nDCG@5 的原因。

## TAT-DQA 全量：277 页财报页、1,663 题

TAT-DQA 是 ViDoRe 里以**资产负债表、附注和密集数字表格**为主的子集，正是单向量页嵌入最容易丢结构的地方。语料与题目取自仓库内已冻结的 `benchmarks/datasets/vidore_tatdqa_full`（277 页 / 1,663 题，每题恰好 1 个相关页），DeltaRAG 侧复用 `full-retrieval-2026-12-06/tatdqa` 已归档的逐题排名（`top_k=10`、精排候选 12、零 OCR、`qwen3-vl-embedding` + `qwen3-vl-rerank`）。两边页 ID 是同一命名空间，所有排名与标注都逐一校验过属于这 277 页。

| 阶段 | 规模 | 墙钟 |
| --- | ---: | ---: |
| 整库页索引（batch 4） | 277 页 | 879.3 s（14.7 min） |
| 归档体积 | 277 页 | 192.7 KB/页（约 53.4 MB） |
| 单页重编码 | 3 页 | 2.75 / 2.70 / 2.74 s |
| 查询打分 | 1,663 题 | 中位 0.078 s，最大 0.71 s |

| 臂 | Page Recall@4 | nDCG@5 | 单题墙钟（中位） |
| --- | ---: | ---: | ---: |
| DeltaRAG PoTAS（无精排） | 63.6% | 55.5% | 0.242 s |
| DeltaRAG PoTAS + Qwen3-VL 精排 | 78.3% | 72.6% | 23.0 s |
| **ColQwen2 v1.0 MaxSim** | **88.3%** | **80.6%** | 0.078 s |

DeltaRAG 两臂的 nDCG@5（`55.51%` / `72.55%`）与既有全量检索报告完全一致，说明这次对撞确实复用了同一批排名，而不是另算了一套口径。ColQwen2 比精排臂高 **+10.0 pp**（Recall@4）与 **+8.0 pp**（nDCG@5），比无精排臂高 **+24.8 / +25.0 pp**。

三栏延迟**不可横向比较**：ColQwen2 在本机 MPS 上本地推理，DeltaRAG 的两臂是远端 DashScope 调用（精排臂每题还要检 12 个候选），两个数量级的差距主要反映部署形态而不是算法效率。可以比较的是“一条查询路径需要几次模型往返”：ColQwen2 是单次前向，DeltaRAG 精排臂是两次网络往返。

这一栏也是论文里必须正面写的地方：**在密集财报页上，页级多向量 MaxSim 明显强于单向量页嵌入 + 精排**，与 Exp 3 里 DeltaRAG 在图文联合模式反超形成互补，而不是互相否定。DeltaRAG 的差异化不在页级精度，而在增量入库、双时态与版本谱系——TAT-DQA 这一栏只测精度，不测这些能力。

## 精度与硬件的边界

`colpali-engine` 默认的 sdpa 注意力在 MPS + FP16 下正常，但脚本原先显式指定的 `attn_implementation="eager"` 在该组合下产出**全 NaN** 向量（抽查的页向量 `578×128` 与查询向量 `39×128` 全为 NaN），直到打分阶段的有限性检查才暴露。改用 sdpa 后，同一页的 FP16 输出与 FP32 参考的 `absmax` 分别为 `0.3845` 与 `0.3844`，BF16 为 `0.3828`。脚本现在在每次编码后立即校验有限性，避免同类问题静默进入指标。

所有墙钟都在本地 MPS 上测得，**不能**与论文中 A100 / H100 的公开数字相比；ColQwen2 侧没有 API 账单，DeltaRAG 侧是既有归档，本轮也未核验云账单（`account_invoice_verified: false`）。

## 复现与证据

工作目录需位于独立基线环境一侧，模型从本地 Hugging Face 缓存读取（4.6 GB）。

```bash
BASELINE=/Users/cary/Desktop/Fun/deltarag-baselines
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  "$BASELINE/.venv/bin/python" benchmarks/run_colpali_baseline.py --dry-run
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  "$BASELINE/.venv/bin/python" benchmarks/run_colpali_baseline.py --execute --dataset exp3 --batch-size 4
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  "$BASELINE/.venv/bin/python" benchmarks/run_colpali_baseline.py --execute --dataset tatdqa --batch-size 4
"$BASELINE/.venv/bin/python" benchmarks/plot_research_closeout.py visual benchmarks/evidence/exp-baselines-colpali-2026-12-09
"$BASELINE/.venv/bin/python" benchmarks/plot_research_closeout.py tatdqa benchmarks/evidence/exp-baselines-colpali-2026-12-09
.venv/bin/python -m pytest -q tests/test_colpali_baseline_dry_run.py
```

[干跑核查](../benchmarks/evidence/exp-baselines-colpali-2026-12-09/dry-run.json) · [Exp 3 逐题结果](../benchmarks/evidence/exp-baselines-colpali-2026-12-09/exp3.json) · [Exp 3 对照数值](../benchmarks/evidence/exp-baselines-colpali-2026-12-09/comparison.json) · [Exp 3 矢量图](../benchmarks/evidence/exp-baselines-colpali-2026-12-09/page_recall_comparison.pdf) · [TAT-DQA 逐题结果](../benchmarks/evidence/exp-baselines-colpali-2026-12-09/tatdqa.json) · [TAT-DQA 对照数值](../benchmarks/evidence/exp-baselines-colpali-2026-12-09/comparison_tatdqa.json) · [TAT-DQA 矢量图](../benchmarks/evidence/exp-baselines-colpali-2026-12-09/tatdqa_comparison.pdf) · [SHA-256 清单](../benchmarks/evidence/exp-baselines-colpali-2026-12-09/manifest.json) · [DeltaRAG TAT-DQA 归档](../benchmarks/evidence/full-retrieval-2026-12-06/tatdqa/)

## 可以写进论文的句子

> 在同一批 180 页、216 道冻结多模态查询上，ColQwen2 v1.0 的页级 MaxSim 检索取得 Recall@4 81.10%、nDCG@5 67.70%；它在文本搜图与图搜图上分别高出 DeltaRAG 页臂 12.5 与 16.0 个百分点，而 DeltaRAG 在图文联合 RRF 上高 4.1 个百分点。在 ViDoRe TAT-DQA 全量（277 页、1,663 题）上，ColQwen2 取得 Recall@4 88.3%、nDCG@5 80.6%，高出 DeltaRAG 精排臂 10.0 与 8.0 个百分点，说明密集财报页上的页级多向量 MaxSim 仍是单向量页嵌入的上限参照。三条路线都不使用生成式调用。

## 不要写进论文的句子

> ColQwen2 在本任务上全面优于 DeltaRAG，或 879.3 s 的索引时间代表其在 GPU 上的成本。两种方法的候选集与输出单位完全一致，Recall@4 可直接互比而不需说明边界。TAT-DQA 的延迟差异说明 ColQwen2 的效率比 DeltaRAG 高 295 倍。该基准已覆盖多语言与扫描件噪声。
