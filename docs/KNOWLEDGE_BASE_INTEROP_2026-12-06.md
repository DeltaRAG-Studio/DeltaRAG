# DeltaRAG 知识库互操作

调研日期 2026-12-06。公开生态目前没有一个同时规定知识库存储、检索、工具和权限的通用标准。DeltaRAG 保留现有检索模型，通过以下接口供外部系统接入。

| 规范 | 作用 | DeltaRAG 支持范围 |
| --- | --- | --- |
| [Open Knowledge Format v0.3](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md) | 用 Markdown 目录与 YAML frontmatter 交换知识 | 文本文档及概念导入、JSON 或 ZIP 导出 |
| [Model Context Protocol](https://modelcontextprotocol.io/specification) | 发现和调用工具，访问上下文 | 现有 `deltarag-mcp` 工具服务。多工作区服务可用带作用域的 HTTP 工具 API |
| [NLWeb v0.55](https://github.com/nlweb-ai/website/blob/main/NLWEBSPEC.md) | 用自然语言查询站点并返回结构化对象 | 同步 `list` 查询，返回 Schema.org DigitalDocument |
| [OpenAI Vector Store Search](https://developers.openai.com/api/reference/resources/vector_stores/methods/search) | 文件检索 API 的请求与响应形状 | 单查询检索，支持 DeltaRAG 的 `lineage_ids` 过滤 |

`GET /api/v1/interop/manifest` 无需登录，返回接口地址和支持范围。其余接口接受当前工作区会话或具备对应作用域的工作区 API Key。

## OKF 文档交换

- `GET /api/v1/interop/okf/{collection}` 返回 bundle 文件名和内容的映射。加 `?format=zip` 下载可解压到本地的 OKF 目录。需要 `docs:read`。
- `POST /api/v1/interop/okf/{collection}/import` 接受 `{"files":{"concepts/note.md":"---\ntype: note\n---\n正文"}}`。需要 `ingest:write`。可以在自己的工作区新建目标知识库。
- 导入读取 UTF‑8 Markdown 概念，保留正文和标题，按 `x-deltarag-external-id`、旧版 `external_id` 或文件路径识别文档。索引、日志、隐藏路径及缺少有效 `type` 的条目会跳过。
- 导出使用当前活跃版本的文本层。纯视觉文档只带索引说明，原始二进制附件、完整历史、权限和 OKF 可执行计算的语义不包含在文本交换中。

## 查询适配

- `POST /api/v1/interop/ask` 接受 `{"query":{"text":"查找更新记录"},"collection":"default","prefer":{"mode":"list"}}`。同时保留 `GET ?query=…&collection=…`。同步返回 `_meta` 和 `results`。目前仅支持 `list` 模式，不提供流式会话或 `/await`。
- `POST /api/v1/interop/openai/vector_stores/{collection}/search` 接受 `{"query":"查找更新记录","max_num_results":10}`，返回 OpenAI 检索页形状。这个地址需由客户端显式配置。查询改写、自定义 ranker、向量库管理及文件上传使用各自的平台接口。
