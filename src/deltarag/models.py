from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from deltarag.config import (
    DEFAULT_RERANK_CANDIDATES,
    MINERU_CLOUD_BASE_URL,
    LabConfig,
    ModelPurpose,
    PurposeModelConfig,
    WebFetchProvider,
    WebSearchProvider,
)

PublicationStatus = Literal["published", "draft", "unconfirmed"]
Modality = Literal["text", "visual_region"]
ChunkStatus = Literal["CURRENT", "STAGED", "SUPERSEDED"]
EmbedStatus = Literal["PENDING", "READY", "FAILED"]
DiffAction = Literal["reused", "shifted", "inserted", "expired"]
LineageRelation = Literal["modified", "shifted", "split", "merged"]
CrossRefType = Literal["internal_section", "table_fig", "amendment"]
SearchTemporalMode = Literal["latest", "point_in_time", "timeline_diff"]
SearchLatencyMode = Literal["fast", "accurate"]
FusionMode = Literal["rrf", "potas"]
RetrievalRouteMode = Literal["auto", "corpus_hybrid", "tree_drilldown", "blended"]


class ConcurrencyConflictError(RuntimeError):
    """Raised when optimistic base_version check fails during concurrent delta commit."""


class VersionChunkMember(BaseModel):
    """Immutable snapshot binding a document version to a chunk fact and its exact position."""

    chunk_id: str
    anchor_id: str
    modality: Modality
    exact_hash: str
    section_path: str = ""
    page_num: int | None = None
    bbox: BBox | None = None
    source_pages: list[int] = Field(default_factory=list)


class BBox(BaseModel):
    l: float
    t: float
    r: float
    b: float
    form_line: str | None = None


