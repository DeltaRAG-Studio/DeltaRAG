# DeltaRAG Benchmarks

[Exp 10 独立 AI 盲评结项](../docs/EXP10_CLOSEOUT.md) 汇总真实模型成本、按家族配对的目录树对照、三次快照重建、结构变更盲测及逐题结果。

[跨入口回放与成本计数](../docs/RETRIEVAL_RUNTIME.md) 记录单库与聊天检索的逐题对照。

## 可选回归验收

在仓库根目录执行 `uv sync --frozen --extra dev --extra postgres`，然后按需运行
`uv run --frozen python scripts/verify_optional.py <组名>`。每次只执行一组，缺少条件、跳过、
失败或用例数量变化均返回非零状态。常规离线套件仍允许按环境跳过。脚本不下载数据，不打印数据库连接串。

| 组名 | 用例数 | 运行条件 |
| --- | ---: | --- |
| powershell | 2 | PATH 中有 PowerShell 7 的 `pwsh`；只调用部署计划，不部署。CI 单独执行此组。 |
| pdf | 4 | `livingdocbench-v1-catalog.json` 中的 10 份文件，供 Exp 5、8、8b 离线回归使用。 |
| qasper | 1 | `qasper-weak-holdout/` 中至少一份与 `qasper_weak_holdout_pdf_sha256.json` 匹配的 PDF。 |
| nist | 1 | `livingdocbench-intake/` 中的 SP 800-63-3、SP 800-63-4；见 `livingdocbench-acquired-batch-2026-12-08.json`。 |
| sec | 1 | `livingdocbench-v2/sec/` 下的 5 对原始与修订文件；见 `livingdocbench-v2-sec-admitted-2026-12-09.json`。 |
| codex | 2 | 真实模型调用。显式设置 `DELTARAG_TEST_CODEX_BIN` 为已登录 CLI 的路径、`DELTARAG_RUN_DOCKER_TESTS=1` 和 `DELTARAG_TEST_POSTGRES_DSN` 为可创建临时库的独立测试实例。覆盖 SQLite 和 PostgreSQL。 |

清单在 `benchmarks/fixtures/`，数据放在 `benchmarks/datasets/`，按清单相对路径和 SHA-256 核对。
SEC 清单中的路径已包含 `datasets/`。只使用获准访问的原始数据，不提交本地文件或凭据。
Codex 组会发送测试图片和提示词并使用账号额度；其他组不调用 Codex。

## Studio v0.2.4

Studio 的 `/benchmark` 使用同一条产品检索链路，可运行内置文本用例、下载的 BEIR 数据集或带相关性标注的自定义 JSON。用 `run_core_baselines.py` 可复跑内置基线。全量 BEIR 对比需要官方语料和测试标注。 [Studio 基准测试 API 与部署说明](../docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)


本目录存放现有评测脚本与公开样本准备流程，并继续覆盖增量写入、时序一致性和视觉检索。

当前入口：

- `prepare_studio_samples.py` 准备 Studio 的 6 组公开样本（BEIR SciFact、NFCorpus、FiQA-2018、HotpotQA、ViDoRe TAT-DQA、NIST FIPS 203）。
- `run_stage0.py` 对比全量重建与增量写入。
- `run_update_scale.py` 测量同一修订在不同文档规模下的更新成本。
- `run_hotpot_shared.py` 在统一段落库中对比单跳、固定追查、按需追查和改写。输入 HotpotQA 官方 JSON 或 Hugging Face Rows 导出，指定本地 MiniLM 的 ONNX 权重与 tokenizer，并用 `--background` 传入共享背景集。
- `run_hotpot_fullwiki.py` 使用 Anserini 对完整的 HotpotQA FullWiki 段落索引做同样对照，单独读取 distractor 侧标注用于恢复官方支持句。需要 Java、Anserini 0.25.0 和 `beir-v1.0.0-hotpotqa.flat` Lucene 索引。
  使用 `--chain-comparison` 在固定两次检索时分别比较[联合重排和缺口追查](../docs/FULLWIKI_EVIDENCE_CHAIN_COMPARISON_2026-12-06.md)。
  使用 `--adaptive-holdout` 对照[单跳、固定两跳和联合重排后按需追查](../docs/FULLWIKI_ADAPTIVE_HOLDOUT_2026-12-06.md)。
  使用 `--gate-calibration` 追加[旧门槛与校准门槛的对照](../docs/FULLWIKI_GATE_CALIBRATION_2026-12-06.md)。
  使用 `--structured-holdout` 比较[多对象覆盖及角色到演员桥接](../docs/FULLWIKI_STRUCTURED_EVIDENCE_2026-12-06.md)。
  使用 `--role-alias-holdout` 复跑[角色名拼写、别名和 FullWiki 混合题](../docs/FULLWIKI_ROLE_ALIAS_2026-12-06.md)。
- `run_public_weak_layout.py` 在隔离的 SQLite 库中对照字段定位和混排阅读顺序。输入 [公开文档清单与人工标注](fixtures/public_weak_layout.json) 对应的 PDF 目录，两臂均使用同一 MiniLM。复跑参数、样本边界与实测数据见[公开检索对照](../docs/PUBLIC_RETRIEVAL_FOLLOWUP_2026-12-06.md)。
- `run_qasper_mixed.py` 从 QASPER 官方测试集提取可与原始 arXiv PDF 对齐的证据，在各题所属文档内对照自动标题推断。文档列表和验证结果见[本轮复测](../docs/PUBLIC_FULLWIKI_AND_WEAK_LAYOUT_2026-12-06.md)。

