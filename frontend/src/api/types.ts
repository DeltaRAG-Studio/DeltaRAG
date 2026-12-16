export type Modality = "text" | "visual_region";
export type ChunkStatus = "CURRENT" | "STAGED" | "SUPERSEDED";
export type EmbedStatus = "PENDING" | "READY";
export type DiffAction = "reused" | "shifted" | "inserted" | "expired";
export type LineageRelation = "modified" | "split" | "merged";
export type SearchTemporalMode = "latest" | "point_in_time" | "timeline_diff";
export type SearchLatencyMode = "fast" | "accurate";
export type FusionMode = "rrf" | "potas";
export type TocDiffStatus = "unchanged" | "added" | "removed" | "modified" | "shifted";

export interface LineageEdge {
  edge_id: string;
  parent_chunk_id: string;
  child_chunk_id: string;
  relation_type: LineageRelation;
  similarity: number;
  containment_score: number | null;
  parent_section: string;
  child_section: string;
}

export interface CrossRefEdge {
  source_chunk_id: string;
  target_ref_text: string;
  target_section_path: string;
  ref_type: "internal_section" | "table_fig" | "amendment";
}

export interface BBox {
  l: number;
  t: number;
  r: number;
  b: number;
  form_line?: string | null;
}

export interface TocNode {
  node_id: string;
  title: string;
  level: number;
  section_path: string;
  page_num: number | null;
  node_hash: string;
  chunk_count: number;
  visual_count: number;
  structure_confidence?: number;
  children: TocNode[];
}

export interface CollectionInfo {
  collection_id: string;
  name: string;
  description: string;
  embed_provider: string;
  embed_model: string;
  embedding_dim: number;
  embedding_profile_id?: string;
  rerank_provider?: string;
  rerank_model?: string;
  rerank_profile_id?: string;
  requires_vision?: boolean;
  formal_only?: boolean;
  has_vectors?: boolean;
  churn_deletes: number;
  active_chunks: number;
  staged_chunks?: number;
  history_chunks: number;
  document_count: number;
  avg_reuse_ratio?: number | null;
  incremental_commits?: number;
  total_commits?: number;
  reuse_scope?: "incremental" | "cache" | "none";
  created_at: string;
  created_by?: string;
  creator_username?: string;
  creator_avatar_url?: string;
  creator_avatar_color?: string;
  contributors?: CollectionContributor[];
  my_access?: "read" | "write" | "";
  access_mode?: "inherit" | "custom";
  can_manage_access?: boolean;
}

export interface CollectionContributor {
  user_id: string;
  username: string;
  avatar_url?: string;
  avatar_color?: string;
}

export interface DocLineage {
  lineage_id: string;
  collection_id: string;
  external_id: string;
  title: string;
  source_format: string;
  current_version: number;
  is_deleted: boolean;
  page_fingerprints: Record<string, string>;
  active_toc: TocNode[];
  active_text_chunks: number;
  active_visual_chunks: number;
  updated_at: string;
}

export interface StageTimings {
  page_skip_ms: number;
  parse_ms: number;
  diff_ms: number;
  embed_ms: number;
  align_ms: number;
  commit_ms: number;
  total_ms: number;
}

export interface DiffSummary {
  reused: number;
  shifted: number;
  inserted: number;
  expired: number;
  total_new_units: number;
  pages_total: number;
  pages_skipped: number;
  reuse_ratio: number;
  llm_tokens_used: number;
  timings: StageTimings;
}

export interface DiffEvent {
  action: DiffAction;
  modality: Modality;
  chunk_id: string;
  anchor_id: string;
  section_path: string;
  page_num: number | null;
  prev_page_num: number | null;
  exact_hash: string;
  perceptual_hash: string | null;
  text_preview: string;
  prev_text_preview: string | null;
  blob_uri: string | null;
  prev_blob_uri: string | null;
  bbox: BBox | null;
  anchor_match_score: number | null;
  phash_distance: number | null;
  relation_type?: LineageRelation | null;
  related_chunk_ids?: string[];
}

export interface DocVersion {
  version_id: string;
  lineage_id: string;
  version: number;
  committed_at: string;
  toc_tree: TocNode[];
  diff_summary: DiffSummary;
  diff_events: DiffEvent[];
}

export interface ChunkRecord {
  origin_version?: number | null;
  chunk_id: string;
  collection_id: string;
  lineage_id: string;
  anchor_id: string;
  version: number;
  modality: Modality;
  exact_hash: string;
  perceptual_hash: string | null;
  section_path: string;
  text_content: string;
  blob_uri: string | null;
  page_num: number | null;
  bbox: BBox | null;
  valid_from: string;
  valid_to: string | null;
  status: ChunkStatus;
  doc_title: string;
  external_id: string;
  ocr_model?: string;
  ocr_confidence?: number | null;
  needs_visual_verification?: boolean;
}

export interface DiffReceipt {
  collection: string;
  lineage_id: string;
  external_id: string;
  title: string;
  version: number;
  committed_at: string;
  summary: DiffSummary;
  events: DiffEvent[];
  toc_tree: TocNode[];
}

export interface IngestJobStatusView {
  job_id: string;
  status: "QUEUED" | "PARSING" | "COMMITTED" | "READY" | "FAILED";
  lineage_id: string | null;
  version: number | null;
  error_message: string;
}

