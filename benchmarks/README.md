# DeltaRAG Benchmarks

本目录存放现有评测脚本与公开样本准备流程，并继续覆盖增量写入、时序一致性和视觉检索。

当前入口：

- `prepare_studio_samples.py` 准备 Studio 的 6 组公开样本（BEIR SciFact、NFCorpus、FiQA-2018、HotpotQA、ViDoRe TAT-DQA、NIST FIPS 203）。
- `run_stage0.py` 对比全量重建与增量写入。
- `run_update_scale.py` 测量同一修订在不同文档规模下的更新成本。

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