def _clamp_unit_interval(value: object) -> float:
    """Old rows omit this field; invalid numbers fall back to full confidence."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1.0
    if math.isnan(number):
        return 1.0
    return max(0.0, min(1.0, number))


class TocNode(BaseModel):
    node_id: str
    title: str
    level: int
    section_path: str
    page_num: int | None = None
    node_hash: str
    chunk_count: int = 0
    visual_count: int = 0
    keyphrases: list[str] = Field(default_factory=list)
    structure_confidence: float = 1.0
    children: list[TocNode] = Field(default_factory=list)

    @field_validator("structure_confidence", mode="before")
    @classmethod
    def _clamp_structure_confidence(cls, value: object) -> float:
        return _clamp_unit_interval(value)


class TocNodeVector(BaseModel):
    """Anti-Black-Hole Zero-LLM TOC Node representation (Anchor + Modality-Stratified Medoids)."""

    lineage_id: str
    collection_id: str
    version: int
    section_path: str
    title: str
    level: int
    keyphrases: list[str] = Field(default_factory=list)
    anchor_embedding: list[float] | None = None
    text_medoids: list[list[float]] = Field(default_factory=list)
    visual_medoids: list[list[float]] = Field(default_factory=list)
    structure_confidence: float = 1.0

    @field_validator("structure_confidence", mode="before")
    @classmethod
    def _clamp_structure_confidence(cls, value: object) -> float:
        return _clamp_unit_interval(value)


class ParsedUnit(BaseModel):
    """Unified intermediate representation emitted by any parser (Docling / MinerU / Fallback)."""

    modality: Modality
    section_path: str = ""
    text_content: str = ""
    page_num: int | None = None
    reading_order: int = 0
    bbox: BBox | None = None
    image_bytes: bytes | None = Field(default=None, exclude=True)
    hi_res_image_bytes: bytes | None = Field(default=None, exclude=True)
    exact_hash: str = ""
    perceptual_hash: str | None = None
    blob_uri: str | None = None
    hi_res_blob_uri: str | None = None
    stitched_from_pages: list[int] = Field(default_factory=list)
    ocr_model: str = ""
    ocr_confidence: float | None = None
    needs_visual_verification: bool = False


class LineageEdge(BaseModel):
    """Cross-version evolution DAG edge supporting 1:1 MODIFIED, 1:N SPLIT, and N:1 MERGE."""

    edge_id: str
    parent_chunk_id: str
    child_chunk_id: str
    relation_type: LineageRelation
    similarity: float
    containment_score: float | None = None
    parent_section: str = ""
    child_section: str = ""


class CrossRefEdge(BaseModel):
    """Zero-LLM deterministic cross-reference or explicit amendment pointer extracted at ingest."""

    source_chunk_id: str
    target_ref_text: str
    target_section_path: str = ""
    ref_type: CrossRefType = "internal_section"


class CollectionContributor(BaseModel):
    user_id: str
    username: str = ""
    avatar_url: str = ""
    avatar_color: str = ""


class CollectionInfo(BaseModel):
    collection_id: str
    name: str
    tenant_id: str = "default"
    description: str = ""
    embed_provider: str
    embed_model: str
    embedding_dim: int = 1024
    embedding_dim_custom: bool = Field(default=False, exclude=True)
    embedding_profile_id: str = ""
    rerank_provider: str = ""
    rerank_model: str = ""
    rerank_profile_id: str = ""
    requires_vision: bool = False
    formal_only: bool = False
    has_vectors: bool = False
    churn_deletes: int = 0
    active_chunks: int = 0
    staged_chunks: int = 0
    history_chunks: int = 0
    document_count: int = 0
    avg_reuse_ratio: float | None = None
    incremental_commits: int = 0
    total_commits: int = 0
    reuse_scope: Literal["incremental", "cache", "none"] = "none"
    created_at: datetime
    created_by: str = ""
    creator_username: str = ""
    creator_avatar_url: str = ""
    creator_avatar_color: str = ""
    contributors: list[CollectionContributor] = Field(default_factory=list)
    my_access: str = "write"
    access_mode: str = "inherit"
    can_manage_access: bool = False


class DocumentSource(BaseModel):
    """Backend-owned connector label. Never derived from document text or a secret URL."""

    kind: Literal["connector"] = "connector"
    provider_id: str
    issuer_label: str


class DocLineage(BaseModel):
    lineage_id: str
    collection_id: str
    external_id: str
    title: str
    source_format: str = "md"
    source_digest: str = ""
    source_blob_uri: str = ""
    current_version: int = 0
    is_deleted: bool = False
    page_fingerprints: dict[str, str] = Field(default_factory=dict)
    active_toc: list[TocNode] = Field(default_factory=list)
    active_text_chunks: int = 0
    active_visual_chunks: int = 0
    staged_chunks: int = 0
    updated_at: datetime
    source: DocumentSource | None = None


class StageTimings(BaseModel):
    page_skip_ms: float = 0.0
    parse_ms: float = 0.0
    diff_ms: float = 0.0
    embed_ms: float = 0.0
    align_ms: float = 0.0
    commit_ms: float = 0.0
    total_ms: float = 0.0


class DiffSummary(BaseModel):
    page_plan: dict[str, Any] = Field(default_factory=dict)
    term_refresh: dict[str, list[str]] = Field(default_factory=dict)
    publication_status: PublicationStatus | None = None
    reused: int = 0
    shifted: int = 0
    inserted: int = 0
    expired: int = 0
    splits: int = 0
    merges: int = 0
    total_new_units: int = 0
    pages_total: int = 0
    pages_skipped: int = 0
    reuse_ratio: float = 0.0
    llm_tokens_used: int = 0
    staged: bool = False
    embed_status: EmbedStatus = "READY"
    timings: StageTimings = Field(default_factory=StageTimings)


class DiffEvent(BaseModel):
    action: DiffAction
    modality: Modality
    chunk_id: str
    anchor_id: str
    section_path: str = ""
    page_num: int | None = None
    prev_page_num: int | None = None
    exact_hash: str
    perceptual_hash: str | None = None
    text_preview: str = ""
    prev_text_preview: str | None = None
    blob_uri: str | None = None
    prev_blob_uri: str | None = None
    bbox: BBox | None = None
    anchor_match_score: float | None = None
    phash_distance: int | None = None
    relation_type: LineageRelation | None = None
    related_chunk_ids: list[str] = Field(default_factory=list)


class DocVersion(BaseModel):
    version_id: str
    lineage_id: str
    version: int
    committed_at: datetime
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    toc_tree: list[TocNode] = Field(default_factory=list)
    diff_summary: DiffSummary = Field(default_factory=DiffSummary)
    diff_events: list[DiffEvent] = Field(default_factory=list)
    lineage_edges: list[LineageEdge] = Field(default_factory=list)


class ChunkRecord(BaseModel):
    origin_version: int | None = None
    chunk_id: str
    collection_id: str
    lineage_id: str
    anchor_id: str
    version: int
    generation: int = 1
    modality: Modality
    exact_hash: str
    perceptual_hash: str | None = None
    section_path: str = ""
    text_content: str = ""
    blob_uri: str | None = None
    hi_res_blob_uri: str | None = None
    page_num: int | None = None
    bbox: BBox | None = None
    # True Bi-Temporal Dual Axes: valid_period (business) x tx_period (system)
    valid_from: datetime
    valid_to: datetime | None = None
    tx_from: datetime | None = None
    tx_to: datetime | None = None
    status: ChunkStatus = "CURRENT"
    embed_status: EmbedStatus = "READY"
    doc_title: str = ""
    external_id: str = ""
    embedding: list[float] | None = Field(default=None, exclude=True)
    ocr_model: str = ""
    ocr_confidence: float | None = None
    needs_visual_verification: bool = False


class DiffReceipt(BaseModel):
    collection: str
    lineage_id: str
    external_id: str
    title: str
    version: int
    committed_at: datetime
    valid_from: datetime
    valid_to: datetime | None = None
    staged: bool = False
    summary: DiffSummary
    events: list[DiffEvent] = Field(default_factory=list)
    lineage_edges: list[LineageEdge] = Field(default_factory=list)
    cross_refs: list[CrossRefEdge] = Field(default_factory=list)
    toc_tree: list[TocNode] = Field(default_factory=list)


IngestJobStatus = Literal["QUEUED", "PARSING", "COMMITTED", "READY", "FAILED"]


class IngestJobRecord(BaseModel):
    job_id: str
    collection_id: str
    external_id: str
    title: str
    source_filename: str
    payload_uri: str
    publication_status: PublicationStatus | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    async_embed: bool = True
    initiator_user_id: str = ""
    status: IngestJobStatus = "QUEUED"
    lineage_id: str | None = None
    version: int | None = None
    attempts: int = 0
    max_attempts: int = 3
    error_message: str = ""
    enqueued_at: datetime
    parse_started_at: datetime | None = None
    parse_finished_at: datetime | None = None
    committed_at: datetime | None = None
    vector_ready_at: datetime | None = None
    parse_ms: float | None = None
    commit_visible_ms: float | None = None
    vector_ready_ms: float | None = None
    not_ready_duration_ms: float | None = None
    reparsed_pages: int = 0
    skipped_pages: int = 0
    embedded_items: int = 0
    reused_chunks: int = 0
    pending_embed_chunks: int = 0
    updated_at: datetime


class IngestLatencyPercentiles(BaseModel):
    p50: float | None
    p95: float | None


class IngestJobMetrics(BaseModel):
    total: int
    counts: dict[IngestJobStatus, int]
    parse_ms: IngestLatencyPercentiles
    commit_visible_ms: IngestLatencyPercentiles
    vector_ready_ms: IngestLatencyPercentiles
    not_ready_duration_ms: IngestLatencyPercentiles
    avg_reparsed_pages: float | None
    avg_embedded_items: float | None


class IngestJobList(BaseModel):
    jobs: list[IngestJobRecord]
    metrics: IngestJobMetrics


class DeleteReceipt(BaseModel):
    collection: str
    lineage_id: str
    external_id: str
    hard_delete: bool
    archived_or_deleted_chunks: int
    blobs_purged: int = 0
    elapsed_ms: float


class SearchTimings(BaseModel):
    embed_ms: float = 0.0
    tree_prior_ms: float = 0.0
    recall_ms: float = 0.0
    rerank_ms: float = 0.0
    total_ms: float = 0.0


class TermEvidence(BaseModel):
    term: str
    definition: str
    chunk_id: str
    version: int
    section_path: str
    page_num: int | None = None


class SearchHit(BaseModel):
    definitions: list[TermEvidence] = Field(default_factory=list)
    chunk: ChunkRecord
    vector_score: float | None = None
    visual_score: float | None = None
    bm25_score: float | None = None
    tree_prior_score: float | None = None
    rrf_score: float
    rerank_score: float | None = None
    final_score: float
    context_envelope: str
    evolution_chain: list[ChunkRecord] = Field(default_factory=list)
    cross_refs: list[CrossRefEdge] = Field(default_factory=list)
    hop_index: int = 1
    expanded_from_chunk_id: str | None = None
    ocr_model: str = ""
    ocr_confidence: float | None = None
    needs_visual_verification: bool = False

    @model_validator(mode="after")
    def _surface_ocr_citation(self) -> SearchHit:
        if not self.ocr_model:
            self.ocr_model = self.chunk.ocr_model
        if self.ocr_confidence is None:
            self.ocr_confidence = self.chunk.ocr_confidence
        if not self.needs_visual_verification:
            self.needs_visual_verification = self.chunk.needs_visual_verification
        return self


SearchDegradationCode = Literal[
    "query_embedding_failed",
    "query_embedding_dimension_mismatch",
    "query_image_unsupported",
    "visual_vectors_pending",
    "visual_vectors_failed",
    "text_vectors_pending",
    "text_vectors_failed",
    "tree_boost_unavailable",
    "rerank_failed",
    "lexical_search_failed",
    "external_vector_index_skipped",
    "rerank_image_unsupported",
    "visual_candidates_unranked",
    "index_empty",
]
SearchResultStatus = Literal["ok", "empty", "degraded_empty", "not_ready"]
VectorReadiness = Literal["ready", "partial_pending", "failed_chunks", "mixed", "unknown"]


class SearchDegradation(BaseModel):
    """One explicit reason a recall path ran in a degraded mode.

    Callers can distinguish "the knowledge base has nothing on this" from "a model or
    index was unavailable when the query ran" without inspecting logs.
    """

    code: SearchDegradationCode
    severity: Literal["info", "warning"] = "warning"
    detail: str = ""


class SearchChannelReport(BaseModel):
    """How many candidates each recall channel contributed before fusion."""

    dense_text: int = 0
    dense_visual: int = 0
    lexical: int = 0
    tree: int = 0


class SearchHealth(BaseModel):
    """Retrieval readiness snapshot attached to a response or a federated search."""

    result_status: SearchResultStatus = "ok"
    vector_readiness: VectorReadiness = "ready"
    channels: SearchChannelReport = Field(default_factory=SearchChannelReport)
    degradations: list[SearchDegradation] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)

    def warning_codes(self) -> set[str]:
        return {item.code for item in self.degradations if item.severity == "warning"}


class SectionChange(BaseModel):
    change_type: Literal["added", "removed", "moved", "renamed", "modified"]
    title: str
    section_path: str
    previous_section_path: str | None = None
    page_a: int | None = None
    page_b: int | None = None
    content_changed: bool = False


class DocumentSectionChanges(BaseModel):
    lineage_id: str
    external_id: str
    version_a: int
    version_b: int
    total_changes: int = 0
    changes: list[SectionChange] = Field(default_factory=list)


class SearchResponse(BaseModel):
    evidence_gaps: list[str] = Field(default_factory=list)
    identifier_match: Literal["none", "exact", "rescued"] = "none"
    embedding_skipped_exact: bool = False
    rerank_skipped_exact: bool = False
    collection: str
    query: str
    temporal_mode: SearchTemporalMode
    latency_mode: SearchLatencyMode
    fusion_mode: FusionMode = "rrf"
    tree_boost_enabled: bool = True
    historical_tree_boost: bool = False
    index_freshness: Literal["ready", "partial_pending"] = "ready"
    result_status: SearchResultStatus = "ok"
    vector_readiness: VectorReadiness = "ready"
    channels: SearchChannelReport = Field(default_factory=SearchChannelReport)
    degradations: list[SearchDegradation] = Field(default_factory=list)
    chunk_counts: dict[str, int] = Field(default_factory=dict)
    at_time: datetime | None = None
    at_tx_time: datetime | None = None
    snapshot_valid_time: datetime | None = None
    snapshot_tx_time: datetime | None = None
    hits: list[SearchHit] = Field(default_factory=list)
    timings: SearchTimings = Field(default_factory=SearchTimings)
    section_changes: DocumentSectionChanges | None = None


class RoutedSearchRequest(BaseModel):
    query: str = ""
    route_mode: RetrievalRouteMode = "auto"
    intent_routing: bool = False
    outline_rerank: bool = False
    version_a: int | None = Field(default=None, ge=1)
    version_b: int | None = Field(default=None, ge=1)
    lineage_id: str | None = Field(default=None, min_length=1)
    external_id: str | None = Field(default=None, min_length=1)
    lineage_ids: list[str] | None = Field(default=None, min_length=1, max_length=100)
    section_path: str = ""
    temporal_mode: SearchTemporalMode = "latest"
    latency_mode: SearchLatencyMode = "accurate"
    fusion_mode: FusionMode | None = None
    tree_boost_enabled: bool = True
    historical_tree_boost: bool = False
    at_time: datetime | None = None
    at_tx_time: datetime | None = None
    top_k: int = Field(default=5, ge=1, le=30)
    max_drilldown_sections: int = Field(default=2, ge=1, le=10)
    max_section_chunks: int = Field(default=12, ge=1, le=50)


class TreeDrilldownSection(BaseModel):
    lineage_id: str
    external_id: str
    title: str
    version: int
    section_path: str
    score: float
    matched_by: list[str]
    toc_nodes: list[TocNode]
    chunks: list[ChunkRecord]
    cross_refs: dict[str, list[CrossRefEdge]]
    at_time: datetime
    at_tx_time: datetime


class OutlineCitation(BaseModel):
    lineage_id: str
    external_id: str
    version: int
    section_path: str
    title: str
    page_num: int
    chunk_id: str
    page_source: Literal["search_hit", "indexed_chunk"]


class OutlineRerankResult(BaseModel):
    status: Literal["ok", "no_candidates", "unavailable", "budget_exceeded", "failed"]
    citations: list[OutlineCitation] = Field(default_factory=list)


class RoutedSearchResponse(BaseModel):
    requested_mode: RetrievalRouteMode
    selected_mode: Literal["corpus_hybrid", "tree_drilldown", "blended", "tree_diff"]
    routing_reason: str
    routing_signals: dict[str, Any]
    search: SearchResponse | None = None
    drilldown: list[TreeDrilldownSection] = Field(default_factory=list)
    drilldown_status: Literal["not_requested", "ok", "no_visible_content"] = "not_requested"
    route_ms: float
    search_ms: float = 0.0
    drilldown_ms: float = 0.0
    latency_ms: float
    section_changes: DocumentSectionChanges | None = None
    outline_rerank: OutlineRerankResult | None = None


TocDiffStatus = Literal["unchanged", "added", "removed", "modified", "shifted"]


class TocDiffNode(BaseModel):
    section_path: str
    title: str
    level: int
    status: TocDiffStatus
    page_a: int | None = None
    page_b: int | None = None
    hash_a: str | None = None
    hash_b: str | None = None
    renamed_from: str | None = None
    children: list[TocDiffNode] = Field(default_factory=list)


class AnchorEvolutionPair(BaseModel):
    anchor_id: str
    modality: Modality
    section_path: str
    change_type: Literal["modified", "added", "removed", "shifted", "split", "merged"]
    before: ChunkRecord | None = None
    after: ChunkRecord | None = None


class VersionCompareResult(BaseModel):
    collection: str
    lineage_id: str
    external_id: str
    title: str
    version_a: int
    version_b: int
    toc_diff: list[TocDiffNode] = Field(default_factory=list)
    anchor_changes: list[AnchorEvolutionPair] = Field(default_factory=list)
    lineage_edges: list[LineageEdge] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)
    section_changes: DocumentSectionChanges | None = None


class ProviderHealth(BaseModel):
    role: Literal["embedding", "reranker", "llm"]
    provider: str
    model: str
    base_url: str
    dimensions: int | None = None
    supports_vision: bool = False
    configured: bool = True
    latency_ms: float | None = None
    status: Literal["ready", "unconfigured", "error"] = "ready"
    detail: str = ""


class SystemHealth(BaseModel):
    status: Literal["ok", "degraded"] = "ok"
    version: str = ""
    storage_backend: str
    parser_backend: str
    docling_available: bool
    embedding_dim: int
    cas_blob_count: int = 0
    cas_total_bytes: int = 0
    demo_mode: bool = False
    providers: list[ProviderHealth] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class ProviderRoleSettingsView(BaseModel):
    provider: str
    model: str
    default_model: str = ""
    purposes: dict[ModelPurpose, PurposeModelConfig] = Field(default_factory=dict)
    extra_models: list[str] = Field(default_factory=list)
    base_url: str
    dimensions: int | None = None
    supports_vision: bool = False
    batch_size: int | None = None
    top_n_candidates: int | None = None
    timeout_seconds: float = 60.0
    api_key_env: str = ""
    has_api_key: bool = False
    api_key_masked: str = ""
    api_key_source: Literal["ui", "env", "none"] = "none"


class WebSearchSettingsView(BaseModel):
    provider: WebSearchProvider = "exa_free"
    base_url: str = "https://api.tavily.com"
    max_results: int = 5
    search_depth: Literal["basic", "advanced"] = "basic"
    timeout_seconds: float = 20.0
    api_key_env: str = "TAVILY_API_KEY"
    has_api_key: bool = False
    api_key_masked: str = ""
    api_key_source: Literal["ui", "env", "none"] = "none"


class WebSearchSettingsUpdate(BaseModel):
    provider: WebSearchProvider
    base_url: str = ""
    api_key: str | None = None
    clear_api_key: bool = False
    max_results: int | None = Field(default=None, ge=1, le=20)
    search_depth: Literal["basic", "advanced"] | None = None
    timeout_seconds: float | None = Field(default=None, ge=3.0, le=120.0)


class WebFetchSettingsView(BaseModel):
    fallback_to_builtin: bool = True
    provider: WebFetchProvider = "builtin"
    timeout_seconds: float = 20.0
    has_api_key: bool = False
    api_key_masked: str = ""
    api_key_source: Literal["ui", "env", "none"] = "none"


class WebFetchSettingsUpdate(BaseModel):
    fallback_to_builtin: bool | None = None
    provider: WebFetchProvider
    api_key: str | None = None
    clear_api_key: bool = False
    timeout_seconds: float = Field(default=20.0, ge=3.0, le=120.0)


class ParserSettingsView(BaseModel):
    backend: Literal["docling", "mineru"] = "docling"
    mineru_base_url: str = MINERU_CLOUD_BASE_URL
    mineru_api_key: str = ""
    clear_mineru_api_key: bool = False
    mineru_has_api_key: bool = False
    mineru_api_key_masked: str = ""
    mineru_api_key_source: Literal["ui", "env", "none"] = "none"
    mineru_requires_api_key: bool = False
    enable_page_skip: bool = True
    render_dpi: int = 150
    min_text_chunk_chars: int = 60
    max_text_chunk_chars: int = 1400


class EngineDefaultsView(BaseModel):
    default_fusion_mode: FusionMode = "potas"
    default_tree_boost: bool = True
    default_async_embed: bool = False


class SecurityPostureView(BaseModel):
    bind_host: str
    encryption_enabled: bool = True
    master_key_source: Literal["env", "file"] = "file"
    admin_token_required: bool = False
    allow_local_provider_urls: bool = True


class CollectionCompatibilityWarning(BaseModel):
    collection_name: str
    collection_provider: str
    collection_model: str
    collection_dim: int
    chunk_count: int


class ModelProfileView(BaseModel):
    id: str
    label: str = ""
    role: Literal["embedding", "reranker", "llm"]
    provider: str
    model: str
    base_url: str = ""
    dimensions: int = 1024
    supports_vision: bool = False
    supports_thinking: bool = False
    context_window: int | None = None
    batch_size: int = 8
    top_n_candidates: int = DEFAULT_RERANK_CANDIDATES
    timeout_seconds: float = 60.0
    source: str = "manual"
    has_api_key: bool = False
    api_key_masked: str = ""
    api_key_source: Literal["ui", "env", "none"] = "none"


class ModelProfileUpdate(BaseModel):
    id: str | None = None
    label: str | None = None
    role: Literal["embedding", "reranker", "llm"]
    provider: str
    model: str
    base_url: str = ""
    api_key: str | None = None
    clear_api_key: bool = False
    dimensions: int | None = Field(default=None, ge=16, le=4096)
    supports_vision: bool | None = None
    supports_thinking: bool | None = None
    context_window: int | None = Field(default=None, ge=0, le=20_000_000)
    batch_size: int | None = Field(default=None, ge=1, le=64)
    top_n_candidates: int | None = Field(default=None, ge=1, le=100)
    timeout_seconds: float | None = Field(default=None, ge=3.0, le=300.0)
    source: str | None = None


class ModelCatalogEntry(BaseModel):
    id: str
    model_id: str = ""
    name: str
    provider: str
    provider_label: str = ""
    role_hint: Literal["embedding", "reranker", "llm", "unknown"] = "unknown"
    base_url: str = ""
    dimensions: int | None = None
    supports_vision: bool = False
    supports_thinking: bool = False
    context_window: int | None = None
    max_output: int | None = None
    input_modalities: list[str] = Field(default_factory=list)
    output_modalities: list[str] = Field(default_factory=list)
    open_weights: bool = False
    release_date: str = ""
    description: str = ""
    input_price_per_m: float | None = None
    output_price_per_m: float | None = None
    source: Literal["builtin", "models.dev", "openrouter"] = "builtin"


class ModelCatalogResponse(BaseModel):
    models: list[ModelCatalogEntry] = Field(default_factory=list)
    fetched_at: datetime | None = None
    source: Literal["live", "cache", "builtin"] = "builtin"
    remote_sources: list[str] = Field(default_factory=list)
    detail: str = ""


class SystemSettingsResponse(BaseModel):
    lab: LabConfig = Field(default_factory=LabConfig)
    embedding: ProviderRoleSettingsView
    reranker: ProviderRoleSettingsView
    llm: ProviderRoleSettingsView
    web_search: WebSearchSettingsView
    web_fetch: WebFetchSettingsView
    parser: ParserSettingsView
    engine: EngineDefaultsView
    security: SecurityPostureView
    model_profiles: list[ModelProfileView] = Field(default_factory=list)
    updated_at: datetime | None = None
    collection_warnings: list[CollectionCompatibilityWarning] = Field(default_factory=list)


class ProviderRoleUpdate(BaseModel):
    provider: str
    model: str
    default_model: str | None = None
    purposes: dict[ModelPurpose, PurposeModelConfig] | None = None
    extra_models: list[str] | None = None
    base_url: str
    api_key: str | None = None
    clear_api_key: bool = False
    dimensions: int | None = Field(default=None, ge=64, le=4096)
    supports_vision: bool | None = None
    batch_size: int | None = Field(default=None, ge=1, le=64)
    top_n_candidates: int | None = Field(default=None, ge=1, le=100)
    timeout_seconds: float | None = Field(default=None, ge=3.0, le=300.0)


class SystemSettingsUpdateRequest(BaseModel):
    lab: LabConfig | None = None
    embedding: ProviderRoleUpdate | None = None
    reranker: ProviderRoleUpdate | None = None
    llm: ProviderRoleUpdate | None = None
    web_search: WebSearchSettingsUpdate | None = None
    web_fetch: WebFetchSettingsUpdate | None = None
    parser: ParserSettingsView | None = None
    engine: EngineDefaultsView | None = None
    model_profiles: list[ModelProfileUpdate] | None = None
    deleted_profile_ids: list[str] | None = None


class TestConnectionRequest(BaseModel):
    role: Literal["embedding", "reranker", "llm", "web_search", "web_fetch"]
    provider: str
    model: str = ""
    base_url: str = ""
    profile_id: str | None = None
    test_url: str | None = Field(default=None, max_length=8192)
    fallback_to_builtin: bool = True
    clear_api_key: bool = False
    api_key: str | None = None
    dimensions: int = Field(default=1024, ge=64, le=4096)
    supports_vision: bool = True
    timeout_seconds: float = Field(default=15.0, ge=3.0, le=120.0)


class TestConnectionResponse(BaseModel):
    ok: bool
    role: Literal["embedding", "reranker", "llm", "web_search", "web_fetch"]
    provider: str
    model: str
    latency_ms: float
    dimensions: int | None = None
    detail: str = ""


class FetchModelsRequest(BaseModel):
    role: Literal["embedding", "reranker", "llm"] = "llm"
    provider: str
    base_url: str
    api_key: str | None = None
    profile_id: str | None = None
    timeout_seconds: float = Field(default=12.0, ge=3.0, le=60.0)


class FetchModelsResponse(BaseModel):
    ok: bool
    models: list[dict[str, Any]] = Field(default_factory=list)
    source: Literal["remote", "curated", "fallback"] = "remote"
    detail: str = ""


class ExternalMcpServerCreateRequest(BaseModel):
    id: str | None = None
    name: str
    transport: Literal["http", "stdio"] = "http"
    url: str = ""
    command: str = ""
    args: list[str] = Field(default_factory=list)
    auth_token: str | None = None
    clear_auth_token: bool = False
    enabled: bool = True


class ExternalMcpServerView(BaseModel):
    id: str
    name: str
    transport: Literal["http", "stdio"] = "http"
    url: str = ""
    command: str = ""
    args: list[str] = Field(default_factory=list)
    has_auth_token: bool = False
    auth_token_masked: str = ""
    enabled: bool = True
    status: Literal["untested", "connected", "error"] = "untested"
    last_error: str = ""
    tools: list[dict[str, Any]] = Field(default_factory=list)
    updated_at: str = ""


class CustomSkillCreateRequest(BaseModel):
    id: str | None = None
    name: str
    description: str = ""
    prompt: str
    source_filename: str = ""
    enabled: bool = True


class CustomSkillView(BaseModel):
    scope_type: Literal["platform", "workspace", "personal"] = "platform"
    scope_id: str = "platform"
    version: int = 1
    id: str
    name: str
    description: str = ""
    prompt: str
    source_filename: str = ""
    enabled: bool = True
    builtin: bool = False
    updated_at: str = ""


def ensure_uuid_str(val: UUID | str) -> str:
    return str(val)
