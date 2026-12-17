from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from deltarag.metadata_filter import MetadataFilter
from deltarag.models import (
    ChunkRecord,
    CollectionInfo,
    CrossRefEdge,
    DiffEvent,
    DiffSummary,
    DocLineage,
    DocVersion,
    IngestJobRecord,
    LineageEdge,
    Modality,
    TocNode,
    TocNodeVector,
)

if TYPE_CHECKING:
    from deltarag.storage.visualization import CollectionVisualization


COLLECTION_WITHOUT_CHUNKS = " AND ".join(
    f"NOT EXISTS (SELECT 1 FROM chunks_{partition} ch WHERE ch.collection_id = collections.collection_id)"
    for partition in ("active", "staged", "history")
)


def compute_collection_reuse_stats(
    rows: Iterable[tuple[int, Any]],
) -> tuple[float | None, int, int, Literal["incremental", "cache", "none"]]:
    """Aggregate collection-wide vector reuse ratio across all document versions.

    Prefers incremental revisions (``version > 1``). When a collection only has
    initial ``v1`` commits, falls back to cross-document cache reuse if any commit
    achieved ``reuse_ratio > 0``, or ``0.0`` when commits exist with zero reuse.
    """
    total_commits = 0
    inc_sum = 0.0
    inc_count = 0
    all_sum = 0.0
    cache_hits = 0
    for version, raw_summary in rows:
        total_commits += 1
        summary = raw_summary
        if isinstance(summary, str):
            try:
                summary = json.loads(summary) if summary else {}
            except Exception:
                summary = {}
        if not isinstance(summary, dict):
            summary = {}
        ratio_raw = summary.get("reuse_ratio")
        try:
            ratio = float(ratio_raw) if ratio_raw is not None else 0.0
        except (TypeError, ValueError):
            ratio = 0.0
        ratio = max(0.0, min(1.0, ratio))
        all_sum += ratio
        if ratio > 0:
            cache_hits += 1
        if int(version) > 1:
            inc_sum += ratio
            inc_count += 1
    if inc_count > 0:
        return round(inc_sum / inc_count, 4), inc_count, total_commits, "incremental"
    if total_commits > 0 and cache_hits > 0:
        return round(all_sum / total_commits, 4), 0, total_commits, "cache"
    if total_commits > 0:
        return 0.0, 0, total_commits, "none"
    return None, 0, 0, "none"

from deltarag.storage.chat_previews import ChatPreviewStore
from deltarag.storage.document_leases import DOCUMENT_LEASE_SECONDS, DocumentLeaseStore
from deltarag.storage.ingest_jobs import IngestCommit, IngestJobStore, IngestLease


