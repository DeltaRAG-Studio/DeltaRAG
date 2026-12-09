# RAGFlow 增量更新边界（文献核对，未部署）

核对日期 2026-12-09。没有启动 RAGFlow，没有跑检索分数。下面每条都标了来源。不支持的双时态查询记为 N/A，不记成 0%。

## 对照

| 问题 | 从公开材料能确定的边界 | 来源 |
| :--- | :--- | :--- |
| 增量是不是只做文件级重同步 | 外部数据源曾经只按解析配置做任务摘要，内容变了也不重新分块。PR 12918 把 `content_hash` 和大小放进摘要，更新过的文档会重新分块。这是整篇 blob 变化后的重解析，不是在未改动的页上跳过解析。 | [PR 12918](https://github.com/infiniflow/ragflow/pull/12918)（2026-03-06 合并） |
| 块级哈希复用 | 1.0 写路径用内容、模型和关键配置派生块标识，相同内容的重跑直接命中缓存，写入是覆盖而不是追加。更早的 Python 执行器把块 id 设为 `xxhash(content_with_weight + doc_id)`。同一文档里相同文本会合成一个 id。 | [RAGFlow 1.0 重建说明](https://ragflow.io/blog/rewriting-a-million-lines-of-code-in-go-the-ragflow-1.0-rebuild)（2026-11-16）；[task_executor.py](https://github.com/infiniflow/ragflow/blob/ee520008/rag/svr/task_executor.py) |
| 双时态 `(valid_time, tx_time)` | 没有在文档块上看到这组轴。1.0 的记忆抽取提示里有 `valid_at` / `invalid_at`，那是抽取事实的事件时间，不是申报或文档版本的有效时间与事务时间。数据集和块的版本历史出现在 PR 22520，说明里写了社区版 stub，并且按提交时间回放，不是按「当时已知」隔离未来版本。 | [1.0 发布说明](https://ragflow.io/blog/announcing-ragflow-1.0-beyond-rag-toward-an-agent-native-database)；[memory.go](https://github.com/infiniflow/ragflow/blob/53afc323/internal/service/memory.go)；[PR 22520](https://github.com/infiniflow/ragflow/pull/22520)（2026-11-19 合并） |
| 预约生效 | 公开材料里没有看到 `valid_from` 晚于提交时刻、查询在生效前必须看不见新块的文档契约。1.0 写的是编译产物在新版本生成完成前继续提供旧产物，这是写入可见性，不是预约生效。 | [1.0 发布说明](https://ragflow.io/blog/announcing-ragflow-1.0-beyond-rag-toward-an-agent-native-database) |
| 零 LLM 入库 | 1.0 的缓存设计假定首次解析会调用模型，未变的块在重跑时不再调用。这不是「入库路径不使用生成模型」。 | [重建说明](https://ragflow.io/blog/rewriting-a-million-lines-of-code-in-go-the-ragflow-1.0-rebuild) |

## 可以写进论文的句子

RAGFlow 1.0 的公开写路径按内容派生块标识，并用内容哈希触发数据源更新后的重新分块。公开材料没有把文档块放在 `(valid_time, tx_time)` 上，也没有给出预约生效的查询契约。本次没有部署 RAGFlow，上表不是实测分数。

## 不要写进论文的句子

不要写 RAGFlow 不支持增量，也不要把它的块 id 去重写成和 DeltaRAG 一样的双时态隔离。不要把记忆事实的 `valid_at` 写成文档版本的有效时间。不要把未部署的系统记成 0% 的时态准确率。