仍在跟踪的评测维度：
- **增量写入效率**：重算跳过率（Reuse Ratio）、端到端更新延迟、写入 LLM Token 消耗（对比 LightRAG / Graphiti / PageIndex）。
- **时序与版本一致性**：`Zero-Stale Rate`（过期条款误召回率）、`Temporal Precision@k`、`Version-Diff F1`。
- **视觉与多模态检索**：复杂图表/表格修订（含单数字变更与页码顺延压力测试）下的 `nDCG@5` 与 `Recall@10`。
- **索引长周期稳定性**：高频删改下热表 HNSW 召回保持率与 Churn-Aware Compaction 收益。

## 查询意图分路实验

在检索请求中传入 `"intent_routing": true`，可对已限定到单篇文档的自动文本检索试用分路。精确章节定位使用可见目录，正文查询使用混合检索。混合问题会返回两路结果，评测脚本用倒数排名融合合并引文。原有自动路由作为配对对照，跨版本差分题沿用原实验路径。

```bash
uv run --no-sync python benchmarks/run_exp5_tree_vs_pageindex.py \
  --mode offline --intent-routing --scaling-sizes 1 --scaling-queries 1 \
  --output-dir "$(mktemp -d /tmp/deltarag-intent.XXXXXX)"
```

输出包含逐题所走路由、页级召回、章节命中及延迟。离线模式使用模拟模型，适合回归验证。检索质量结论需要真实模型和独立留出文档。

## BEIR 和 ViDoRe 检索基准

同条件全量脚本在 SciFact 的 5,183 篇文档和 300 条查询、NFCorpus 的 3,633 篇文档和 323 条查询上运行 BM25、Dense、RRF、PoTAS 和 PoTAS + 精排。TAT-DQA 使用 277 页和 1,663 条查询，直接索引页图像，比较 PoTAS 有无视觉精排。每道题的两组 PoTAS 结果共享候选池。逐题排名和相关性标注用于配对 bootstrap。 [基准报告](BENCHMARK_REPORT.md)

先配置真实嵌入和重排模型。托管模型可能计费。已有 ViDoRe 全量索引时，可以向全量脚本额外传入 `--visual-index benchmarks/runs/vidore_official/tatdqa_full`，脚本会校验页图像字节、文档 ID 和嵌入模型后再复用索引。每个输出目录由一个进程写入。用同一条命令重启可继续处理未完成的文档和查询。

```bash
uv run python benchmarks/download_benchmarks.py
DELTARAG_FULL_RUN=benchmarks/runs/full-retrieval
for dataset in scifact nfcorpus tatdqa; do
  uv run python benchmarks/run_full_retrieval.py "$dataset" --output "$DELTARAG_FULL_RUN/$dataset"
done
uv run python benchmarks/summarize_full_retrieval.py "$DELTARAG_FULL_RUN"
```

2026-12-06 的三组全量实验已归档。共 2,286 道测试题，包含各配置的排名、相关性标注、共享候选和配对置信区间。统计可直接从压缩归档重算，无需模型调用。 [完整汇总](evidence/full-retrieval-2026-12-06/summary.json)

```bash
uv run python benchmarks/summarize_full_retrieval.py benchmarks/evidence/full-retrieval-2026-12-06
```

历史 BEIR 消融、ViDoRe 子集及 Markdown 增量实验由 `run_benchmarks.py` 复跑。历史 JSON 的 `v2_embed_calls_saved_pct` 来自插入片段计数，实际 API 请求量需要独立计量。 [历史实验汇总](evidence/2026-12-04-main.json) · [历史 ViDoRe 全量无精排汇总](evidence/tatdqa-full-fast.json)

## DeltaRAG Alpha 阶段 0

`run_stage0.py` 在隔离的 SQLite 环境对比文档全量重建、全量解析加向量缓存、现有增量写入。默认语料可离线生成，`--public` 可追加固定哈希的公开 PDF 修订版。详见 [阶段 0 验收口径与复跑命令](../docs/STAGE0_ACCEPTANCE.md)。

首轮基线、失败用例及后续优先级见 [2026-12-05 阶段 0 基准报告](../docs/STAGE0_BASELINE_2026-12-05.md)。

## DeltaRAG Alpha 阶段 1

`run_update_scale.py` 测量固定 PDF 修订在不同同库文档数下的更新工作量、端到端耗时和版本快照一致性。见 [实验结果与复跑命令](../docs/STAGE1_UPDATE_SCALE_2026-12-05.md)。

## Deployment versions

To reproduce a benchmark against a specific published image, use
`sh scripts/deploy.sh --upgrade --version v0.2.4` with the original port and data
directory. Add `--full` for an existing Full deployment. To compare a Lite site
after a component transition, use
`sh scripts/deploy.sh --lite-to-full --components postgres,qdrant,redis`.
Record the chosen components, version, and retrieval backend with the results.
