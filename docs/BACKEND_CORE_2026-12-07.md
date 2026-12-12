# DeltaRAG 后端改造与对接说明

## 安全修复

| 优先级 | 入口 | 行为 |
| --- | --- | --- |
| P0 | `assert_collection_access` | 知识库不存在时，写入必须通过工作区写权限校验。已有库继续支持单库写授权。 |
| P0 | `POST /api/v1/collections/{name}/documents/upsert-text`、`upsert-file`、`upsert-file-async`、`DELETE /api/v1/collections/{name}/documents/{external_id}`、`POST /api/v1/collections/{name}/seed-demo` | Demo 写请求返回 403。文件大小超过 100 MiB 返回 413。编辑器图片与 HTTP 工具、MCP 的文档写入口也受 Demo 限制。 |
| P0 | PostgreSQL → Qdrant | 按 `collections.embedding_dim` 选择向量，去掉 1024 维 PG 列的补零后再写入 Qdrant。全局嵌入和模型档案设置、建库均校验 PostgreSQL 的 1024 维上限。 |
| P0 | `GET /api/v1/system/infrastructure`、`GET /api/v1/system/health?probe=true` | 使用现有平台设置鉴权。已初始化系统的匿名请求返回 401，权限不足返回 403。裸 `/health` 不触发模型探测，保留匿名访问。基础设施响应仍按 `id/name/active/mode/endpoint` 返回，`endpoint` 只展示协议和主机端口，无法安全解析时为空。 |
| P0 | `GET /blobs/{blob_path}` | 文档分块和编辑器图片检查活动工作区和单库读权限，无权访问返回 404。SVG 限定 `Content-Security-Policy: default-src 'none'; sandbox` 和 `X-Content-Type-Options: nosniff`。 |
| P1 | ParadeDB BM25、SQLite BM25、PostgreSQL 时间旅行 | ParadeDB 把查询词作为字面量提交。活跃词法通道失败时保留其余结果，报告 `degradations[].code = "lexical_search_failed"`。SQLite BM25 和 PostgreSQL PIT 词法查询的出站列排除向量。 |
| P1 | `scripts/deploy.sh --full`、CAS、基础设施探测 | Full 启用 `enterprise` profile 和 Qdrant、RustFS S3、Redis 后端。RustFS、Qdrant 探测关闭环境代理，头像及对话附件的同步 CAS 写入在线程中执行。 |
| P1 | `POST /api/v1/auth/password-reset/confirm` | 错码累计五次后此码作废，正确码也须重新申请。禁用账号返回 403。重发冷却保留。注册策略提示使用 `platform administrator`。 |
| P1 | Demo 限流 | `DELTARAG_TRUSTED_PROXY_IPS` 接受逗号分隔的直连代理 IP。只对信任对端解析转发头，从 XFF 右端跳过信任代理。Uvicorn 保留直接对端供应用校验。 |
| P1 | `GET /api/v1/system/mcp-config`、`POST /api/v1/collections/{name}/search-multimodal` | 工具清单包含第八项 `routed_search`，需要 `search:read`。省略多模态表单的 `fusion_mode` 时读取当前 `engine.default_fusion_mode`，初始值为 `potas`。 |

## Jina

嵌入和重排的 `provider` 均可填写 `"jina"`。平台设置、模型档案和 Provider Key Pool 支持原生 Jina。全局设置通过 `GET/PUT /api/v1/system/settings` 读取和写入，连通性走 `POST /api/v1/system/settings/test-connection`。

```json
{
  "embedding": {
    "provider": "jina",
    "model": "jina-embeddings-v4",
    "base_url": "https://api.jina.ai/v1",
    "dimensions": 1024,
    "supports_vision": true
  },
  "reranker": {
    "provider": "jina",
    "model": "jina-reranker-m0",
    "base_url": "https://api.jina.ai/v1",
    "supports_vision": true
  }
}
```

`base_url` 可使用默认服务地址、带 `/v1` 的服务根路径或完整的角色端点。省略密钥时，官方 HTTPS 端点读取 `JINA_API_KEY`。显式 `api_key` 加密保存，读取时返回掩码与来源。模型档案使用相同的字段，并附 `role`（`embedding` 或 `reranker`）和可选 `id`、`label`。Probe 请求包含 `role/provider/model/base_url`，嵌入可附 `dimensions`，成功返回真实维度。

| 角色 | 模型 | 输入 |
| --- | --- | --- |
| 嵌入 | `jina-embeddings-v4` | 文本、图像，项目默认 1024 维 |
| 嵌入 | `jina-embeddings-v3` | 多语种文本 |
| 重排 | `jina-reranker-m0` | 文本、图像 |
| 重排 | `jina-reranker-v3.5`、`jina-reranker-v3`、`jina-reranker-v2-base-multilingual` | 多语种文本 |