export interface DeleteReceipt {
  collection: string;
  lineage_id: string;
  external_id: string;
  hard_delete: boolean;
  archived_or_deleted_chunks: number;
  blobs_purged: number;
  elapsed_ms: number;
}

export interface SearchTimings {
  embed_ms: number;
  recall_ms: number;
  rerank_ms: number;
  total_ms: number;
}

export interface SearchHit {
  definitions?: { term: string; definition: string; chunk_id: string; version: number; section_path: string; page_num: number | null }[];
  chunk: ChunkRecord;
  vector_score: number | null;
  visual_score?: number | null;
  bm25_score: number | null;
  tree_prior_score?: number | null;
  rrf_score: number;
  rerank_score: number | null;
  final_score: number;
  context_envelope: string;
  evolution_chain: ChunkRecord[];
  cross_refs?: CrossRefEdge[];
  hop_index?: number;
  expanded_from_chunk_id?: string | null;
  ocr_model?: string;
  ocr_confidence?: number | null;
  needs_visual_verification?: boolean;
}

export type SearchResultStatus = "ok" | "empty" | "degraded_empty" | "not_ready";
export type VectorReadiness =
  | "ready"
  | "partial_pending"
  | "failed_chunks"
  | "mixed"
  | "unknown";

export interface UsageTotals {
  prompt_tokens: number;
  output_tokens: number;
  total_tokens: number;
  events: number;
  input_cost_usd?: number;
  output_cost_usd?: number;
  cost_usd?: number;
  priced_tokens?: number;
  unpriced_tokens?: number;
}

export interface UsageBySource extends UsageTotals {
  source: string;
}

export interface UsageByModel {
  model: string;
  provider?: string;
  model_id?: string;
  prompt_tokens?: number;
  output_tokens?: number;
  total_tokens: number;
  events: number;
  sources: string[];
  input_cost_usd?: number;
  output_cost_usd?: number;
  cost_usd?: number;
  input_price_per_m?: number | null;
  output_price_per_m?: number | null;
  price_source?: string;
  priced?: boolean;
}

export interface UsageByUser extends UsageTotals {
  username?: string;
  user_id: string;
}

export interface UsageByDay {
  day: string;
  prompt_tokens?: number;
  output_tokens?: number;
  total_tokens: number;
  events: number;
  cost_usd?: number;
}

export interface UsagePricingMeta {
  base_currency: string;
  priced_token_share: number;
  unpriced_models: string[];
  fx_rates: Record<string, number>;
  fx_source: string;
  fx_updated_at: string | null;
  catalog_source: string;
}

export interface UsageSummary {
  tenant_id: string;
  days: number;
  scope: "workspace" | "me";
  actor?: string;
  totals: UsageTotals;
  estimated_events: number;
  estimated_share: number;
  pricing?: UsagePricingMeta;
  by_source: UsageBySource[];
  by_model: UsageByModel[];
  by_user: UsageByUser[];
  by_day: UsageByDay[];
}

export interface ApiKeyScope {
  scope: string;
  description: string;
}

export interface ApiKeyView {
  key_id: string;
  name: string;
  prefix: string;
  scopes: string[];
  created_by: string;
  created_at: string | null;
  last_used_at: string | null;
  revoked: boolean;
}

export interface BenchmarkCustomDataset {
  documents: { external_id: string; title?: string; content: string }[];
  queries: BenchmarkQuery[];
}

export interface BenchmarkQuery {
  query: string;
  qrels: Record<string, number>;
}

export interface BenchmarkBaseline {
  system: string;
  metric: string;
  value: number;
  source: string;
  url: string;
  delta?: number;
}

export interface BenchmarkDataset {
  id: string;
  label: string;
  label_zh: string;
  description: string;
  description_zh: string;
  documents: number;
  queries: number;
  available: boolean;
  demo_restricted?: boolean;
  comparable: boolean;
  source: string;
  source_url?: string;
  baselines: BenchmarkBaseline[];
}

export interface ResearchMetric {
  label: string;
  label_zh: string;
  value: string;
  comparable: boolean;
}

export interface ResearchLink {
  label: string;
  label_zh: string;
  href: string;
}

export interface ResearchReport {
  id: string;
  label: string;
  label_zh: string;
  sha256: string;
  release_url: string;
  asset: string;
}

export interface ResearchStudy {
  id: string;
  title: string;
  title_zh: string;
  method: string;
  method_zh: string;
  scope: string;
  scope_zh: string;
  semantics: "historical_frozen" | "candidate";
  comparison: "frozen_protocol" | "within_protocol" | "not_comparable";
  gold: boolean;
  verified: boolean;
  runnable: false;
  metrics: ResearchMetric[];
  cli: string[];
  dataset_path: string;
  sources: ResearchLink[];
  reports: ResearchReport[];
}

export interface ResearchCatalog {
  release_tag: string;
  runnable: false;
  studies: ResearchStudy[];
}

export interface ResearchReplay {
  study_id: string;
  verified: boolean;
  columns: Array<{ key: string; label: string; label_zh: string }>;
  rows: Array<Record<string, string>>;
}

export interface BenchmarkTraceHit {
  external_id: string;
  title: string;
  version: number;
  section: string;
  score: number;
  vector: number | null;
  visual?: number | null;
  lexical: number | null;
  rrf?: number | null;
  rerank: number | null;
  tree_prior: number | null;
  modality: string;
  snippet?: string;
}

export interface BenchmarkQueryTimings {
  embed_ms: number;
  tree_prior_ms: number;
  recall_ms: number;
  rerank_ms: number;
  total_ms: number;
}

