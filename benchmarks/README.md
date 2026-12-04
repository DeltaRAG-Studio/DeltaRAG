# DeltaRAG Benchmarks (Placeholder)

本目录预留用于后续科研评测与 `Delta-ViDoRe` 动态多模态基准实验。

计划覆盖的评测维度：
- **增量写入效率**：重算跳过率（Reuse Ratio）、端到端更新延迟、写入 LLM Token 消耗（对比 LightRAG / Graphiti / PageIndex）。
- **时序与版本一致性**：`Zero-Stale Rate`（过期条款误召回率）、`Temporal Precision@k`、`Version-Diff F1`。
- **视觉与多模态检索**：复杂图表/表格修订（含单数字变更与页码顺延压力测试）下的 `nDCG@5` 与 `Recall@10`。
- **索引长周期稳定性**：高频删改下热表 HNSW 召回保持率与 Churn-Aware Compaction 收益。
