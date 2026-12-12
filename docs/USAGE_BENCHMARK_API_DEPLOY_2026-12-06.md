# 用量、基准测试、工具 API 与轻量部署

## 用量

`/usage` 默认打开个人视图，工作区管理员可以切换到工作区汇总。时间范围按 UTC 自然日计算。页面按来源、模型、成员和日期汇总。当前记录对话各轮、标题和追问生成、编辑辅助、查询与入库嵌入、目录向量、重排、基准运行和模型连接测试。

模型回传 token 数时使用提供商数值。缺少 token 数时使用字符估算，多模态输入另计图像估算，估算调用占比以事件数计算。命中向量缓存时没有模型调用，因此不会重复计量。API Key 调用归到该密钥，异步入库任务会持久化发起者信息。部署前的历史消耗不会自动回填。

`GET /api/v1/usage/summary?days=30&scope=me` 返回 `totals`、`estimated_share`、`by_source`、`by_model`、`by_user` 和 `by_day`。普通成员只读取本人数据。具备 `usage:read` 的工作区密钥可以读取该工作区汇总。

## 基准测试

`/benchmark` 使用产品检索链路建库和查询，按文档去重，最多从 50 个结果片段提取文档排名。nDCG@10 使用 BEIR 的 trec_eval 线性增益，另显示 MRR@10、Recall@5/10 和检索延迟 P50/P95。展开单题可查看各召回通道、降级原因、命中的文档和排序分数。评测覆盖检索阶段。答案忠实度与回答质量需要生成结果及对应的评审指标。 [BEIR 论文](https://arxiv.org/pdf/2104.08663#page=7) · [trec_eval](https://github.com/usnistgov/trec_eval/blob/main/m_ndcg_cut.c) · [Ragas 指标](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/)

| 数据集 | 可复现的对比 |
| --- | --- |
| DeltaRAG Core，10 篇文档和 12 题 | 同语料实跑 LlamaIndex BM25，nDCG@10 为 1.0000。Haystack InMemoryBM25 为 0.9385。复跑见下方命令 |
| BEIR SciFact、NFCorpus 和 FiQA | 校验官方全量语料及测试集文件的 SHA-256 后，显示论文中 BM25、DPR、ColBERT 和 BM25 + Cross-Encoder 的 nDCG@10 |
| BEIR 抽样与自定义 JSON | 只显示当前评测成绩与检索过程 |

```bash
uv run --with llama-index-retrievers-bm25==0.9.0 --with haystack-ai==3.5.0 python benchmarks/run_core_baselines.py
uv run python benchmarks/download_benchmarks.py
```

[阶段 0 报告](STAGE0_BASELINE_2026-12-05.md)测增量写入与双时态正确性。[行业基准报告](../benchmarks/BENCHMARK_REPORT.md)包含真实模型的抽样检索和视觉检索记录。两份报告的成绩保留原评测口径。

页面接受如下 JSON 作为自定义评测。每题需提供至少一条正相关标注，标注文档 ID 必须出现在语料中。

```json
{
  "documents": [
    {"external_id": "guide", "title": "部署指南", "content": "轻量模式使用 SQLite。"}
  ],
  "queries": [
    {"query": "轻量模式用什么数据库？", "qrels": {"guide": 2}}
  ]
}
```

`POST /api/v1/benchmark/runs` 创建运行，`GET /api/v1/benchmark/runs/{run_id}` 查询进度和结果。上传自定义数据时设置 `dataset: "custom"` 并把文件内容放在 `custom_dataset`。内置与自定义语料使用隔离的临时知识库。全量 BEIR 会使用当前配置的模型处理整个语料，耗时与用量随数据和模型变化。

在基准测试页的左上角选择知识库，再选「评测当前知识库」，上传仅包含 `queries` 的 JSON。用 `qrels` 标记该库内的有效文档 ID 和相关性等级。HTTP 调用使用 `dataset: "knowledge_base"`、`collection` 和 `queries`。评测直接读取该库现有索引；自定义数据和现有知识库的结果仅对发起者可见。运行结果保存在服务进程内，重启后需要重新运行。

## HTTP 工具和密钥

`/settings/api` 仅向当前工作区管理员开放密钥管理。明文只显示一次，后端只存摘要，吊销立即生效。密钥绑定一个工作区，作用域独立于管理员会话。多库检索须列出具体知识库名称。

| 接口 | 作用域 |
| --- | --- |
| `GET /api/v1/tools` | 任意有效密钥，可查看当前密钥能调用的工具 |
| `GET /api/v1/tools/collections` | `docs:read`，列出当前工作区内该密钥可读的知识库 |
| `GET /api/v1/tools/files` | `docs:read`，列出指定知识库的文档，支持 `limit` / `offset` 分页 |
| `POST /api/v1/tools/search` | `search:read` |
| `POST /api/v1/tools/time-travel` | `time_travel:read` |
| `GET /api/v1/tools/documents`、`GET /api/v1/tools/compare-versions` | `docs:read` |
| `GET /api/v1/tools/tree` | `tree:read` |
| `POST /api/v1/tools/ingest-text`、`POST /api/v1/tools/ingest-file` | `ingest:write` |
| `DELETE /api/v1/tools/documents` | `docs:delete`；硬删除参数 `hard_delete=true` 单独需要 `docs:purge` |
| `POST /api/v1/tools/web-fetch` | `web:fetch` |
| `POST /api/v1/tools/benchmark`、`/api/v1/benchmark/*` | `benchmark:run` |

## Docker 轻量部署

### Linux

安装 Docker Engine 和 Docker Compose 插件后，在仓库根目录运行。用 `docker info` 确认当前用户可连接 Docker 服务。 [Docker 安装文档](https://docs.docker.com/compose/install/)

```sh
docker compose version
sh scripts/deploy.sh
sh scripts/deploy.sh --status
```

如果 DeltaRAG 跑在远程 Linux 服务器上，可在本机通过 SSH 转发默认端口，然后访问 `http://127.0.0.1:8080`。

```sh
ssh -N -L 8080:127.0.0.1:8080 user@server
```

### macOS、Git Bash 或 WSL

```sh
./scripts/deploy.sh
./scripts/deploy.sh --port 9090
./scripts/deploy.sh --status
```

### Windows PowerShell

```powershell
.\scripts\deploy.ps1
.\scripts\deploy.ps1 -Port 9090
.\scripts\deploy.ps1 -Status
```

脚本使用 Docker Compose v2 的健康检查等待 API 就绪。轻量项目名为 `deltarag-lite`，默认只启动一个容器，在 `127.0.0.1:8080` 同源提供 Studio 和 API。SQLite 和附件默认写到 `./data/lite`，支持 `DELTARAG_DATA_DIR` 覆盖。首次注册时把数据目录下的 `.bootstrap-token` 填进初始化表单，也可以预先提供 `DELTARAG_BOOTSTRAP_TOKEN`。

原有企业部署使用 `--full` 或 `-Full`。并行运行轻量和企业模式时设置不同端口。停止命令移除对应项目的容器，保留数据目录。
