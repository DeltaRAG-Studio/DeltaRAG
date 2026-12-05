from __future__ import annotations

from deltarag.config import StorageConfig
from deltarag.storage.base import StorageBackend
from deltarag.storage.sqlite import SqliteStorage


def create_storage(cfg: StorageConfig) -> StorageBackend:
    if cfg.backend == "postgres":
        from deltarag.storage.postgres import PostgresStorage

        return PostgresStorage(
            cfg.postgres_dsn,
            default_dim=cfg.default_embedding_dim,
            qdrant_cfg=cfg if cfg.vector_backend == "qdrant" else None,
        )
    if cfg.backend == "sqlite":
        if cfg.vector_backend == "qdrant":
            raise ValueError("Qdrant vector retrieval requires the PostgreSQL storage backend.")
        return SqliteStorage(cfg.sqlite_path, default_dim=cfg.default_embedding_dim)
    raise ValueError(f"Unsupported storage backend: {cfg.backend}")
