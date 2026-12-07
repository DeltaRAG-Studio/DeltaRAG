CREATE TABLE IF NOT EXISTS collections (
    collection_id   TEXT PRIMARY KEY,
    name            TEXT UNIQUE NOT NULL,
    tenant_id       TEXT NOT NULL DEFAULT 'default',
    description     TEXT NOT NULL DEFAULT '',
    created_by      TEXT NOT NULL DEFAULT '',
    embed_provider  TEXT NOT NULL,
    embed_model     TEXT NOT NULL,
    embedding_dim   INTEGER NOT NULL DEFAULT 1024,
    embedding_dim_custom INTEGER NOT NULL DEFAULT 0,
    embedding_profile_id TEXT NOT NULL DEFAULT '',
    rerank_provider TEXT NOT NULL DEFAULT '',
    rerank_model    TEXT NOT NULL DEFAULT '',
    rerank_profile_id TEXT NOT NULL DEFAULT '',
    requires_vision INTEGER NOT NULL DEFAULT 0,
    churn_deletes   INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS doc_lineages (
    lineage_id        TEXT PRIMARY KEY,
    collection_id     TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    external_id       TEXT NOT NULL,
    title             TEXT NOT NULL,
    source_format     TEXT NOT NULL DEFAULT 'md',
    current_version   INTEGER NOT NULL DEFAULT 0,
    is_deleted        INTEGER NOT NULL DEFAULT 0,
    page_fingerprints TEXT NOT NULL DEFAULT '{}',
    active_toc        TEXT NOT NULL DEFAULT '[]',
    updated_at        TEXT NOT NULL,
    UNIQUE (collection_id, external_id)
);

CREATE TABLE IF NOT EXISTS doc_versions (
    version_id        TEXT PRIMARY KEY,
    lineage_id        TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version           INTEGER NOT NULL,
    committed_at      TEXT NOT NULL,
    valid_from        TEXT NOT NULL,
    valid_to          TEXT,
    page_fingerprints TEXT NOT NULL DEFAULT '{}',
    toc_tree          TEXT NOT NULL DEFAULT '[]',
    diff_summary      TEXT NOT NULL DEFAULT '{}',
    diff_events       TEXT NOT NULL DEFAULT '[]',
    source_markdown   TEXT,
    UNIQUE (lineage_id, version)
);

CREATE TABLE IF NOT EXISTS chunks_active (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    chunk_id        TEXT UNIQUE NOT NULL,
    collection_id   TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    anchor_id       TEXT NOT NULL,
    version         INTEGER NOT NULL,
    generation      INTEGER NOT NULL DEFAULT 1,
    modality        TEXT NOT NULL,
    exact_hash      TEXT NOT NULL,
    perceptual_hash TEXT,
    section_path    TEXT NOT NULL DEFAULT '',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,
    hi_res_blob_uri TEXT,
    page_num        INTEGER,
    bbox            TEXT,
    valid_from      TEXT NOT NULL,
    valid_to        TEXT NOT NULL,
    tx_from         TEXT NOT NULL,
    tx_to           TEXT NOT NULL,
    embed_status    TEXT NOT NULL DEFAULT 'READY',
    ocr_model       TEXT NOT NULL DEFAULT '',
    ocr_confidence  REAL,
    needs_visual_verification INTEGER NOT NULL DEFAULT 0,
    embedding       BLOB
);

CREATE TABLE IF NOT EXISTS chunks_staged (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    chunk_id        TEXT UNIQUE NOT NULL,
    collection_id   TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    anchor_id       TEXT NOT NULL,
    version         INTEGER NOT NULL,
    generation      INTEGER NOT NULL DEFAULT 1,
    modality        TEXT NOT NULL,
    exact_hash      TEXT NOT NULL,
    perceptual_hash TEXT,
    section_path    TEXT NOT NULL DEFAULT '',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,
    hi_res_blob_uri TEXT,
    page_num        INTEGER,
    bbox            TEXT,
    valid_from      TEXT NOT NULL,
    valid_to        TEXT NOT NULL,
    tx_from         TEXT NOT NULL,
    tx_to           TEXT NOT NULL,
    embed_status    TEXT NOT NULL DEFAULT 'READY',
    ocr_model       TEXT NOT NULL DEFAULT '',
    ocr_confidence  REAL,
    needs_visual_verification INTEGER NOT NULL DEFAULT 0,
    embedding       BLOB
);

CREATE TABLE IF NOT EXISTS chunks_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    chunk_id        TEXT UNIQUE NOT NULL,
    collection_id   TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    anchor_id       TEXT NOT NULL,
    version         INTEGER NOT NULL,
    generation      INTEGER NOT NULL DEFAULT 1,
    modality        TEXT NOT NULL,
    exact_hash      TEXT NOT NULL,
    perceptual_hash TEXT,
    section_path    TEXT NOT NULL DEFAULT '',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,
    hi_res_blob_uri TEXT,
    page_num        INTEGER,
    bbox            TEXT,
    valid_from      TEXT NOT NULL,
    valid_to        TEXT NOT NULL,
    tx_from         TEXT NOT NULL,
    tx_to           TEXT NOT NULL,
    embed_status    TEXT NOT NULL DEFAULT 'READY',
    ocr_model       TEXT NOT NULL DEFAULT '',
    ocr_confidence  REAL,
    needs_visual_verification INTEGER NOT NULL DEFAULT 0,
    embedding       BLOB
);

