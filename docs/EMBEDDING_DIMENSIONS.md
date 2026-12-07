# DeltaRAG 嵌入维度与兼容性

截至 2026-12-08，官方模型规格支持 **1024 作为 DeltaRAG 默认值，1536 作为首选原生兼容扩展，3072 按多模态试点需求验证**。以下是代表性模型的规格样本。公开规格可比较默认维度、可选维度和迁移摩擦，无法估算实际部署市场份额。

| 模型 | 默认或完整维度 | 对 DeltaRAG 的影响 |
| --- | ---: | --- |
| BGE-M3、Qwen3-Embedding-0.6B、Amazon Titan Text Embeddings V2 | 1024 | 自托管、多语言以及轻量托管有成熟的 1024 维选项。[BGE-M3](https://huggingface.co/BAAI/bge-m3) · [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) · [Titan V2](https://docs.aws.amazon.com/bedrock/latest/userguide/titan-embedding-models.html) |
| OpenAI text-embedding-3-small / large | 1536 / 3072 | 两者均可向接口请求 1024 维。接入已生成的 1536/3072 维向量时，保留原维度可减少迁移成本。[OpenAI](https://developers.openai.com/api/docs/guides/embeddings) |
| Gemini Embedding 2 | 3072 | 支持 128–3072，官方举出的较低推荐维度含 768 和 1536，覆盖文本与视觉检索。[Google Cloud](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/embeddings/get-multimodal-embeddings) |
| Amazon Nova Multimodal Embeddings | 3072 | 兼容 1024，兼顾 AWS 多模态工作负载。其输出维度选项不含 1536。[AWS](https://docs.aws.amazon.com/ai/responsible-ai/nova-multimodal-embeddings/overview.html) |
| Cohere Embed v5.0 Pro | 2048 | 允许 1024 和 1536。兼容性应按模型输出配置处理。[Cohere](https://docs.cohere.com/docs/cohere-embed) |
| Alibaba Cloud qwen3-vl-embedding | 2560 | 支持 1024、1536 和 2048 等选项，DeltaRAG Exp 3 已验证 1024 维区域视觉检索。[Alibaba Cloud](https://www.alibabacloud.com/help/en/model-studio/embedding-rerank-model) · [Exp 3](MULTIMODAL_E2E_FORMAL_2026-12-06.md) |

当前 PostgreSQL 使用定长 `vector(1024)`。原生 1536 可继续使用 pgvector 的单精度 HNSW。3072 应先试验保留原向量、用 `halfvec` 表达式索引召回后再以原向量复排的方案。用同一模型和冻结查询分别比较维度，记录精确检索参考、近似召回、区域引文、P95、索引体积和迁移回滚。不同维度的配置需要区分嵌入空间，变更维度后应对同一集合重建文本与查询嵌入。此调研未执行模型质量实测或数据库迁移。[项目向量实现](../src/deltarag/storage/postgres_vectors.py) · [pgvector 高维索引](https://github.com/pgvector/pgvector#half-precision-indexing)