export interface BenchmarkPerQuery {
  index?: number;
  query: string;
  expected: string[];
  retrieved: string[];
  "ndcg@10": number;
  "mrr@10": number;
  "recall@5": number;
  latency_ms: number;
  timings?: BenchmarkQueryTimings;
  fused_candidates?: number;
  unique_docs?: number;
  channels: SearchChannelReport;
  degradations: SearchDegradation[];
  hits: BenchmarkTraceHit[];
}

export interface BenchmarkIndexedDocEvent {
  index: number;
  external_id: string;
  title: string;
  chunks: number;
  reused: number;
  inserted: number;
  reuse_ratio: number;
  timings: {
    parse_ms: number;
    diff_ms: number;
    embed_ms: number;
    commit_ms: number;
    total_ms: number;
  };
}

export interface BenchmarkIndexingSummary {
  skipped: boolean;
  chunks_total: number;
  chunks_reused: number;
  chunks_inserted: number;
  avg_parse_ms: number;
  avg_diff_ms: number;
  avg_embed_ms: number;
  avg_commit_ms: number;
  recent_docs?: BenchmarkIndexedDocEvent[];
}

export interface BenchmarkLiveEvent {
  ts: string;
  kind: string;
  message: string;
  meta?: Record<string, unknown>;
}

export interface BenchmarkLiveState {
  stage: "queued" | "loading" | "indexing" | "querying" | "completed" | "failed";
  active_item: string;
  active_index: number;
  docs_total: number;
  docs_done: number;
  queries_total: number;
  queries_done: number;
  started_at?: string;
  elapsed_ms: number;
  indexing: BenchmarkIndexingSummary;
  querying: {
    running_ndcg10: number;
    running_mrr10: number;
    running_recall5: number;
    running_recall10: number;
    avg_embed_ms: number;
    avg_tree_prior_ms: number;
    avg_recall_ms: number;
    avg_rerank_ms: number;
    avg_total_ms: number;
    channel_totals: SearchChannelReport;
    latest_trace: BenchmarkPerQuery | null;
    recent_traces: BenchmarkPerQuery[];
  };
  retrieval_config: Record<string, unknown>;
  events: BenchmarkLiveEvent[];
}

export interface BenchmarkResult {
  dataset: string;
  mode: "sample" | "full";
  documents: number;
  queries: number;
  metrics: {
    "ndcg@10": number;
    "mrr@10": number;
    "recall@5": number;
    "recall@10": number;
    p50_latency_ms: number;
    p95_latency_ms: number;
  };
  per_query: BenchmarkPerQuery[];
  comparisons: BenchmarkBaseline[];
  comparable: boolean;
  comparison_note: string;
  comparison_blocker?: "mock" | "degraded" | null;
  degraded_queries?: number;
  duration_ms: number;
  retrieval_config: Record<string, unknown>;
  indexing_summary?: BenchmarkIndexingSummary;
}

export interface BenchmarkRun {
  run_id: string;
  dataset: string;
  collection?: string | null;
  mode: "sample" | "full";
  status: "queued" | "running" | "completed" | "failed";
  progress: { phase: string; done: number; total: number };
  created_at: string;
  finished_at: string | null;
  error: string;
  live?: BenchmarkLiveState | null;
  result: BenchmarkResult | null;
}

export interface SearchDegradation {
  code: string;
  severity: "info" | "warning";
  detail: string;
}

export interface SearchChannelReport {
  dense_text: number;
  dense_visual: number;
  lexical: number;
  tree: number;
}

export interface SearchResponse {
  evidence_gaps?: string[];
  identifier_match?: "none" | "exact" | "rescued";
  embedding_skipped_exact?: boolean;
  rerank_skipped_exact?: boolean;
  collection: string;
  query: string;
  temporal_mode: SearchTemporalMode;
  latency_mode: SearchLatencyMode;
  fusion_mode?: FusionMode;
  tree_boost_enabled?: boolean;
  index_freshness?: "ready" | "partial_pending";
  result_status?: SearchResultStatus;
  vector_readiness?: VectorReadiness;
  channels?: SearchChannelReport;
  degradations?: SearchDegradation[];
  chunk_counts?: Record<string, number>;
  at_time: string | null;
  at_tx_time?: string | null;
  snapshot_valid_time?: string | null;
  snapshot_tx_time?: string | null;
  hits: SearchHit[];
  timings: SearchTimings;
  section_changes?: DocumentSectionChanges | null;
  outline_rerank?: OutlineRerankResult | null;
}

export interface OutlineRerankResult {
  status: "ok" | "no_candidates" | "unavailable" | "budget_exceeded" | "failed";
  citations: {
    lineage_id: string;
    external_id: string;
    version: number;
    section_path: string;
    title: string;
    page_num: number;
    chunk_id: string;
  }[];
}

export interface SectionChange {
  change_type: "added" | "removed" | "moved" | "renamed" | "modified";
  title: string;
  section_path: string;
  previous_section_path?: string | null;
  page_a?: number | null;
  page_b?: number | null;
  content_changed: boolean;
}

export interface DocumentSectionChanges {
  lineage_id: string;
  external_id: string;
  version_a: number;
  version_b: number;
  total_changes: number;
  changes: SectionChange[];
}

export interface TocDiffNode {
  section_path: string;
  title: string;
  level: number;
  status: TocDiffStatus;
  page_a: number | null;
  page_b: number | null;
  hash_a: string | null;
  hash_b: string | null;
  children: TocDiffNode[];
}

