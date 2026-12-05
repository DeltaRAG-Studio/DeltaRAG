# 模型池、模型大全与知识库级模型绑定

本轮把「一个部署只能有一套全局模型」改成「一套模型池 + 按知识库绑定」，并新增可联网更新的模型大全。默认角色配置保持兼容：未绑定模型档案的知识库继续跟随全局默认。

## 模型池（设置 → 模型服务）

`model_profiles` 存在于运行时设置中，密钥与其它供应商密钥一样用 Fernet 主密钥加密，接口只返回掩码。每条档案包含：

| 字段 | 说明 |
| --- | --- |
| `role` | `embedding` / `reranker` / `llm` |
| `provider` / `model` | 供应商适配器与真实模型 ID |
| `base_url` / `api_key` | 可来自不同供应商；`ollama` 不需要密钥 |
| `dimensions` | 嵌入模型输出维度，写入知识库并决定向量列宽 |
| `supports_vision` | 是否支持图像输入；多模态知识库的硬性条件 |
| `supports_thinking` | 对话模型是否支持思考模式，供界面提示与选择 |
| `context_window` | 上下文长度，用于界面提示与模型对比 |
| `batch_size` / `top_n_candidates` / `timeout_seconds` | 该模型专属的调用参数 |

池中的档案可以测试连通性、编辑、删除、设为该用途的默认模型。删除仍被已建索引知识库引用的档案会被拒绝，必须先清空或改绑。

对话链路按 `model` 反查档案，因此同一会话可以在不同供应商的模型之间切换；`dashscope` 档案会自动使用 `compatible-mode` 地址。

## 模型大全

`GET /api/v1/system/model-catalog` 合并两类数据：

1. **内置精选库**：嵌入维度与重排能力无法从通用目录获取，内置库手工维护（Qwen3-VL、BGE、E5、Jina、OpenAI、Gemini、Voyage、Cohere 等），并带维度、视觉与上下文信息。
2. **实时目录**：`https://models.dev/api.json`（上下文、输入模态、reasoning、发布日期、供应商 API 地址）与 `https://openrouter.ai/api/v1/models`。

实时结果在进程内缓存 6 小时，可显式 `?refresh=true` 强制更新；任一外部源失败都自动退回内置库，并返回具体失败原因。目录条目保留真实模型 ID（`model_id`），加入模型池时默认以 OpenAI 兼容适配器指向供应商 API 地址，用户再补填密钥即可。

## 知识库级绑定

`collections` 新增 `embedding_profile_id`、`rerank_profile_id`、`rerank_provider`、`rerank_model`、`requires_vision`。创建知识库时可指定嵌入/重排档案与维度；`/kb` 卡片展示当前嵌入模型与维度、重排模型、多模态与「模型已固化」状态。

不变量：

- **嵌入模型与维度一旦写入向量即不可更改**。`PATCH /collections/{name}` 在 `has_vectors` 为真时拒绝对嵌入档案或维度的修改，返回 409 并提示清空重建。
- **重排模型可随时切换**，因为它不改变已存储的向量。
- **多模态知识库强制多模态模型**。创建、改绑与摄取三个阶段都会校验嵌入与重排模型是否支持图像；`requires_vision` 的知识库绑定纯文本模型会被拒绝。
- **清空知识库**会把绑定重置为全局默认，之后可用新模型重建。
- 不同知识库可以使用不同维度：SQLite 直接按块存储 float32；PostgreSQL 继续使用 1024 维列并对较短向量补零，因此 PG 部署下自定义维度上限为 1024。

检索侧，每个知识库解析自己的嵌入/重排实例并按签名缓存。单库检索使用该库的模型；跨库检索若模型不同，会按模型分组各嵌入一次查询，再按排名融合，避免不同向量空间的分数直接比较。

## 复现与测试

```sh
uv run pytest -q tests/test_model_profiles_and_catalog.py
uv run pytest -q tests/
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

新增测试覆盖：模型池持久化与密钥掩码、按知识库绑定与维度、索引后锁定嵌入模型、重排可切换、删除被引用档案被拒、多模态校验、目录离线降级与实时数据合并、API 级创建/改绑与 409 行为。