CREATE TABLE IF NOT EXISTS chunk_lineage_edges (
    edge_id           TEXT PRIMARY KEY,
    collection_id     TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id        TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version           INTEGER NOT NULL,
    parent_chunk_id   TEXT NOT NULL,
    child_chunk_id    TEXT NOT NULL,
    relation_type     TEXT NOT NULL,
    similarity        REAL NOT NULL,
    containment_score REAL,
    parent_section    TEXT NOT NULL DEFAULT '',
    child_section     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS cross_ref_edges (
    edge_id             TEXT PRIMARY KEY,
    collection_id       TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id          TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version             INTEGER NOT NULL,
    source_chunk_id     TEXT NOT NULL,
    target_ref_text     TEXT NOT NULL,
    target_section_path TEXT NOT NULL DEFAULT '',
    ref_type            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS toc_node_vectors (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    collection_id     TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id        TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version           INTEGER NOT NULL,
    section_path      TEXT NOT NULL,
    title             TEXT NOT NULL,
    level             INTEGER NOT NULL,
    structure_confidence REAL NOT NULL DEFAULT 1.0,
    keyphrases        TEXT NOT NULL DEFAULT '[]',
    anchor_embedding  BLOB,
    text_medoids      TEXT NOT NULL DEFAULT '[]',
    visual_medoids    TEXT NOT NULL DEFAULT '[]',
    UNIQUE (lineage_id, version, section_path)
);

CREATE TABLE IF NOT EXISTS blob_refs (
    blob_uri        TEXT PRIMARY KEY,
    sha256          TEXT UNIQUE NOT NULL,
    byte_size       INTEGER NOT NULL,
    ref_count       INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_settings (
    key             TEXT PRIMARY KEY,
    value_json      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_conversations (
    conversation_id TEXT PRIMARY KEY,
    collection_name TEXT NOT NULL DEFAULT 'default',
    tenant_id       TEXT NOT NULL DEFAULT 'default',
    owner_user_id   TEXT NOT NULL DEFAULT '',
    title           TEXT NOT NULL DEFAULT 'New Chat',
    model           TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    message_id       TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES chat_conversations(conversation_id) ON DELETE CASCADE,
    role             TEXT NOT NULL,
    content          TEXT NOT NULL DEFAULT '',
    thinking         TEXT NOT NULL DEFAULT '',
    tool_calls_json  TEXT NOT NULL DEFAULT '[]',
    attachments_json TEXT NOT NULL DEFAULT '[]',
    model            TEXT NOT NULL DEFAULT '',
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    follow_ups_json  TEXT NOT NULL DEFAULT '[]',
    created_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_msg_conv ON chat_messages(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS conversation_shares (
    token           TEXT PRIMARY KEY,
    conversation_id TEXT UNIQUE NOT NULL REFERENCES chat_conversations(conversation_id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL DEFAULT 'default',
    scope           TEXT NOT NULL DEFAULT 'workspace',
    tenant_ids_json TEXT NOT NULL DEFAULT '[]',
    allow_clone     INTEGER NOT NULL DEFAULT 1,
    created_by      TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_keys (
    key_id      TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    key_hash    TEXT UNIQUE NOT NULL,
    prefix      TEXT NOT NULL,
    tenant_id   TEXT NOT NULL DEFAULT 'default',
    created_by  TEXT NOT NULL DEFAULT '',
    scopes_json TEXT NOT NULL DEFAULT '[]',
    last_used_at TEXT,
    created_at  TEXT NOT NULL,
    revoked_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id);

CREATE TABLE IF NOT EXISTS usage_events (
    event_id       TEXT PRIMARY KEY,
    tenant_id      TEXT NOT NULL DEFAULT 'default',
    user_id        TEXT NOT NULL DEFAULT '',
    source         TEXT NOT NULL,
    provider       TEXT NOT NULL DEFAULT '',
    model          TEXT NOT NULL DEFAULT '',
    operation      TEXT NOT NULL DEFAULT '',
    prompt_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    total_tokens   INTEGER NOT NULL DEFAULT 0,
    estimated      INTEGER NOT NULL DEFAULT 1,
    ref_id         TEXT NOT NULL DEFAULT '',
    collection     TEXT NOT NULL DEFAULT '',
    metadata_json  TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_usage_tenant_time ON usage_events(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_user_time ON usage_events(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_source ON usage_events(source, created_at);

CREATE TABLE IF NOT EXISTS doc_version_chunks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version         INTEGER NOT NULL,
    chunk_id        TEXT NOT NULL,
    anchor_id       TEXT NOT NULL,
    modality        TEXT NOT NULL,
    exact_hash      TEXT NOT NULL,
    perceptual_hash TEXT,
    section_path    TEXT NOT NULL DEFAULT '',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,
    page_num        INTEGER,
    bbox            TEXT,
    ocr_model       TEXT NOT NULL DEFAULT '',
    ocr_confidence  REAL,
    needs_visual_verification INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_dvc_lin_ver ON doc_version_chunks(lineage_id, version);

CREATE TABLE IF NOT EXISTS embedding_cache (
    cache_key         TEXT PRIMARY KEY,
    model_fingerprint TEXT NOT NULL,
    dimensions        INTEGER NOT NULL,
    embedding         BLOB NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blob_acl (
    blob_uri       TEXT NOT NULL,
    resource_kind  TEXT NOT NULL,
    resource_id    TEXT NOT NULL,
    tenant_id      TEXT NOT NULL DEFAULT 'default',
    owner_user_id  TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    PRIMARY KEY (blob_uri, resource_kind, resource_id)
);
CREATE INDEX IF NOT EXISTS idx_blob_acl_uri ON blob_acl(blob_uri);

CREATE TABLE IF NOT EXISTS embedding_jobs (
    job_id          TEXT PRIMARY KEY,
    dedup_key       TEXT UNIQUE NOT NULL,
    job_kind        TEXT NOT NULL DEFAULT 'chunk',
    collection_id   TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    lineage_id      TEXT NOT NULL REFERENCES doc_lineages(lineage_id) ON DELETE CASCADE,
    version         INTEGER NOT NULL,
    anchor_id       TEXT NOT NULL DEFAULT '',
    chunk_id        TEXT NOT NULL DEFAULT '',
    generation      INTEGER NOT NULL DEFAULT 1,
    exact_hash      TEXT NOT NULL DEFAULT '',
    embedding_spec  TEXT NOT NULL,
    modality        TEXT NOT NULL DEFAULT 'text',
    text_content    TEXT NOT NULL DEFAULT '',
    blob_uri        TEXT,
    cache_key       TEXT NOT NULL DEFAULT '',
    is_staged       INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'PENDING',
    attempts        INTEGER NOT NULL DEFAULT 0,
    max_attempts    INTEGER NOT NULL DEFAULT 5,
    next_retry_at   TEXT NOT NULL,
    lease_token     TEXT,
    lease_until     TEXT,
    last_error      TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_embed_jobs_due
    ON embedding_jobs(embedding_spec, job_kind, status, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_embed_jobs_lineage_ver
    ON embedding_jobs(lineage_id, version, job_kind, status);

CREATE INDEX IF NOT EXISTS idx_active_col_mod ON chunks_active(collection_id, modality, embed_status);
CREATE INDEX IF NOT EXISTS idx_active_lin_hash ON chunks_active(lineage_id, exact_hash);
CREATE INDEX IF NOT EXISTS idx_active_anchor ON chunks_active(collection_id, anchor_id);
CREATE INDEX IF NOT EXISTS idx_staged_valid ON chunks_staged(collection_id, valid_from, valid_to);
CREATE INDEX IF NOT EXISTS idx_hist_anchor ON chunks_history(anchor_id, version);
CREATE INDEX IF NOT EXISTS idx_edges_lin_ver ON chunk_lineage_edges(lineage_id, version);
CREATE INDEX IF NOT EXISTS idx_xref_src ON cross_ref_edges(source_chunk_id);
CREATE INDEX IF NOT EXISTS idx_toc_vec_col ON toc_node_vectors(collection_id, lineage_id, version);