export interface AnchorEvolutionPair {
  anchor_id: string;
  modality: Modality;
  section_path: string;
  change_type: "modified" | "added" | "removed" | "shifted" | "split" | "merged";
  before: ChunkRecord | null;
  after: ChunkRecord | null;
}

export interface VersionCompareResult {
  collection: string;
  lineage_id: string;
  external_id: string;
  title: string;
  version_a: number;
  version_b: number;
  toc_diff: TocDiffNode[];
  anchor_changes: AnchorEvolutionPair[];
  summary: Record<string, number>;
}

export interface BrowseTreeResponse {
  collection: string;
  lineage_id: string;
  external_id: string;
  title: string;
  version: number;
  section_path: string;
  toc_tree: TocNode[];
  chunks: ChunkRecord[];
}

export interface RecentCommitItem {
  version_id: string;
  lineage_id: string;
  external_id: string;
  title: string;
  source_format: string;
  version: number;
  committed_at: string;
  diff_summary: DiffSummary;
}

export interface ProviderHealth {
  role: "embedding" | "reranker" | "llm";
  provider: string;
  model: string;
  base_url: string;
  dimensions: number | null;
  supports_vision: boolean;
  configured: boolean;
  latency_ms: number | null;
  status: "ready" | "unconfigured" | "error";
  detail: string;
}

export interface SystemHealth {
  status: "ok" | "degraded";
  version: string;
  storage_backend: string;
  parser_backend: string;
  docling_available: boolean;
  embedding_dim: number;
  cas_blob_count: number;
  cas_total_bytes: number;
  demo_mode?: boolean;
  providers: ProviderHealth[];
}

export interface McpHarnessItem {
  id: string;
  name: string;
  kind: "deeplink_and_local" | "local" | "deeplink" | "cli";
  deeplink?: string;
  config_path?: string;
  cli_command?: string;
  can_local_install: boolean;
}

export interface McpConfigResponse {
  shared_db_credentials?: boolean;
  resolved_base_url?: string;
  ssl_detected?: boolean;
  stdio: Record<string, unknown>;
  streamable_http: Record<string, unknown>;
  harnesses?: McpHarnessItem[];
  tools: {
    name: string;
    description: string;
    params: string[];
    scopes?: string[];
  }[];
}

export interface SampleDatasetInfo {
  id: string;
  category?: "static" | "dynamic";
  title_zh: string;
  title_en: string;
  desc_zh: string;
  desc_en: string;
  docs_count: number;
  commits_count: number;
  source_url: string;
  cases: Array<{
    query: string;
    expected_sources: string[];
    answer?: string;
    at_time?: string;
  }>;
  unavailable_reason: "missing" | "vision" | null;
  included?: boolean;
  remote?: boolean;
  downloadable?: boolean;
  setup?: string;
  tags: string[];
}

export type ModelPurpose = "title" | "follow_ups" | "writing";
export type PurposeModel = { enabled: boolean; model: string };
export type PurposeModels = Partial<Record<ModelPurpose, PurposeModel>>;

export type ReasoningEffort = "default" | "off" | "low" | "medium" | "high";

export interface ChatModelOption {
  id: string;
  label: string;
  supports_vision: boolean;
  supports_thinking: boolean;
}

export interface ChatSkillOption {
  scope_type?: CustomSkillView["scope_type"];
  id: string;
  name_zh: string;
  name_en: string;
  desc_zh: string;
  desc_en: string;
  builtin?: boolean;
  source_filename?: string;
}

export interface ChatToolOption {
  name: string;
  description: string;
  source?: "builtin_mcp" | "web_search" | "external_mcp";
  provider?: string;
  server_name?: string;
  configured?: boolean;
}

export interface ChatMetaResponse {
  default_model: string;
  default_mcp_tools?: string[] | null;
  default_skills?: string[] | null;
  default_utility_model?: string;
  model_purposes?: Partial<Record<ModelPurpose, boolean>>;
  llm_configured: boolean;
  web_search_configured?: boolean;
  web_search_provider?: "none" | "tavily" | "exa" | "exa_free" | "deepseek";
  models: ChatModelOption[];
  skills: ChatSkillOption[];
  tools: ChatToolOption[];
}

export interface ChatConversation {
  conversation_id: string;
  collection_name: string;
  title: string;
  model: string;
  created_at: string;
  updated_at: string;
  message_count?: number;
}

export interface ChatAttachmentMeta {
  name: string;
  mime_type: string;
  kind: "image" | "document";
  preview_uri?: string;
  size?: number;
  indexed_to_kb?: boolean;
}

export interface ChatToolCallRecord {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  result?: Record<string, unknown>;
  latency_ms?: number;
  status: "running" | "done" | "error";
}

export interface ChatMessage {
  follow_ups?: string[];
  message_id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  thinking: string;
  tool_calls: ChatToolCallRecord[];
  attachments: ChatAttachmentMeta[];
  model: string;
  reasoning_effort: ReasoningEffort;
  created_at: string;
}

export type ConversationShareScope = "workspace" | "tenants" | "public";

export interface ConversationShare {
  token: string;
  scope: ConversationShareScope;
  tenant_ids: string[];
  allow_clone: boolean;
  created_at: string;
  url_path: string;
}

