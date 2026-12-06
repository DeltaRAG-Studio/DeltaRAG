# DeltaRAG Benchmarks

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

## DeltaRAG Alpha 阶段 0

`run_stage0.py` 在隔离的 SQLite 环境对比文档全量重建、全量解析加向量缓存、现有增量写入。默认语料可离线生成，`--public` 可追加固定哈希的公开 PDF 修订版。详见 [阶段 0 验收口径与复跑命令](../docs/STAGE0_ACCEPTANCE.md)。

首轮基线、失败用例及后续优先级见 [2026-12-05 阶段 0 基准报告](../docs/STAGE0_BASELINE_2026-12-05.md)。

## DeltaRAG Alpha 阶段 1

`run_update_scale.py` 测量固定 PDF 修订在不同同库文档数下的更新工作量、端到端耗时和版本快照一致性。见 [实验结果与复跑命令](../docs/STAGE1_UPDATE_SCALE_2026-12-05.md)。
