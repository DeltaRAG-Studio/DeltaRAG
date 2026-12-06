# 检索降级与就绪状态

日期：2026-12-06

## 为什么需要它

此前检索在模型不可用时是**静默降级**的：查询嵌入抛错只被记录成日志，向量维度不匹配直接把稠密通道置空，精排报错回退到融合顺序。调用方（MCP Agent、Studio、外部集成）只能看到 `hits: []`，无法判断「知识库确实没有这段内容」还是「模型挂了 / 向量还没写完」。Agent 因此会给出「知识库中未找到相关内容」这种错误结论。

本次改动把每一条降级路径变成响应里的显式字段。

## 响应字段

`SearchResponse`（REST `/api/v1/collections/{name}/search`）新增：

| 字段 | 取值 | 含义 |
| --- | --- | --- |
| `result_status` | `ok` / `empty` / `degraded_empty` / `not_ready` | 命中、确实无命中、通道被降级导致空、索引尚未就绪 |
| `vector_readiness` | `ready` / `partial_pending` / `failed_chunks` / `mixed` / `unknown` | 活跃分块的嵌入就绪度，区分文本与视觉 |
| `channels` | `dense_text` / `dense_visual` / `lexical` / `tree` | 各召回通道在融合前贡献的候选数 |
| `degradations[]` | `{code, severity, detail}` | 本次查询实际走的降级路径 |
| `chunk_counts` | `ready_text`, `pending_visual_region`, ... | 按状态与模态统计的活跃分块数 |

`index_freshness` 保留原语义（`ready` / `partial_pending`），由同一个计数派生。

MCP 的 `search_latest`、`time_travel_search` 在输出中增加 `retrieval_health` 块；当 `result_status` 为 `degraded_empty` 或 `not_ready` 时附带 `hint`，提示工具调用方「空结果不代表知识库没有该内容，应重试或如实说明降级」。Studio 的工具卡片沿用同一份 JSON。

## 降级代码

| code | 触发条件 | 行为 |
| --- | --- | --- |
| `query_embedding_failed` | 查询嵌入抛错 | 稠密与目录通道跳过，仅词法召回 |
| `query_embedding_dimension_mismatch` | 查询向量维度 ≠ 知识库绑定维度 | 该库稠密通道跳过 |
| `query_image_unsupported` | 带图查询但嵌入模型不支持视觉 | 丢弃图像，只嵌入文本 |
| `visual_vectors_pending` | 存在待嵌入的 `visual_region` 分块 | 图块暂时不可召回 |
| `visual_vectors_failed` | 视觉分块嵌入失败 | 仅能通过图注等文本命中 |
| `text_vectors_pending` / `text_vectors_failed` | 文本分块待嵌入 / 失败 | 信息级提示，词法仍可用 |
| `tree_boost_unavailable` | 启用目录加权但缺少查询向量 | 跳过目录软加权 |
| `rerank_failed` | 精排模型抛错 | 回退到融合顺序，`rerank_score` 为空 |
| `rerank_image_unsupported` | 带图查询但精排模型不支持视觉 | 忽略图像，按文本精排 |
| `visual_candidates_unranked` | 候选含图块但精排模型无视觉 | 图块只按文本参与精排 |
| `index_empty` | 活跃分块为 0 | 明确「索引为空」而非无命中 |

## 状态判定

```
hits > 0                                   -> ok
hits = 0 且 total_chunks = 0                -> empty（附 index_empty）
hits = 0 且 ready_chunks = 0 且 total > 0   -> not_ready（等嵌入完成）
hits = 0 且有移除通道的 warning              -> degraded_empty
其余                                        -> empty
```

`degraded_empty` 与 `not_ready` 是给调用方的**重试信号**；`empty` 才是可以放心回答「没有这段内容」的情况。

## 回归覆盖

`tests/test_retrieval_degradation.py`：

- 嵌入失败：词法仍返回手册内容，`channels.dense_text == 0`、`tree_boost_unavailable` 同时出现。
- 维度不匹配（256d 查询 vs 1024d 库）：显式记录，且不影响词法通道。
- 纯文本模型接收图片：图像被丢弃且记录 `query_image_unsupported`。
- 全部分块 `PENDING` + 无词法重叠查询：`not_ready` 而非 `empty`。
- 精排失败：命中保留、`rerank_score` 为空、记录 `rerank_failed`。
- 联邦检索：跨库聚合 `result_status`、通道计数与去重后的降级列表。

全量：`176 passed, 10 skipped`。