export interface SharedConversationMessage {
  message_id: string;
  role: "user" | "assistant";
  content: string;
  thinking: string;
  tool_calls: ChatToolCallRecord[];
  model: string;
  reasoning_effort: string;
  created_at: string;
}

export interface SharedConversation extends ConversationShare {
  can_clone: boolean;
  requires_login: boolean;
  conversation: {
    title: string;
    model: string;
    collection_name: string;
    created_at: string;
    message_count: number;
  };
  messages: SharedConversationMessage[];
}

export interface EditorDocumentContent {
  external_id: string;
  title: string;
  source_format: string;
  version: number;
  editable: boolean;
  content: string;
  chunk_count: number;
  reason: string;
}

export interface EditorAssistPayload {
  action:
    | "improve"
    | "expand"
    | "shorten"
    | "continue"
    | "outline"
    | "summarize"
    | "translate"
    | "tone"
    | "custom";
  text: string;
  instruction?: string;
  locale?: string;
}

export interface ProviderRoleSettingsView {
  provider: string;
  model: string;
  default_model?: string;
  purposes?: PurposeModels;
  extra_models?: string[];
  base_url: string;
  dimensions: number | null;
  supports_vision: boolean;
  batch_size: number | null;
  top_n_candidates: number | null;
  timeout_seconds: number;
  api_key_env: string;
  has_api_key: boolean;
  api_key_masked: string;
  api_key_source: "ui" | "env" | "none";
}

export interface WebSearchSettingsView {
  provider: "none" | "tavily" | "exa" | "exa_free" | "deepseek";
  base_url: string;
  max_results: number;
  search_depth: "basic" | "advanced";
  timeout_seconds: number;
  api_key_env: string;
  has_api_key: boolean;
  api_key_masked: string;
  api_key_source: "ui" | "env" | "none";
}

export interface WebSearchSettingsUpdate {
  provider: "none" | "tavily" | "exa" | "exa_free" | "deepseek";
  base_url?: string;
  api_key?: string | null;
  clear_api_key?: boolean;
  max_results?: number;
  search_depth?: "basic" | "advanced";
  timeout_seconds?: number;
}

export type WebFetchProvider = "none" | "builtin" | "exa" | "firecrawl" | "deepseek" | "jina";

export interface WebFetchSettingsUpdate {
  fallback_to_builtin?: boolean;
  provider: WebFetchProvider;
  timeout_seconds: number;
  api_key?: string;
  clear_api_key?: boolean;
}

export interface WebFetchSettingsView extends Pick<WebFetchSettingsUpdate, "provider" | "timeout_seconds" | "fallback_to_builtin"> {
  has_api_key: boolean;
  api_key_masked: string;
  api_key_source: "ui" | "env" | "none";
}

export interface ParserSettingsView {
  backend: "docling" | "mineru";
  mineru_base_url: string;
  mineru_api_key?: string;
  clear_mineru_api_key?: boolean;
  mineru_has_api_key?: boolean;
  mineru_api_key_masked?: string;
  mineru_api_key_source?: "ui" | "env" | "none";
  mineru_requires_api_key?: boolean;
  enable_page_skip: boolean;
  render_dpi: number;
  min_text_chunk_chars: number;
  max_text_chunk_chars: number;
}

export interface EngineDefaultsView {
  default_fusion_mode: FusionMode;
  default_tree_boost: boolean;
  default_async_embed: boolean;
}

export interface LabSettingsView {
  historical_evidence_warnings: boolean;
  clause_evidence_selection: boolean;
  snapshot_citation_binding: boolean;
  exact_identifier_retrieval: boolean;
  structural_recall_rescue: boolean;
  adaptive_reranking: boolean;
  adaptive_tree_weight: boolean;
  exact_query_bypass: boolean;
  reuse_leaf_vectors: boolean;
  intent_routing_default: boolean;
  adaptive_outline_rerank: boolean;
  cost_aware_ingest: boolean;
  term_dependencies: boolean;
  auto_index_maintenance: boolean;
  search_model_cache: boolean;
  routed_retrieval_default: boolean;
  historical_tree_boost_default: boolean;
  async_ingest_pipeline: boolean;
  tree_diff_change_routing: boolean;
  rrf_visual_slot_reservation_no_rerank: boolean;
  login_prism_stage: boolean;
}

export type LabSettingsUpdate = Partial<LabSettingsView>;

export interface SecurityPostureView {
  bind_host: string;
  encryption_enabled: boolean;
  master_key_source: "env" | "file";
  admin_token_required: boolean;
  allow_local_provider_urls: boolean;
}

export interface CollectionCompatibilityWarning {
  collection_name: string;
  collection_provider: string;
  collection_model: string;
  collection_dim: number;
  chunk_count: number;
}

export interface SystemSettingsResponse {
  embedding: ProviderRoleSettingsView;
  reranker: ProviderRoleSettingsView;
  llm: ProviderRoleSettingsView;
  web_search: WebSearchSettingsView;
  web_fetch: WebFetchSettingsView;
  parser: ParserSettingsView;
  engine: EngineDefaultsView;
  lab?: LabSettingsView;
  security: SecurityPostureView;
  model_profiles?: ModelProfileView[];
  updated_at: string | null;
  collection_warnings: CollectionCompatibilityWarning[];
}

export type ModelRole = "embedding" | "reranker" | "llm";

