-- DeltaRAG v0.2 PostgreSQL (ParadeDB / PG 18+) Schema Initialization
-- Three-Partition Bi-Temporal Architecture (Active / Staged / History)
-- + BLAKE3 Exact Identity + Evolution DAG + Cross-Ref Graph + Multi-Prototype TOC Vectors
-- + Hot 1024d FP16 (halfvec) / Cold 256d SQ8-ready storage

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_search;
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- 1. 知识库集合表
CREATE TABLE IF NOT EXISTS collections (
    collection_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT UNIQUE NOT NULL,
    tenant_id       TEXT NOT NULL DEFAULT 'default',
    description     TEXT NOT NULL DEFAULT '',
    created_by      TEXT NOT NULL DEFAULT '',
    embed_provider  TEXT NOT NULL,
    embed_model     TEXT NOT NULL,
    embedding_dim   INT NOT NULL DEFAULT 1024,
    embedding_profile_id TEXT NOT NULL DEFAULT '',
    rerank_provider TEXT NOT NULL DEFAULT '',
    rerank_model    TEXT NOT NULL DEFAULT '',
    rerank_profile_id TEXT NOT NULL DEFAULT '',
    requires_vision BOOLEAN NOT NULL DEFAULT FALSE,
    churn_deletes   BIGINT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ingest_jobs (
    job_id TEXT PRIMARY KEY,
    collection_id UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    payload_uri TEXT NOT NULL,
    valid_from TIMESTAMPTZ,
    valid_to TIMESTAMPTZ,
    async_embed BOOLEAN NOT NULL DEFAULT TRUE,
    initiator_user_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'QUEUED'
        CHECK (status IN ('QUEUED', 'PARSING', 'COMMITTED', 'READY', 'FAILED')),
    lineage_id UUID,
    version INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    error_message TEXT NOT NULL DEFAULT '',
    enqueued_at TIMESTAMPTZ NOT NULL,
    parse_started_at TIMESTAMPTZ,
    parse_finished_at TIMESTAMPTZ,
    committed_at TIMESTAMPTZ,
    vector_ready_at TIMESTAMPTZ,
    parse_ms DOUBLE PRECISION,
    commit_visible_ms DOUBLE PRECISION,
    vector_ready_ms DOUBLE PRECISION,
    not_ready_duration_ms DOUBLE PRECISION,
    reparsed_pages INTEGER NOT NULL DEFAULT 0,
    skipped_pages INTEGER NOT NULL DEFAULT 0,
    embedded_items INTEGER NOT NULL DEFAULT 0,
    reused_chunks INTEGER NOT NULL DEFAULT 0,
    pending_embed_chunks INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL,
    lease_token TEXT,
    lease_until TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_queue ON ingest_jobs(status, enqueued_at, job_id);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_collection ON ingest_jobs(collection_id, enqueued_at, job_id);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_revision ON ingest_jobs(lineage_id, version);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_document ON ingest_jobs(collection_id, external_id, status);

-- 2. 文档谱系主干表
CREATE TABLE IF NOT EXISTS doc_lineages (
    lineage_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    collection_id     UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    external_id       TEXT NOT NULL,
    title             TEXT NOT NULL,
    source_format     TEXT NOT NULL DEFAULT 'md',
    current_version   INT NOT NULL DEFAULT 0,
    is_deleted        BOOLEAN NOT NULL DEFAULT FALSE,
    page_fingerprints JSONB NOT NULL DEFAULT '{}'::jsonb,
    active_toc        JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (collection_id, external_id)
);

-- 3. 文档版本快照审计表
CREATE TABLE IF NOT EXISTS doc_versions (
    version_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    lineage_id      UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version         INT NOT NULL,
    committed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    valid_from        TIMESTAMPTZ NOT NULL DEFAULT now(),
    valid_to          TIMESTAMPTZ,
    page_fingerprints JSONB NOT NULL DEFAULT '{}'::jsonb,
    toc_tree          JSONB NOT NULL DEFAULT '[]'::jsonb,
    diff_summary    JSONB NOT NULL DEFAULT '{}'::jsonb,
    diff_events     JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_markdown TEXT,
    UNIQUE (lineage_id, version)
);

-- 4A. 热分区：现行生效切片（valid_period @> NOW() AND tx_to IS NULL）
--     三分区将现行表与历史及待生效数据的变动隔离，支持 LSM 异步 embed_status + generation CAS。
--     vector_search_active 仍按 collection_id、valid_period、modality、embed_status 过滤。
--     pgvector hnsw.iterative_scan = 'relaxed_order' 允许继续扫描以缓解过滤后候选不足。
CREATE TABLE IF NOT EXISTS chunks_active (
    id              BIGSERIAL PRIMARY KEY,
    chunk_id        UUID UNIQUE NOT NULL DEFAULT gen_random_uuid(),
    collection_id   UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id      UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    anchor_id       UUID NOT NULL,
    version         INT NOT NULL,
    generation      INT NOT NULL DEFAULT 1,
    modality        TEXT NOT NULL CHECK (modality IN ('text', 'visual_region')),
    exact_hash      TEXT NOT NULL,                  -- BLAKE3 256-bit 密码学精确哈希
    perceptual_hash TEXT,                           -- 64-bit pHash（仅对齐特征，严禁用于跳过）
    section_path    TEXT NOT NULL DEFAULT '',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,                           -- 150 DPI 索引渲染图（Local CAS）
    hi_res_blob_uri TEXT,                           -- 500 DPI 读图高清原图（按需）
    page_num        INT,
    bbox            JSONB,
    valid_period    TSTZRANGE NOT NULL DEFAULT tstzrange(now(), NULL, '[)'),
    tx_period       TSTZRANGE NOT NULL DEFAULT tstzrange(now(), NULL, '[)'),
    embed_status    TEXT NOT NULL DEFAULT 'READY' CHECK (embed_status IN ('PENDING', 'READY', 'FAILED')),
    ocr_model       TEXT NOT NULL DEFAULT '',
    ocr_confidence  DOUBLE PRECISION,
    needs_visual_verification BOOLEAN NOT NULL DEFAULT FALSE,
    embedding       VECTOR(1024)
) WITH (
    autovacuum_vacuum_scale_factor = 0.05,
    autovacuum_vacuum_cost_limit = 1000
);

-- 4B. 未来待生效暂存分区（lower(valid_period) > NOW()），彻底隔离未来政策免于污染热表 HNSW
CREATE TABLE IF NOT EXISTS chunks_staged (
    id              BIGSERIAL PRIMARY KEY,
    chunk_id        UUID UNIQUE NOT NULL DEFAULT gen_random_uuid(),
    collection_id   UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id      UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    anchor_id       UUID NOT NULL,
    version         INT NOT NULL,
    generation      INT NOT NULL DEFAULT 1,
    modality        TEXT NOT NULL CHECK (modality IN ('text', 'visual_region')),
    exact_hash      TEXT NOT NULL,
    perceptual_hash TEXT,
    section_path    TEXT NOT NULL DEFAULT '',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,
    hi_res_blob_uri TEXT,
    page_num        INT,
    bbox            JSONB,
    valid_period    TSTZRANGE NOT NULL,
    tx_period       TSTZRANGE NOT NULL DEFAULT tstzrange(now(), NULL, '[)'),
    embed_status    TEXT NOT NULL DEFAULT 'READY' CHECK (embed_status IN ('PENDING', 'READY', 'FAILED')),
    ocr_model       TEXT NOT NULL DEFAULT '',
    ocr_confidence  DOUBLE PRECISION,
    needs_visual_verification BOOLEAN NOT NULL DEFAULT FALSE,
    embedding       VECTOR(1024)
);

-- 4C. 历史审计冷分区（SUPERSEDED / DELETED / 追溯修正旧事务版本）
--     双轴独立区间：valid_period (业务生效期) × tx_period (系统记录期)
CREATE TABLE IF NOT EXISTS chunks_history (
    id              BIGSERIAL PRIMARY KEY,
    chunk_id        UUID UNIQUE NOT NULL,
    collection_id   UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id      UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    anchor_id       UUID NOT NULL,
    version         INT NOT NULL,
    generation      INT NOT NULL DEFAULT 1,
    modality        TEXT NOT NULL CHECK (modality IN ('text', 'visual_region')),
    exact_hash      TEXT NOT NULL,
    perceptual_hash TEXT,
    section_path    TEXT NOT NULL DEFAULT '',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,
    hi_res_blob_uri TEXT,
    page_num        INT,
    bbox            JSONB,
    valid_period    TSTZRANGE NOT NULL,
    tx_period       TSTZRANGE NOT NULL,
    embed_status    TEXT NOT NULL DEFAULT 'READY',
    ocr_model       TEXT NOT NULL DEFAULT '',
    ocr_confidence  DOUBLE PRECISION,
    needs_visual_verification BOOLEAN NOT NULL DEFAULT FALSE,
    embedding       VECTOR(1024)
);

-- 5. 跨版本演化血缘 DAG 边表（支持 1:1 MODIFIED、1:N SPLIT、N:1 MERGE）
CREATE TABLE IF NOT EXISTS chunk_lineage_edges (
    edge_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    collection_id     UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id        UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version           INT NOT NULL,
    parent_chunk_id   UUID NOT NULL,
    child_chunk_id    UUID NOT NULL,
    relation_type     TEXT NOT NULL CHECK (relation_type IN ('modified', 'shifted', 'split', 'merged')),
    similarity        REAL NOT NULL,
    containment_score REAL,
    parent_section    TEXT NOT NULL DEFAULT '',
    child_section     TEXT NOT NULL DEFAULT ''
);

-- 6. 零 LLM 交叉引用与显式修订边表（支持跨章节追踪与跨文档冲突预警）
CREATE TABLE IF NOT EXISTS cross_ref_edges (
    edge_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    collection_id       UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id          UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version             INT NOT NULL,
    source_chunk_id     UUID NOT NULL,
    target_ref_text     TEXT NOT NULL,
    target_section_path TEXT NOT NULL DEFAULT '',
    ref_type            TEXT NOT NULL CHECK (ref_type IN ('internal_section', 'table_fig', 'amendment'))
);

-- 7. 抗黑洞无 LLM 目录节点多原型表示表（Anchor + 分模态 Medoids K=2..3）
CREATE TABLE IF NOT EXISTS toc_node_vectors (
    id                BIGSERIAL PRIMARY KEY,
    collection_id     UUID NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id        UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version           INT NOT NULL,
    section_path      TEXT NOT NULL,
    title             TEXT NOT NULL,
    level             INT NOT NULL,
    structure_confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    keyphrases        JSONB NOT NULL DEFAULT '[]'::jsonb,
    anchor_embedding  VECTOR(1024),
    text_medoids      JSONB NOT NULL DEFAULT '[]'::jsonb,
    visual_medoids    JSONB NOT NULL DEFAULT '[]'::jsonb,
    UNIQUE (lineage_id, version, section_path)
);

-- 8. 本地 CAS 引用计数表
CREATE TABLE IF NOT EXISTS blob_refs (
    blob_uri        TEXT PRIMARY KEY,
    sha256          TEXT UNIQUE NOT NULL,
    byte_size       BIGINT NOT NULL,
    ref_count       INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 9. 加密运行时配置表（Web Studio UI 配置与 MCP Server 共享，API Key 经 Fernet 加密存储）
CREATE TABLE IF NOT EXISTS system_settings (
    key             TEXT PRIMARY KEY,
    value_json      JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 10. AI 对话会话与消息表
CREATE TABLE IF NOT EXISTS chat_conversations (
    conversation_id TEXT PRIMARY KEY,
    collection_name TEXT NOT NULL DEFAULT 'default',
    title           TEXT NOT NULL DEFAULT 'New Chat',
    model           TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chat_messages (
    message_id       TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES chat_conversations(conversation_id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content          TEXT NOT NULL DEFAULT '',
    thinking         TEXT NOT NULL DEFAULT '',
    tool_calls_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    attachments_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    model            TEXT NOT NULL DEFAULT '',
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    follow_ups_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 11. 不可变版本成员快照表（保证 get_chunks_for_version 与历史位置快照永不被原地修改污染）
CREATE TABLE IF NOT EXISTS doc_version_chunks (
    id              BIGSERIAL PRIMARY KEY,
    lineage_id      UUID NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version         INT NOT NULL,
    chunk_id        UUID NOT NULL,
    anchor_id       UUID NOT NULL,
    modality        TEXT NOT NULL,
    exact_hash      TEXT NOT NULL,
    perceptual_hash TEXT,
    section_path    TEXT NOT NULL DEFAULT '',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,
    page_num        INT,
    bbox            JSONB,
    ocr_model       TEXT NOT NULL DEFAULT '',
    ocr_confidence  DOUBLE PRECISION,
    needs_visual_verification BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (lineage_id, version, chunk_id)
);
CREATE INDEX IF NOT EXISTS idx_dvc_lineage_ver ON doc_version_chunks (lineage_id, version);

-- 12. 内容寻址向量缓存表（按 模型指纹 + 维度 + 输入哈希 复用 Chunk 与 TOC Anchor 向量）
CREATE TABLE IF NOT EXISTS embedding_cache (
    cache_key         TEXT PRIMARY KEY,
    model_fingerprint TEXT NOT NULL,
    dimensions        INT NOT NULL,
    embedding         VECTOR(1024) NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_conv ON chat_messages (conversation_id, created_at);

-- 热表核心索引：按模态分离的部分 HNSW 索引（消除 Modality Gap）+ ParadeDB BM25
CREATE INDEX IF NOT EXISTS idx_active_hnsw_text ON chunks_active
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)
    WHERE modality = 'text' AND embed_status = 'READY';

CREATE INDEX IF NOT EXISTS idx_active_hnsw_visual ON chunks_active
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)
    WHERE modality = 'visual_region' AND embed_status = 'READY';

CREATE INDEX IF NOT EXISTS idx_active_bm25 ON chunks_active
    USING bm25 (id, section_path, text_content)
    WITH (key_field = 'id');

CREATE INDEX IF NOT EXISTS idx_active_lineage_hash ON chunks_active (lineage_id, exact_hash);
CREATE INDEX IF NOT EXISTS idx_active_collection_anchor ON chunks_active (collection_id, anchor_id);

-- 暂存区索引：定时激活扫描 + 未来查询
CREATE INDEX IF NOT EXISTS idx_staged_valid_period ON chunks_staged USING gist (valid_period);
CREATE INDEX IF NOT EXISTS idx_staged_lineage ON chunks_staged (lineage_id);

-- 冷表双时态区间索引
CREATE INDEX IF NOT EXISTS idx_history_valid_period ON chunks_history USING gist (valid_period);
CREATE INDEX IF NOT EXISTS idx_history_tx_period ON chunks_history USING gist (tx_period);
CREATE INDEX IF NOT EXISTS idx_history_anchor ON chunks_history (anchor_id, version);
CREATE INDEX IF NOT EXISTS idx_history_lineage ON chunks_history (lineage_id, version);

-- 血缘边、交叉引用与目录多原型索引
CREATE INDEX IF NOT EXISTS idx_lineage_edges_ver ON chunk_lineage_edges (lineage_id, version);
CREATE INDEX IF NOT EXISTS idx_cross_refs_source ON cross_ref_edges (source_chunk_id);
CREATE INDEX IF NOT EXISTS idx_toc_vec_collection ON toc_node_vectors (collection_id, lineage_id, version);
