"""The Lite-to-PostgreSQL migration must cover the current SQLite schema."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "migrate_lite.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("migrate_lite", _SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["migrate_lite"] = module
    spec.loader.exec_module(module)
    return module


# Every table a v0.3.x Lite database carries, taken from a live deployment.
_V030_LITE_TABLES = {
    "api_keys",
    "blob_acl",
    "blob_refs",
    "chat_conversations",
    "chat_messages",
    "chunk_lineage_edges",
    "chunks_active",
    "chunks_history",
    "chunks_staged",
    "collections",
    "conversation_shares",
    "cross_ref_edges",
    "doc_lineages",
    "doc_version_chunks",
    "doc_versions",
    "embedding_cache",
    "embedding_jobs",
    "ingest_jobs",
    "schema_migrations",
    "sqlite_sequence",
    "system_settings",
    "toc_node_vectors",
    "usage_events",
}


def test_migration_accepts_every_v030_lite_table() -> None:
    module = _load_module()
    unknown = _V030_LITE_TABLES - set(module._TABLES) - module._SKIPPED_TABLES
    assert unknown == set(), f"migrate_lite.py would reject: {sorted(unknown)}"


def test_ingest_jobs_is_migrated() -> None:
    module = _load_module()
    # ingest_jobs holds real queue rows, so it must be copied, not skipped.
    assert "ingest_jobs" in module._TABLES
    assert "ingest_jobs" not in module._SKIPPED_TABLES


def test_document_write_leases_are_not_copied() -> None:
    module = _load_module()
    # A copied lease would keep the destination document locked until it expired.
    assert "document_write_leases" in module._SKIPPED_TABLES
    assert "document_write_leases" not in module._TABLES


def test_migration_ledger_is_never_copied() -> None:
    module = _load_module()
    # PostgreSQL applies its own ledger through run_schema_migrations(); copying
    # the SQLite rows would make the destination history differ and fail startup.
    assert "schema_migrations" in module._SKIPPED_TABLES
    assert "schema_migrations" not in module._TABLES


def test_tables_are_copied_after_their_foreign_key_parents() -> None:
    module = _load_module()
    order = list(module._TABLES)
    # ingest_jobs.collection_id references collections(collection_id).
    assert order.index("collections") < order.index("ingest_jobs")
    # chunk tables reference collections and doc_lineages.
    assert order.index("doc_lineages") < order.index("doc_versions")
    assert order.index("doc_versions") < order.index("doc_version_attributes")