class StorageBackend(ABC):
    """Unified v0.2 Three-Partition Bi-Temporal Storage Contract (PostgreSQL + SQLite)."""

    backend_name: str
    ingest_jobs: IngestJobStore
    document_leases: DocumentLeaseStore
    chat_previews: ChatPreviewStore

    @abstractmethod
    async def init(self) -> None:
        ...

    @abstractmethod
    async def close(self) -> None:
        ...

    async def create_ingest_job(self, job: IngestJobRecord) -> IngestJobRecord:
        return await self.ingest_jobs.create_ingest_job(job)

    async def claim_next_ingest_job(self, lease_seconds: float = 60) -> IngestLease | None:
        return await self.ingest_jobs.claim_next_ingest_job(lease_seconds)

    async def update_ingest_job(self, lease: IngestLease, **changes: Any) -> bool:
        return await self.ingest_jobs.update_ingest_job(lease, **changes)

    async def get_ingest_job(self, collection_id: str, job_id: str) -> IngestJobRecord | None:
        return await self.ingest_jobs.get_ingest_job(collection_id, job_id)

    async def list_ingest_jobs(self, collection_id: str, limit: int = 50) -> list[IngestJobRecord]:
        return await self.ingest_jobs.list_ingest_jobs(collection_id, limit)

    async def mark_ingest_jobs_vector_ready(self, lineage_id: str, version: int) -> int:
        return await self.ingest_jobs.mark_ingest_jobs_vector_ready(lineage_id, version)

    async def requeue_stale_ingest_jobs(self) -> int:
        return await self.ingest_jobs.requeue_stale_ingest_jobs()

    async def claim_document_write(
        self, collection_id: str, external_id: str, lease_seconds: float = DOCUMENT_LEASE_SECONDS,
    ) -> str | None:
        return await self.document_leases.claim(collection_id, external_id, lease_seconds)

    async def renew_document_write(
        self, collection_id: str, external_id: str, token: str,
        lease_seconds: float = DOCUMENT_LEASE_SECONDS,
    ) -> bool:
        return await self.document_leases.renew(collection_id, external_id, token, lease_seconds)

    async def release_document_write(self, collection_id: str, external_id: str, token: str) -> None:
        await self.document_leases.release(collection_id, external_id, token)

    # --- Collections ---

    @abstractmethod
    async def create_collection(
        self,
        name: str,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
        description: str = "",
        *,
        tenant_id: str = "default",
        created_by: str = "",
        embedding_dim_custom: bool = False,
        embedding_profile_id: str = "",
        rerank_provider: str = "",
        rerank_model: str = "",
        rerank_profile_id: str = "",
        requires_vision: bool = False,
        formal_only: bool = False,
    ) -> CollectionInfo:
        ...

    @abstractmethod
    async def update_collection_tenant(self, name: str, tenant_id: str) -> None:
        ...

    @abstractmethod
    async def update_collection_profile(
        self,
        name: str,
        *,
        new_name: str | None = None,
        description: str | None = None,
    ) -> CollectionInfo | None:
        """Rename a collection and/or replace its description. Conversations follow a rename."""
        ...

    async def find_collection_owner(self, name: str) -> str | None:
        collection = await self.get_collection(name)
        return collection.tenant_id if collection else None

    @abstractmethod
    async def get_collection(self, name: str) -> CollectionInfo | None:
        ...

    @abstractmethod
    async def visualize_collection(
        self, name: str, tenant_id: str, max_chunks: int,
    ) -> CollectionVisualization | None:
        """Project one authorized collection's metadata without reading vectors."""
        ...

    @abstractmethod
    async def get_collection_by_id(self, collection_id: str) -> CollectionInfo | None:
        ...

    @abstractmethod
    async def list_collections(self) -> list[CollectionInfo]:
        ...

    @abstractmethod
    async def list_embedding_bindings(self) -> list[tuple[str, int]]:
        """List distinct profile and dimension combinations for backfill."""
        ...

    @abstractmethod
    async def delete_collection(self, name: str) -> list[str]:
        ...

    @abstractmethod
    async def clear_collection(
        self,
        collection_id: str,
        *,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
        embedding_profile_id: str = "",
        rerank_provider: str = "",
        rerank_model: str = "",
        rerank_profile_id: str = "",
        requires_vision: bool | None = None,
    ) -> list[str]:
        """Remove document lineages and return unreferenced blobs, preserving the collection."""
        ...

    @abstractmethod
    async def update_collection_bindings(
        self,
        collection_id: str,
        *,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
        embedding_dim_custom: bool = False,
        embedding_profile_id: str = "",
        rerank_provider: str = "",
        rerank_model: str = "",
        rerank_profile_id: str = "",
        requires_vision: bool | None = None,
    ) -> None:
        """Replace the embedding/rerank model bindings of a collection."""
        ...

    @abstractmethod
    async def update_collection_embed_spec(
        self,
        collection_id: str,
        *,
        embed_provider: str,
        embed_model: str,
        embedding_dim: int,
    ) -> None:
        ...

    # --- Encrypted System Settings (Shared by REST Studio & MCP Server) ---

    @abstractmethod
    async def get_setting(self, key: str) -> tuple[dict[str, Any], datetime] | None:
        ...

    @abstractmethod
    async def put_setting(self, key: str, value: dict[str, Any]) -> datetime:
        ...

    @abstractmethod
    async def compare_and_put_setting(
        self, key: str, value: dict[str, Any], expected: datetime | None
    ) -> bool:
        """Write only if the setting still has the expected timestamp, or is absent."""
        ...

    # --- Chat Conversations & Messages ---

    @abstractmethod
    async def create_conversation(
        self,
        *,
        conversation_id: str,
        collection_name: str,
        title: str,
        model: str = "",
        tenant_id: str = "default",
        owner_user_id: str = "",
    ) -> dict[str, Any]:
        ...

    @abstractmethod
    async def list_conversations(
        self,
        limit: int = 50,
        *,
        tenant_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    async def update_conversation_ownership(
        self,
        conversation_id: str,
        *,
        tenant_id: str,
        owner_user_id: str = "",
    ) -> None:
        ...

    async def find_conversation_owner(self, conversation_id: str) -> str | None:
        conversation = await self.get_conversation(conversation_id)
        return conversation.get("tenant_id", "default") if conversation else None

    @abstractmethod
    async def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        ...

    @abstractmethod
    async def update_conversation(
        self,
        conversation_id: str,
        *,
        title: str | None = None,
        model: str | None = None,
        collection_name: str | None = None,
    ) -> dict[str, Any] | None:
        ...

    async def delete_conversation(self, conversation_id: str) -> bool:
        return await self.chat_previews.delete_conversation(conversation_id) is not None

    @abstractmethod
    async def list_chat_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    async def delete_chat_message(self, conversation_id: str, message_id: str) -> bool:
        ...

    @abstractmethod
    async def upsert_conversation_share(
        self,
        *,
        conversation_id: str,
        tenant_id: str,
        scope: str,
        tenant_ids: list[str],
        allow_clone: bool,
        created_by: str = "",
    ) -> dict[str, Any]:
        """Create or replace the read-only share for a conversation."""

    @abstractmethod
    async def get_conversation_share(self, conversation_id: str) -> dict[str, Any] | None:
        ...

    @abstractmethod
    async def get_share_by_token(self, token: str) -> dict[str, Any] | None:
        ...

    @abstractmethod
    async def delete_conversation_share(self, conversation_id: str) -> bool:
        ...

    @abstractmethod
    async def create_api_key(
        self,
        *,
        key_id: str,
        name: str,
        key_hash: str,
        prefix: str,
        tenant_id: str,
        created_by: str,
        scopes: list[str],
    ) -> dict[str, Any]:
        ...

    @abstractmethod
    async def put_cli_auth_code(
        self,
        *,
        code: str,
        user_id: str,
        tenant_id: str,
        redirect_uri: str,
        challenge: str,
        scopes: list[str],
        state: str,
        expires_at: str,
    ) -> None:
        """Store a one-time CLI login code where every API worker can read it."""

    @abstractmethod
    async def pop_cli_auth_code(self, code: str) -> dict[str, Any] | None:
        """Remove and return a CLI login code. Missing or expired codes return None."""

    @abstractmethod
    async def put_cli_device_grant(
        self, *, device_code: str, user_code: str, scopes: list[str], expires_at: str,
    ) -> None:
        """Store a device-code login that a browser on another machine can approve."""

    @abstractmethod
    async def approve_cli_device_grant(
        self, user_code: str, user_id: str, tenant_id: str, scopes: list[str],
    ) -> bool:
        """Mark a pending device grant approved. Returns false when the code is unknown."""

    @abstractmethod
    async def take_cli_device_grant(self, device_code: str) -> dict[str, Any] | None:
        """Return a device grant. An approved grant is removed so it can be redeemed once."""

    @abstractmethod
    async def set_lineage_source_blob(self, lineage_id: str, blob_uri: str) -> None:
        """Remember the original file bytes for a document so a later pull can restore them."""

    @abstractmethod
    async def list_api_keys(self, tenant_id: str) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    async def get_api_key_by_hash(self, key_hash: str) -> dict[str, Any] | None:
        ...

    @abstractmethod
    async def touch_api_key(self, key_id: str) -> None:
        ...

    @abstractmethod
    async def revoke_api_key(self, key_id: str, tenant_id: str) -> bool:
        ...

    @abstractmethod
    async def record_usage(self, events: list[dict[str, Any]]) -> None:
        ...

    @abstractmethod
    async def usage_rows(
        self, tenant_id: str, *, since: str, user_id: str = ""
    ) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    async def append_chat_message(
        self,
        *,
        message_id: str,
        conversation_id: str,
        role: str,
        content: str,
        thinking: str = "",
        tool_calls: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        model: str = "",
        reasoning_effort: str = "medium",
    ) -> dict[str, Any]:
        ...

    @abstractmethod
    async def save_chat_follow_ups(self, conversation_id: str, message_id: str, questions: list[str]) -> None:
        ...

    # --- Lineages, Versions & Evolution DAG ---

    @abstractmethod
    async def get_lineage_by_external_id(
        self, collection_id: str, external_id: str
    ) -> DocLineage | None:
        ...

    @abstractmethod
    async def get_lineage(self, lineage_id: str) -> DocLineage | None:
        ...

    @abstractmethod
    async def rename_lineage_external_id(
        self, collection_id: str, lineage_id: str, external_id: str,
    ) -> None:
        """Keep the lineage and versions while changing its path. Conflict if the path is taken."""

    @abstractmethod
    async def list_lineages(
        self, collection_id: str, include_deleted: bool = True
    ) -> list[DocLineage]:
        ...

    @abstractmethod
    async def get_active_chunks_for_lineage(self, lineage_id: str) -> list[ChunkRecord]:
        """Returns active chunks INCLUDING their embedding vectors for Anchor/DAG alignment."""

    @abstractmethod
    async def get_live_facts_for_lineage(self, lineage_id: str) -> list[ChunkRecord]:
        """Returns ALL current-truth (`tx_to = INF`) facts across active/staged/history for interval subtraction."""

    @abstractmethod
    async def get_chunks_for_version(
        self, lineage_id: str, version: int
    ) -> list[ChunkRecord]:
        ...

    @abstractmethod
    async def get_lineage_chunks_at(
        self, lineage_id: str, at_time: datetime, at_tx_time: datetime | None, *, limit: int | None = None
    ) -> list[ChunkRecord]:
        """Return the visible chunk facts for one lineage at a bitemporal snapshot."""

    @abstractmethod
    async def list_visible_outlines(
        self, collection_id: str, valid: datetime, tx: datetime
    ) -> list[tuple[str, int, str, list[TocNode]]]:
        """Return only versioned outline metadata, without loading chunk payloads."""
        ...

    @abstractmethod
    async def get_version(self, lineage_id: str, version: int) -> DocVersion | None:
        ...

    async def snapshot_version_number(
        self, lineage_id: str, valid: datetime, tx: datetime
    ) -> int | None:
        """Latest eligible edition number. Callers must still verify membership."""
        return max(
            (v.version for v in await self.list_versions(lineage_id)
             if v.committed_at <= tx and (not v.valid_from or v.valid_from <= valid)
             and (not v.valid_to or valid < v.valid_to)),
            default=None,
        )

    @abstractmethod
    async def list_versions(self, lineage_id: str) -> list[DocVersion]:
        ...

    @abstractmethod
    async def list_lineage_edges(
        self,
        lineage_id: str,
        version: int | None = None,
        *,
        from_version_exclusive: int | None = None,
        to_version_inclusive: int | None = None,
    ) -> list[LineageEdge]:
        ...

    @abstractmethod
    async def get_cached_embeddings(self, cache_keys: list[str]) -> dict[str, list[float]]:
        ...

    @abstractmethod
    async def put_cached_embeddings(
        self,
        entries: list[tuple[str, str, int, list[float]]],
    ) -> None:
        ...

    @abstractmethod
    async def get_cross_refs_for_chunks(
        self, chunk_ids: list[str]
    ) -> dict[str, list[CrossRefEdge]]:
        ...

    @abstractmethod
    async def get_recent_commits(
        self, collection_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        ...

    # --- Atomic Delta Mutations & Three-Partition Bi-Temporal Lifecycle ---

    @abstractmethod
    async def commit_delta(
        self,
        *,
        collection_id: str,
        external_id: str,
        title: str,
        source_format: str,
        page_fingerprints: dict[str, str],
        toc_tree: list[TocNode],
        toc_vectors: list[TocNodeVector],
        diff_summary: DiffSummary,
        diff_events: list[DiffEvent],
        lineage_edges: list[LineageEdge],
        cross_refs: list[CrossRefEdge],
        expired_chunk_ids: list[str],
        shifted_updates: list[dict[str, Any]],
        inserted_chunks: list[ChunkRecord],
        new_blobs: list[tuple[str, str, int]],
        committed_at: datetime,
        valid_from: datetime,
        valid_to: datetime | None = None,
        is_staged: bool = False,
        expected_base_version: int | None = None,
        expected_embedding: tuple[str, str, int] | None = None,
        version_snapshot_chunks: list[ChunkRecord] | None = None,
        use_commit_time_as_valid_from: bool = False,
        embedding_jobs: list[dict[str, Any]] | None = None,
        toc_backfill_spec: dict[str, Any] | None = None,
        source_markdown: str | None = None,
        ingest_commit: IngestCommit | None = None,
        attributes: list[tuple[str, str, str]] | None = None,
        source_digest: str = "",
    ) -> tuple[DocLineage, int]:
        ...

    @abstractmethod
    async def version_attributes(
        self, lineage_id: str, version: int,
    ) -> list[tuple[str, str, str]]:
        """Return ``(key, value, kind)`` stored on one document version."""

    @abstractmethod
    async def get_version_markdown(self, lineage_id: str, version: int) -> str | None:
        ...

    # --- Blob ACL & Persistent Async Embedding Backfill Queue ---

    @abstractmethod
    async def add_blob_acl(
        self,
        *,
        blob_uri: str,
        resource_kind: str,
        resource_id: str,
        tenant_id: str,
        owner_user_id: str = "",
    ) -> None:
        ...

    @abstractmethod
    async def list_blob_acls(self, blob_uri: str) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    async def delete_blob_acls_for_resource(
        self, resource_kind: str, resource_id: str
    ) -> None:
        ...

    @abstractmethod
    async def seed_legacy_pending_embedding_jobs(
        self, embedding_spec: str, *, provider: str, model: str, dimensions: int,
    ) -> int:
        ...

    @abstractmethod
    async def claim_due_embedding_jobs(
        self,
        embedding_spec: str,
        *,
        job_kind: str = "chunk",
        dimensions: int | None = None,
        limit: int = 32,
        lease_seconds: float = 60.0,
        chunk_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    async def complete_embedding_job(self, job_id: str, lease_token: str, *, embedded_items: int = 0) -> bool:
        ...

    @abstractmethod
    async def fail_embedding_job(
        self,
        job_id: str,
        lease_token: str,
        *,
        error: str,
        next_retry_at: datetime | None,
        permanent: bool = False,
    ) -> bool:
        ...

    @abstractmethod
    async def count_open_chunk_jobs(
        self, lineage_id: str, version: int | None = None
    ) -> int:
        ...

    @abstractmethod
    async def get_version_chunks_with_embeddings(
        self, lineage_id: str, version: int
    ) -> list[ChunkRecord]:
        ...

    @abstractmethod
    async def cas_write_embedding(
        self,
        *,
        chunk_id: str,
        generation: int,
        exact_hash: str,
        embedding: list[float],
        is_staged: bool = False,
        anchor_id: str | None = None,
    ) -> bool:
        """Compare-And-Swap write for async embedding workers. Updates split residuals too."""

    @abstractmethod
    async def filter_active_chunk_ids(
        self,
        collection_id: str,
        chunk_ids: list[str],
        *,
        as_of_valid: datetime | None = None,
    ) -> set[str]:
        """Verify chunk IDs are still live in chunks_active (protects in-flight search from concurrent deletes)."""

    @abstractmethod
    async def get_active_version_for_lineage(self, lineage_id: str) -> int | None:
        """Return highest version currently active in chunks_active for this lineage (if any)."""

    @abstractmethod
    async def activate_due_staged(self, now: datetime) -> int:
        """Idempotently promote due future-effective chunks from chunks_staged -> chunks_active."""

    @abstractmethod
    async def soft_delete_lineage(self, lineage_id: str, deleted_at: datetime) -> int:
        ...

    @abstractmethod
    async def hard_delete_lineage(self, lineage_id: str) -> tuple[int, list[str]]:
        ...

    # --- Retrieval (Modality-Stratified + True Bi-Temporal + TOC Multi-Prototype) ---

    @abstractmethod
    async def vector_search_active(
        self,
        collection_id: str,
        query_vec: list[float],
        top_k: int = 20,
        *,
        modality: Modality | None = None,
        as_of_valid: datetime | None = None,
        metadata_filter: MetadataFilter | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        ...

    @abstractmethod
    async def bm25_search_active(
        self,
        collection_id: str,
        query_text: str,
        top_k: int = 20,
        *,
        as_of_valid: datetime | None = None,
        metadata_filter: MetadataFilter | None = None,
    ) -> list[tuple[ChunkRecord, float]]:
        ...

    @abstractmethod
    async def search_point_in_time(
        self,
        collection_id: str,
        query_vec: list[float],
        query_text: str,
        at_valid_time: datetime,
        *,
        at_tx_time: datetime | None = None,
        top_k: int = 20,
        metadata_filter: MetadataFilter | None = None,
    ) -> tuple[
        list[tuple[ChunkRecord, float]],
        list[tuple[ChunkRecord, float]],
        list[tuple[ChunkRecord, float]],
    ]:
        """Return (text_vec_hits, visual_vec_hits, lexical_hits) valid at (at_valid_time, at_tx_time)."""

    @abstractmethod
    async def get_active_toc_vectors(self, collection_id: str) -> list[TocNodeVector]:
        """Return multi-prototype TOC node vectors for active lineages in this collection."""

    @abstractmethod
    async def get_toc_vectors_for_versions(
        self, collection_id: str, versions: set[tuple[str, int]]
    ) -> list[TocNodeVector]:
        """Load outlines only for the requested lineage and version pairs."""

    @abstractmethod
    async def get_chunks_by_sections(
        self,
        collection_id: str,
        section_keys: list[tuple[str, str]],
        *,
        as_of_valid: datetime | None = None,
        limit_per_section: int = 2,
    ) -> list[ChunkRecord]:
        """Fetch bounded active chunks from TOC-matched (lineage_id, section_path) sections."""

    @abstractmethod
    async def upsert_toc_vectors_for_version(
        self,
        *,
        collection_id: str,
        lineage_id: str,
        version: int,
        toc_vectors: list[TocNodeVector],
    ) -> None:
        ...

    @abstractmethod
    async def has_pending_embeddings(self, collection_id: str) -> bool:
        ...

    @abstractmethod
    async def embedding_readiness(self, collection_id: str) -> dict[str, int]:
        """Count active chunks by embed status and modality.

        Keys are ``<status>_<modality>`` (``ready_text``, ``pending_visual_region``, ...).
        Retrieval surfaces these so callers can tell "not indexed yet" from "no match".
        """


    @abstractmethod
    async def get_anchor_chain(
        self, collection_id: str, anchor_id: str
    ) -> list[ChunkRecord]:
        ...

    @abstractmethod
    async def get_section_chunks(
        self, lineage_id: str, version: int, section_path_prefix: str = ""
    ) -> list[ChunkRecord]:
        ...

    @abstractmethod
    async def compact_index(self, collection_id: str) -> dict[str, Any]:
        ...
