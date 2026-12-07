"""Idempotent ingest queue schema for fresh installs and existing databases."""

INGEST_JOBS_DDL = """
CREATE TABLE IF NOT EXISTS ingest_jobs (
    job_id TEXT PRIMARY KEY,
    collection_id {identifier} NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    payload_uri TEXT NOT NULL,
    valid_from {timestamp},
    valid_to {timestamp},
    async_embed BOOLEAN NOT NULL DEFAULT TRUE,
    initiator_user_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'QUEUED'
        CHECK (status IN ('QUEUED', 'PARSING', 'COMMITTED', 'READY', 'FAILED')),
    lineage_id {identifier},
    version INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    error_message TEXT NOT NULL DEFAULT '',
    enqueued_at {timestamp} NOT NULL,
    parse_started_at {timestamp},
    parse_finished_at {timestamp},
    committed_at {timestamp},
    vector_ready_at {timestamp},
    parse_ms DOUBLE PRECISION,
    commit_visible_ms DOUBLE PRECISION,
    vector_ready_ms DOUBLE PRECISION,
    not_ready_duration_ms DOUBLE PRECISION,
    reparsed_pages INTEGER NOT NULL DEFAULT 0,
    skipped_pages INTEGER NOT NULL DEFAULT 0,
    embedded_items INTEGER NOT NULL DEFAULT 0,
    reused_chunks INTEGER NOT NULL DEFAULT 0,
    pending_embed_chunks INTEGER NOT NULL DEFAULT 0,
    updated_at {timestamp} NOT NULL,
    lease_token TEXT,
    lease_until {timestamp}
);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_queue ON ingest_jobs(status, enqueued_at, job_id);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_collection ON ingest_jobs(collection_id, enqueued_at, job_id);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_revision ON ingest_jobs(lineage_id, version);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_document ON ingest_jobs(collection_id, external_id, status);
"""


def ingest_jobs_ddl(*, postgres: bool) -> str:
    return INGEST_JOBS_DDL.format(
        identifier="UUID" if postgres else "TEXT",
        timestamp="TIMESTAMPTZ" if postgres else "TEXT",
    )