export interface ModelProfileView {
  id: string;
  label: string;
  role: ModelRole;
  provider: string;
  model: string;
  base_url: string;
  dimensions: number;
  supports_vision: boolean;
  supports_thinking: boolean;
  context_window: number | null;
  batch_size: number;
  top_n_candidates: number;
  timeout_seconds: number;
  source: string;
  has_api_key: boolean;
  api_key_masked: string;
  api_key_source: "ui" | "env" | "none";
}

export interface ModelProfileUpdate {
  id?: string | null;
  label?: string | null;
  role: ModelRole;
  provider: string;
  model: string;
  base_url?: string;
  api_key?: string | null;
  clear_api_key?: boolean;
  dimensions?: number | null;
  supports_vision?: boolean | null;
  supports_thinking?: boolean | null;
  context_window?: number | null;
  batch_size?: number | null;
  top_n_candidates?: number | null;
  timeout_seconds?: number | null;
  source?: string | null;
}

export interface ModelCatalogEntry {
  id: string;
  model_id: string;
  name: string;
  provider: string;
  provider_label: string;
  role_hint: ModelRole | "unknown";
  base_url: string;
  dimensions: number | null;
  supports_vision: boolean;
  supports_thinking: boolean;
  context_window: number | null;
  max_output: number | null;
  input_modalities: string[];
  output_modalities: string[];
  open_weights: boolean;
  release_date: string;
  description: string;
  input_price_per_m?: number | null;
  output_price_per_m?: number | null;
  source: "builtin" | "models.dev" | "openrouter";
}

export interface ModelCatalogResponse {
  models: ModelCatalogEntry[];
  fetched_at: string | null;
  source: "live" | "cache" | "builtin";
  remote_sources: string[];
  detail: string;
}

export interface ProviderRoleUpdate {
  provider: string;
  model: string;
  default_model?: string | null;
  purposes?: PurposeModels;
  extra_models?: string[] | null;
  base_url: string;
  api_key?: string | null;
  clear_api_key?: boolean;
  dimensions?: number | null;
  supports_vision?: boolean | null;
  batch_size?: number | null;
  top_n_candidates?: number | null;
  timeout_seconds?: number | null;
}

export interface SystemSettingsUpdateRequest {
  embedding?: ProviderRoleUpdate;
  reranker?: ProviderRoleUpdate;
  llm?: ProviderRoleUpdate;
  web_search?: WebSearchSettingsUpdate;
  web_fetch?: WebFetchSettingsUpdate;
  parser?: ParserSettingsView;
  engine?: EngineDefaultsView;
  lab?: LabSettingsUpdate;
  model_profiles?: ModelProfileUpdate[];
  deleted_profile_ids?: string[];
}

export interface TestConnectionRequest {
  role: "embedding" | "reranker" | "llm" | "web_search" | "web_fetch";
  provider: string;
  model: string;
  base_url: string;
  profile_id?: string;
  test_url?: string;
  fallback_to_builtin?: boolean;
  clear_api_key?: boolean;
  api_key?: string | null;
  dimensions?: number;
  supports_vision?: boolean;
  timeout_seconds?: number;
}

export interface TestConnectionResponse {
  ok: boolean;
  role: "embedding" | "reranker" | "llm" | "web_search" | "web_fetch";
  provider: string;
  model: string;
  latency_ms: number;
  dimensions: number | null;
  detail: string;
}

export interface FetchModelsRequest {
  role: "embedding" | "reranker" | "llm";
  provider: string;
  base_url: string;
  api_key?: string | null;
  timeout_seconds?: number;
}

export interface RemoteModelItem {
  id: string;
  owned_by?: string;
}

export interface UpdateCheckResult {
  stale?: boolean;
  status: "ok" | "no_releases" | "error";
  current_version: string;
  latest_version: string;
  has_update: boolean;
  repo_url: string;
  release_url: string;
  release_name: string;
  release_tag: string;
  release_body: string;
  published_at: string;
  detail: string;
}

export interface FetchModelsResponse {
  ok: boolean;
  source: "remote" | "curated" | "fallback";
  models: RemoteModelItem[];
  detail: string;
}

export interface ExternalMcpToolDef {
  name: string;
  description: string;
  inputSchema?: Record<string, unknown>;
}

export interface ExternalMcpServerView {
  id: string;
  name: string;
  transport: "http" | "stdio";
  url: string;
  command: string;
  args: string[];
  has_auth_token: boolean;
  auth_token_masked: string;
  enabled: boolean;
  status: "untested" | "connected" | "error";
  last_error: string;
  tools: ExternalMcpToolDef[];
  updated_at: string;
}

export interface ExternalMcpServerCreateRequest {
  name: string;
  transport: "http" | "stdio";
  url?: string;
  command?: string;
  args?: string[];
  auth_token?: string | null;
  enabled?: boolean;
}

export interface BuiltinSkillView {
  id: string;
  name_zh: string;
  name_en: string;
  desc_zh: string;
  desc_en: string;
  prompt: string;
  builtin: true;
  enabled: boolean;
}

export interface CustomSkillView {
  scope_type: "platform" | "workspace" | "personal";
  scope_id: string;
  version: number;
  id: string;
  name: string;
  description: string;
  prompt: string;
  source_filename: string;
  enabled: boolean;
  builtin: false;
  updated_at: string;
}

export interface SkillsListResponse {
  builtin: BuiltinSkillView[];
  custom: CustomSkillView[];
}

export interface CustomSkillCreateRequest {
  name: string;
  description?: string;
  prompt: string;
  enabled?: boolean;
}