嵌入批处理使用 `retrieval.passage`，查询使用 `retrieval.query`，两者请求归一化向量。重排返回索引与相关性分数，带 `top_n`，关闭远端文档回传。Jina 用量按响应采集，估算单价为每百万输入 token 0.05 美元。[Jina API](https://api.jina.ai/docs) · [Jina 重排模型](https://jina.ai/reranker/)

## Docker 宿主机模型

Full、Lite 和 Transition 注入 `host.docker.internal:host-gateway`。vLLM、Ollama 和 OpenAI-compatible 访问本地或私网端点时关闭环境代理。容器内启用本地模型访问时，回环地址遇到 `ConnectError` 后保留路径、端口和请求内容，重试宿主机网关一次。两次连接失败会建议检查宿主机监听地址和网关。设置探测、发现模型和对话流复用此逻辑。Demo 不注入宿主机网关。

## Lab

`GET/PUT /api/v1/system/settings` 的 `lab` 对象保存于 `runtime_config`。各字段需要 JSON 布尔值。PUT 支持局部更新，省略的字段保留已有值。写入沿用平台管理员权限和部署管理员令牌。演示沙箱使用下列默认值，访客无法修改。

```json
{
  "lab": {
    "routed_retrieval_default": false,
    "historical_tree_boost_default": true,
    "async_ingest_pipeline": false,
    "tree_diff_change_routing": true,
    "rrf_visual_slot_reservation_no_rerank": true,
    "login_prism_stage": true
  }
}
```

| 字段 | 开启后的默认行为 |
| --- | --- |
| `routed_retrieval_default` | 默认文本检索和对话知识库搜索使用 blended。交替选取混排和目录分支证据，去重至 `top_k`。 |
| `historical_tree_boost_default` | PIT 检索省略 `historical_tree_boost` 时默认开启历史目录加权。显式 `false` 可以关闭。 |
| `async_ingest_pipeline` | 原 `upsert-file` 入口返回 HTTP 202 和 `IngestJobRecord`，轮询 `GET /api/v1/collections/{name}/ingest-jobs/{job_id}`。关闭时维持 HTTP 200 和 `DiffReceipt`，显式 `upsert-file-async` 始终使用队列。 |
| `tree_diff_change_routing` | `POST /api/v1/collections/{name}/retrieve` 的单文档 `timeline_diff` 或 `version_a/version_b` 触发 `selected_mode: "tree_diff"`。提供查询词时用版本目录与分块做词法排序，输出至 `top_k`。无查询词时返回完整结构变更。已有版本对比结果及对话比较工具也附上结构化变更。 |
| `rrf_visual_slot_reservation_no_rerank` | RRF 关闭精排时为有匹配信号的视觉候选预留最终名额。 |
| `login_prism_stage` | 登录页使用全屏棱镜视觉。平台管理员可切回经典双栏。 |

`section_changes` 包含 `lineage_id`、`external_id`、`version_a`、`version_b`、`total_changes`、`changes`。每项包含 `change_type`（`added/removed/moved/renamed/modified`）、`title`、`section_path`、可空 `previous_section_path/page_a/page_b` 及 `content_changed`。显式版本参数需要单文档选择器，时间戳约束请求可见的版本。系统默认的 `auto` 只有在显式提供章节路径时走纯目录检索，其余单篇长文档查询走 blended。

Exp 5 的七道冻结变更题使用离线解析与零上游调用复测，新路由在默认 `top_k=5` 下宏 F1 为 19.05%，4 题命中。原实验臂为 0%。其中两道正文同步改写的重命名题及一道跨页迁移题仍未命中。

## LivingDocBench

[基准规范](LIVINGDOCBENCH_SPEC.md) 定义六个维度和语料许可、哈希、标注质量门槛。注册表冻结 5 对、10 份 PDF，共 441 页，另有 4 组待扩充候选。离线运行重跑 Stage-0 和 Exp 5，在跨版本 F1 维度增加独立的 `deltarag_lab_tree_diff` 实验臂，并按清单 SHA-256 校验 Exp 6 现有证据。

## 本轮涉及文件

与工作区原有改动共存时，下列清单仅列本轮触及的文件。

| 路径前缀 | 文件 |
| --- | --- |
| 仓库根目录 | `docker-compose.yml`、`docker-compose.lite.yml`、`docker-compose.transition.yml`、`docker-compose.demo.yml`、`scripts/deploy.sh` |
| `src/deltarag/` | `auth.py`、`config.py`、`model_catalog.py`、`models.py`、`security.py` |
| `src/deltarag/engine/` | `change_retrieval.py`、`chat_engine.py`、`demo_mode.py`、`pricing.py`、`resource_scopes.py`、`retrieval.py`、`routed_retrieval.py`、`search_evidence.py`、`service.py`、`tree_diff.py` |
| `src/deltarag/interfaces/` | `api.py`、`deps.py`、`mcp_server.py`、`requests.py` |
| `src/deltarag/interfaces/routers/` | `auth.py`、`blobs.py`、`chat_stream.py`、`collections.py`、`documents.py`、`editor.py`、`identity.py`、`mcp_config.py`、`provider_keys.py`、`retrieval.py`、`settings.py`、`system.py`、`tool_search.py`、`tools.py` |
| `src/deltarag/providers/` | `factory.py`、`jina.py`、`key_pool.py`、`local_net.py`、`ollama.py`、`openai_compat.py`、`vllm.py` |
| `src/deltarag/storage/` | `adapters.py`、`postgres.py`、`qdrant_projection.py`、`sqlite.py` |
| `benchmarks/` | `fixtures/livingdocbench-v1-catalog.json`、`livingdocbench_registry.py`、`livingdocbench_scorecard.py`、`run_livingdocbench.py`、`run_stage0.py`、`stage0_corpus.py`、`exp5_delta.py`、`exp5_run.py`、`run_exp5_tree_vs_pageindex.py` |
| `docs/` | `BACKEND_CORE_2026-12-07.md`、`LIVINGDOCBENCH_SPEC.md` |
| `tests/` | `test_audit_security_fixes.py`、`test_deltarag_core.py`、`test_docker_local_vllm.py`、`test_jina_provider.py`、`test_lab_experimental_flags.py`、`test_livingdocbench_registry.py`、`test_ollama.py`、`test_qdrant_projection.py`、`test_rbac_and_infra.py`、`test_routed_retrieval.py` |