export type UserRole = "admin" | "member" | "viewer" | "pending";

export interface WorkspaceSsoOptions {
  display_name?: string;
  scopes?: string;
  auth_method?: "auto" | "client_secret_basic" | "client_secret_post";
  prompt?: "" | "login" | "select_account" | "consent";
  email_claim?: string;
  username_claim?: string;
  allowed_domains?: string[];
  require_email_verified?: boolean;
  force_sso?: boolean;
  admins_keep_password?: boolean;
}

export interface WorkspaceSsoSettings {
  issuer: string;
  client_id: string;
  has_secret: boolean;
  revision: string;
  tested_at: string | null;
  enabled: boolean;
  linked: boolean;
  can_manage: boolean;
  callback_url: string;
  login_url: string;
  options?: WorkspaceSsoOptions;
}

export interface TenantView {
  tenant_id: string;
  name: string;
  slug: string;
  plan: "personal" | "team" | "enterprise";
  created_at: string;
  member_count?: number;
  collection_count?: number;
  owner_user_id?: string;
  access_status?: "active" | "disabled" | "banned";
  access_reason?: string;
}

export interface UserView {
  user_id: string;
  email: string;
  username: string;
  role: UserRole;
  effective_role?: UserRole;
  tenant_id: string;
  tenant_ids: string[];
  home_tenant_id?: string | null;
  sso_workspace_id?: string;
  tenant_roles?: Record<string, UserRole>;
  avatar_color: string;
  avatar_url?: string;
  bio?: string;
  title?: string;
  is_active: boolean;
  access_status?: "active" | "disabled" | "banned";
  access_reason?: string;
  permissions: string[];
  created_at: string;
  email_verified?: boolean;
  required_terms_version?: string | null;
  oauth_accounts?: { provider: string; email: string; linked_at: string }[];
  passkeys?: { credential_id: string; name: string; created_at: string }[];
  profile_visibility?: "public" | "private";
  people_enabled?: boolean;
}

export interface DemoStatusInfo {
  enabled: boolean;
  workspace_name: string;
  reset_interval_hours: number;
  readonly: boolean;
  max_chat_turns: number;
  max_chat_message_chars: number;
  allowed_benchmark_datasets: string[];
}

export interface AuthStatusResponse {
  initialized: boolean;
  total_users: number;
  total_tenants: number;
  allow_open_signup: boolean;
  default_signup_role: "member" | "viewer" | "pending";
  min_password_length: number;
  session_ttl_hours: number;
  allowed_email_domains: string[];
  allow_workspace_creation: boolean;
  current_user: UserView | null;
  active_tenant: TenantView | null;
  tenants: TenantView[];
  demo_mode?: boolean;
  demo?: DemoStatusInfo;
  login_prism_stage?: boolean;
  platform_contact_email?: string | null;
  access_block?: {
    code: "access_blocked";
    scope: "user" | "workspace";
    status: "disabled" | "banned";
    reason?: string;
    message?: string;
    appeal_email?: string;
    recovery_tenant_ids?: string[];
    tenant_id?: string;
  } | null;
  appeal_contact_user_id?: string;
}

export interface VisualizationVersionPoint {
  version_id: string;
  version: number;
  committed_at: string;
  valid_from: string;
  reuse_ratio: number;
  reused: number;
  shifted: number;
  inserted: number;
  expired: number;
  active_count: number;
  staged_count: number;
  history_count: number;
  toc_node_count: number;
}

export interface VisualizationLineage {
  lineage_id: string;
  external_id: string;
  title: string;
  source_format: string;
  current_version: number;
  is_deleted: boolean;
  active_text_chunks: number;
  active_visual_chunks: number;
  created_at: string;
  updated_at: string;
  versions: VisualizationVersionPoint[];
}

export interface VisualizationChunkPoint {
  chunk_id: string;
  lineage_id: string;
  doc_title: string;
  external_id: string;
  version: number;
  partition: "active" | "staged" | "history";
  modality: "text" | "visual_region";
  section_path: string;
  section_depth: number;
  page_num: number | null;
  reading_order: number;
  valid_from: string;
  valid_to: string | null;
  tx_from: string;
  embed_status: string;
  text_preview: string;
}

export interface CollectionVisualizationResponse {
  collection: {
    name: string;
    embedding_dim: number;
    embed_model: string;
    active_chunks: number;
    staged_chunks: number;
    history_chunks: number;
    storage_backend: string;
  };
  summary: {
    total_lineages: number;
    active_lineages: number;
    archived_lineages: number;
    total_versions: number;
    total_toc_nodes: number;
    text_chunks: number;
    visual_chunks: number;
    avg_reuse_ratio: number | null;
  };
  lineages: VisualizationLineage[];
  points: VisualizationChunkPoint[];
  truncated: boolean;
}

export interface AuthPolicyResponse {
  allow_open_signup: boolean;
  default_signup_role: "member" | "viewer" | "pending";
  min_password_length: number;
  session_ttl_hours: number;
  allowed_email_domains: string[];
  allow_workspace_creation: boolean;
}

export interface PasskeyCreationOptions {
  challenge: string;
  rp: { name: string; id: string };
  user: { id: string; name: string; displayName: string };
  pubKeyCredParams: { type: "public-key"; alg: number }[];
  timeout: number;
  attestation: "none";
  authenticatorSelection: {
    residentKey: "preferred";
    userVerification: "preferred";
  };
  excludeCredentials: { type: "public-key"; id: string }[];
}

export interface PasskeyRequestOptions {
  challenge: string;
  timeout: number;
  rpId: string;
  userVerification: "preferred";
}

export interface PasskeyVerifyPayload {
  id: string;
  name?: string;
  response: Record<string, string>;
}

export interface WorkspaceInvite {
  invite_id: string;
  email: string;
  role: string;
  expires_at: string;
  expired: boolean;
  created_at: string;
  status?: "pending" | "declined";
  decline_reason?: string;
}

export interface PeopleMember {
  user_id: string;
  username: string;
  email: string;
  avatar_url: string;
  avatar_color?: string;
  role: string;
  profile_public: boolean;
  title?: string;
  bio?: string;
}

export interface PublicProfile {
  user_id: string;
  username: string;
  email: string;
  avatar_url: string;
  avatar_color: string;
  title: string;
  bio: string;
}

export interface JoinLink {
  link_id: string;
  role: string;
  expires_at: string;
  expired: boolean;
  max_uses: number;
  use_count: number;
  created_at: string;
  token: string;
  url: string;
}

export interface JoinLinkPreview {
  workspace: string;
  role: string;
  expires_at: string;
  remaining_uses: number;
}

export interface PeopleInvite {
  invite_id: string;
  tenant_id: string;
  workspace: string;
  role: string;
  inviter: string;
  expires_at: string;
  created_at: string;
}

export interface PeopleDirectory {
  members: PeopleMember[];
  incoming: PeopleInvite[];
}

export interface CustomOauthProvider {
  id: string;
  name: string;
  enabled: boolean;
  client_id: string;
  has_secret: boolean;
  authorize_url: string;
  token_url: string;
  userinfo_url: string;
  issuer: string;
  jwks_url: string;
  token_auth_method: "client_secret_post" | "client_secret_basic";
  configuration_error: string;
  scopes: string;
  icon_url: string;
  callback_url: string;
}

export interface AuthProviders {
  github: boolean;
  google: boolean;
  passkey: boolean;
  email_verification: boolean;
  password_reset: boolean;
  custom: { id: string; name: string; has_icon: boolean }[];
}

export interface WorkspaceInviteResult {
  status: "joined" | "invited";
  email: string;
  role: string;
  tenant_id: string;
  invite_id?: string;
  token?: string;
  invite_url?: string;
  email_sent?: boolean;
  expires_at?: string;
}

export interface IdentityProviderConfig {
  enabled: boolean;
  client_id: string;
  has_secret: boolean;
  callback_url: string;
}

export interface IdentityConfig {
  public_base_url: string;
  resolved_base_url: string;
  oauth: {
    github: IdentityProviderConfig;
    google: IdentityProviderConfig;
    custom: CustomOauthProvider[];
  };
  smtp: {
    enabled: boolean;
    host: string;
    port: number;
    username: string;
    from_address: string;
    from_name: string;
    security: "starttls" | "ssl" | "none";
    require_verification: boolean;
    allow_password_reset: boolean;
    has_password: boolean;
  };
}

export interface IdentityConfigUpdate {
  public_base_url?: string;
  oauth?: {
    github?: { enabled?: boolean; client_id?: string; client_secret?: string; clear_secret?: boolean };
    google?: { enabled?: boolean; client_id?: string; client_secret?: string; clear_secret?: boolean };
    custom?: {
      id?: string;
      name: string;
      enabled?: boolean;
      client_id?: string;
      client_secret?: string;
      clear_secret?: boolean;
      authorize_url?: string;
      token_url?: string;
      userinfo_url?: string;
      issuer?: string;
      jwks_url?: string;
      token_auth_method?: "client_secret_post" | "client_secret_basic";
      scopes?: string;
      icon_url?: string;
    }[];
  };
  smtp?: Record<string, string | number | boolean>;
}

export interface CollectionAccessMember {
  user_id: string;
  username: string;
  email: string;
  avatar_url: string;
  avatar_color: string;
  effective_role: string;
  access: "read" | "write" | "none";
  locked: boolean;
}

export interface CollectionAccessDetail {
  mode: "inherit" | "custom";
  members: CollectionAccessMember[];
}

export interface ImChannel {
  channel_id: string;
  platform: "telegram" | "feishu" | "wechat" | "qq";
  name: string;
  mode: string;
  enabled: boolean;
  collection_name: string;
  locale: string;
  credentials_configured: boolean;
  callback_url: string;
  workspace_bound?: boolean;
  action_required?: string;
  last_error: string;
  last_message_at: string;
  created_at: string;
}

export interface ImChannelUpsert {
  platform: ImChannel["platform"];
  name: string;
  mode: string;
  enabled: boolean;
  collection_name: string;
  locale: string;
  credentials: Record<string, string>;
}

export interface InfrastructureItem {
  id: string;
  name: string;
  active: boolean;
  mode: string;
  endpoint: string;
}

export interface ProviderKeyInput {
  provider: "openai_compat" | "dashscope" | "jina" | "deepseek" | "vllm";
  base_url: string;
  label: string;
  models: string[];
  enabled: boolean;
  key: string;
}

export interface ProviderKeyView extends Omit<ProviderKeyInput, "key"> {
  id: string;
  masked_key: string;
  cooldown_seconds: number;
}

export interface PlatformConfigImportPlan {
  changes: { path: string; before: unknown; after: unknown }[];
  skipped: string[];
  revision: string;
  applied: boolean;
}
