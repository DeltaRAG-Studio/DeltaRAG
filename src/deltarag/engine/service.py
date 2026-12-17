from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

import httpx

from deltarag import __version__
from deltarag.auth import RBACManager
from deltarag.config import (
    DEFAULT_RERANK_CANDIDATES,
    JINA_BASE_URL,
    WEB_SEARCH_URLS,
    DeltaRAGConfig,
    EmbeddingModelConfig,
    LabConfig,
    LLMModelConfig,
    ModelProfileConfig,
    ModelPurpose,
    PurposeModelConfig,
    RerankerModelConfig,
    WebFetchConfig,
    WebSearchConfig,
    enforce_demo_config,
    jina_vision_capable,
    load_config,
    normalize_mineru_base_url,
)
from deltarag.dashscope_endpoints import (
    compatible_model_base,
    dashscope_compatible_url,
    dashscope_endpoint_changed,
    saved_model_endpoint_matches,
)
from deltarag.engine.api_keys import (
    generate_key,
    hash_key,
    key_can,
    normalise_scopes,
    public_key_view,
)
from deltarag.engine.benchmark import BENCHMARK_TENANT, BenchmarkRunner
from deltarag.engine.benchmark_datasets import list_datasets
from deltarag.engine.change_retrieval import section_changes
from deltarag.engine.chat_engine import ChatStreamBroker
from deltarag.engine.chat_usage import record_chat_usage
from deltarag.engine.demo_mode import (
    DEMO_BOOTSTRAP_STATE_KEY,
    DemoRateLimiter,
    bootstrap_demo_environment,
)
from deltarag.engine.demo_seed import seed_demo_documents
from deltarag.engine.diff_engine import DeltaDiffEngine
from deltarag.engine.editor_assets import parse_inline_images
from deltarag.engine.evidence_gap import evidence_gaps
from deltarag.engine.extensions import (
    execute_web_search,
    probe_external_mcp_server,
)
from deltarag.engine.historical_refs import historical_cross_refs
from deltarag.engine.ingest_jobs import IngestWorker, summarize_ingest_metrics
from deltarag.engine.mcp_discovery import DISCOVERY_REVISION
from deltarag.engine.model_usage import measure_model_call, model_usage_scope
from deltarag.engine.multihop import (
    BridgeRewriter,
    BudgetedTwoHopRetriever,
    HopBudget,
    TwoHopResult,
)
from deltarag.engine.publication import check_publication
from deltarag.engine.resource_scopes import ResourceStore
from deltarag.engine.retrieval import TemporalRetrievalEngine, classify_result_status
from deltarag.engine.routed_retrieval import routed_search
from deltarag.engine.runtime_policy import auto_outline, materialize, should_route, unique_owner
from deltarag.engine.scoped_skills import PLATFORM_SKILLS, ScopedSkills
from deltarag.engine.tree_diff import diff_toc_trees, diff_version_chunks_by_anchor
from deltarag.engine.usage import UsageRecorder
from deltarag.engine.web_fetch import execute_web_fetch
from deltarag.im_channels import rekey_channels
from deltarag.metadata_filter import KEEP_METADATA, KeepMetadata, parse_filter
from deltarag.model_catalog import catalog_service
from deltarag.models import (
    ChunkRecord,
    CollectionCompatibilityWarning,
    CollectionInfo,
    ConcurrencyConflictError,
    DeleteReceipt,
    DiffReceipt,
    DocLineage,
    DocVersion,
    EngineDefaultsView,
    ExternalMcpServerCreateRequest,
    ExternalMcpServerView,
    FetchModelsRequest,
    FetchModelsResponse,
    FusionMode,
    IngestJobMetrics,
    IngestJobRecord,
    ModelCatalogEntry,
    ModelCatalogResponse,
    ModelProfileUpdate,
    ModelProfileView,
    ParserSettingsView,
    ProviderRoleSettingsView,
    PublicationStatus,
    RoutedSearchRequest,
    RoutedSearchResponse,
    SearchChannelReport,
    SearchDegradation,
    SearchHealth,
    SearchLatencyMode,
    SearchResponse,
    SearchTemporalMode,
    SecurityPostureView,
    SystemHealth,
    SystemSettingsResponse,
    SystemSettingsUpdateRequest,
    TestConnectionRequest,
    TestConnectionResponse,
    TocNode,
    VersionCompareResult,
    WebFetchSettingsView,
    WebSearchSettingsView,
)
from deltarag.parsers.base import ParseResult
from deltarag.parsers.factory import create_parser, health_parser_backend, is_docling_available
from deltarag.providers.base import ModalInput
from deltarag.providers.factory import (
    create_embedder,
    create_reranker,
    inspect_providers_config,
    ping_embedder,
)
from deltarag.providers.key_pool import ProviderKeyPool
from deltarag.providers.local_net import is_local_or_private_url, runtime_model_client
from deltarag.providers.ollama import ollama_base_url
from deltarag.retrieval_budget import SCAN_WORKERS, check_query, limit_searches
from deltarag.security import SecretBox, mask_secret, validate_provider_base_url
from deltarag.storage.adapters import (
    InMemoryEventBus,
    RedisEventBus,
    inspect_infrastructure_readiness,
)
from deltarag.storage.cas import create_cas, purge_unreferenced_blob
from deltarag.storage.factory import create_storage
from deltarag.storage.postgres_vectors import POSTGRES_VECTOR_DIMENSIONS
from deltarag.storage.tenant_context import (
    current_tenant_context,
    system_rls_bypass,
    tenant_scope,
    unbound_tenant_scope,
)

logger = logging.getLogger(__name__)
_GIT_MIRROR_BYTES = 100 * 1024 * 1024


def _git_file_bytes(path: Path) -> bytes | None:
    try:
        size = path.stat().st_size
        if size <= 0 or size > _GIT_MIRROR_BYTES:
            return None
        return path.read_bytes()
    except OSError:
        return None

EDITABLE_TEXT_FORMATS = frozenset({"md", "markdown", "txt", "text", "plain"})

RUNTIME_SETTINGS_KEY = "runtime_config"
_VALID_EMBED_PROVIDERS = {"jina", "dashscope", "vllm", "ollama", "openai_compat", "mock"}
_VALID_RERANK_PROVIDERS = {"jina", "dashscope", "vllm", "openai_compat", "none", "mock"}
_VALID_LLM_PROVIDERS = {"openai_compat", "vllm", "ollama", "deepseek", "none"}
_VALID_WEB_SEARCH_PROVIDERS = {"none", *WEB_SEARCH_URLS}


class DeltaRAGService:
    """High-level v0.2 application facade shared identically by FastAPI REST and MCP Server."""

    def __init__(self, cfg: DeltaRAGConfig | None = None) -> None:
        self.cfg = enforce_demo_config(cfg or load_config())
        self.demo_limiter = DemoRateLimiter()
        self.storage = create_storage(self.cfg.storage)
        self.cas = create_cas(self.cfg.storage)
        self.secret_box = SecretBox(key_path=self._resolve_master_key_path())
        self.provider_keys = ProviderKeyPool(self.storage, self.secret_box)
        self.rbac = RBACManager(
            self.storage,
            session_ttl_hours=self.cfg.auth.session_ttl_hours,
            allow_open_signup=self.cfg.auth.allow_open_signup,
        )
        self.usage = UsageRecorder(self.storage, offline=self.cfg.demo.enabled)
        self._benchmark_runner: Any | None = None
        self.event_bus: InMemoryEventBus = (
            RedisEventBus(self.cfg.storage.redis_url, prefix=self.cfg.storage.redis_prefix)
            if self.cfg.storage.cache_backend == "redis"
            else InMemoryEventBus()
        )
        self.stream_broker = ChatStreamBroker(self.event_bus)
        self.parser = create_parser(self.cfg.parser)
        self.embedder = create_embedder(
            self.cfg.models.embedding, self.provider_keys,
            allow_local=self.cfg.server.allow_local_provider_urls,
        )
        self.reranker = create_reranker(
            self.cfg.models.reranker, self.provider_keys,
            allow_local=self.cfg.server.allow_local_provider_urls,
        )
        self.diff_engine = DeltaDiffEngine(
            storage=self.storage,
            cas=self.cas,
            parser=self.parser,
            embedder=self.embedder,
            reuse_leaf_vectors=self.cfg.lab.reuse_leaf_vectors,
            lab=self.cfg.lab,
            page_costs=(
                self.cfg.storage.pdf_parse_ms,
                self.cfg.storage.pdf_lookup_ms,
                self.cfg.storage.pdf_move_ms,
            ),
            churn_threshold=self.cfg.storage.churn_reindex_threshold,
        )
        self.retrieval = TemporalRetrievalEngine(
            storage=self.storage,
            cas=self.cas,
            embedder=self.embedder,
            reranker=self.reranker,
            rerank_candidates=self.cfg.models.reranker.top_n_candidates,
            lab=self.cfg.lab,
            rrf_visual_slot_reservation_no_rerank=self.cfg.lab.rrf_visual_slot_reservation_no_rerank,
        )
        self._settings_updated_at: datetime | None = None
        self._settings_lock = asyncio.Lock()
        self._embedder_cache: dict[str, Any] = {}
        self._reranker_cache: dict[str, Any] = {}
        self._diff_engine_cache: dict[int, DeltaDiffEngine] = {}
        self._retrieval_cache: dict[str, TemporalRetrievalEngine] = {}
        self._cas_stats = (0, 0)
        self._stats_task: asyncio.Task[None] | None = None
        self._probe_lock = asyncio.Lock()
        self._last_probe: tuple[float, object, tuple[bool, float, str]] | None = None
        self._maintenance_task: asyncio.Task[None] | None = None
        self._backfill_worker_task: asyncio.Task[None] | None = None
        self._ingest_worker = IngestWorker(self, self.cas.root.with_name(f".{self.cas.root.name}-ingest-uploads"))
        self._initialized = False

    def _resolve_master_key_path(self) -> Path:
        if self.cfg.storage.backend == "sqlite":
            return Path(self.cfg.storage.sqlite_path).parent / ".master.key"
        return Path(self.cfg.storage.cas_dir).parent / ".master.key"

    async def _sync_legacy_rbac_ownership_columns(self) -> None:
        """Idempotently backfill legacy KV tenant ownership into physical collection/conversation columns."""
        try:
            col_map = await self.rbac.get_collection_tenant_map()
            for col_name, tid in col_map.items():
                if tid and tid != "default":
                    await self.storage.update_collection_tenant(col_name, tid)
            conv_map = await self.rbac.get_conversation_tenant_map()
            creator_map = await self.rbac.get_conversation_creator_map()
            for conv_id, tid in conv_map.items():
                await self.storage.update_conversation_ownership(
                    conv_id,
                    tenant_id=tid,
                    owner_user_id=creator_map.get(conv_id, ""),
                )
        except Exception:
            return

    def _start_backfill_worker(self) -> None:
        if self._backfill_worker_task and not self._backfill_worker_task.done():
            return

        async def _loop() -> None:
            recovered: set[DeltaDiffEngine] = set()
            while True:
                try:
                    processed = 0
                    for engine in await self._embedding_engines():
                        with contextlib.suppress(Exception):
                            if engine in recovered:
                                processed += await engine.process_pending_embedding_jobs(
                                    batch_size=32, max_batches=2, cross_tenant=True,
                                )
                            else:
                                processed += await engine.recover_pending_embeddings(
                                    cross_tenant=True, max_batches=2,
                                )
                                recovered.add(engine)
                    await asyncio.sleep(0.15 if processed > 0 else 0.25)
                except asyncio.CancelledError:
                    break
                except Exception:
                    await asyncio.sleep(0.5)

        with unbound_tenant_scope():
            self._backfill_worker_task = asyncio.create_task(_loop())
            if self.cfg.storage.backend == "postgres" and not self.cfg.demo.enabled:
                self._maintenance_task = asyncio.create_task(self._maintenance_loop())

    async def index_maintenance(self, *, inspect=True):
        cfg = self.cfg.storage
        if cfg.backend != "postgres" or cfg.vector_backend == "qdrant":
            return {"action": "unsupported", "backend": cfg.backend}
        return await self.storage.maintain_indexes(
            threshold=cfg.churn_reindex_threshold,
            cooldown=cfg.reindex_cooldown_seconds,
            inspect=inspect,
        )

    async def _maintenance_loop(self):
        while True:
            await asyncio.sleep(60)
            if self.cfg.lab.auto_index_maintenance:
                try:
                    await self.index_maintenance(inspect=False)
                except Exception:
                    logger.exception("Shared index maintenance failed")

    async def _embedding_engines(self) -> list[DeltaDiffEngine]:
        with system_rls_bypass("Discover collection embedding bindings for backfill"):
            bindings = await self.storage.list_embedding_bindings()
        engines: list[DeltaDiffEngine] = []
        for profile_id, dimensions in bindings:
            try:
                engine = self.diff_engine_for(self._embedder_for_profile(profile_id, dimensions=dimensions))
            except Exception as exc:
                logger.warning("Skipping embedding binding %s (%sd): %s", profile_id, dimensions, exc)
                continue
            if engine not in engines:
                engines.append(engine)
        return engines

    async def _stop_backfill_worker(self) -> None:
        if self._maintenance_task:
            self._maintenance_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._maintenance_task
            self._maintenance_task = None
        task = self._backfill_worker_task
        self._backfill_worker_task = None
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def start(self) -> None:
        if not self._initialized:
            await self.storage.init()
            await rekey_channels(self.storage, self.secret_box)
            await self._load_persisted_settings()
            if not self.cfg.demo.enabled:
                if await self.storage.get_setting(DEMO_BOOTSTRAP_STATE_KEY):
                    await self.rbac.revoke_demo_sessions()
                await self.rbac.backfill_home_workspaces()
            await self.provider_keys.refresh()
            with tenant_scope("default"):
                await self.ensure_collection("default", description="Default DeltaRAG workspace")
            with system_rls_bypass("Backfill legacy RBAC ownership columns"):
                await self._sync_legacy_rbac_ownership_columns()
            with tenant_scope(BENCHMARK_TENANT):
                for collection in await self.storage.list_collections():
                    if collection.tenant_id == BENCHMARK_TENANT:
                        await self.delete_collection(collection.name)
            self._start_backfill_worker()
            if not self.cfg.demo.enabled:
                await self._ingest_worker.start()
            self._stats_task = asyncio.create_task(self._sample_cas_stats())
            self._initialized = True
            if self.cfg.demo.enabled:
                with system_rls_bypass("Bootstrap trusted demo fixtures across workspaces"):
                    await bootstrap_demo_environment(self)

    async def stop(self) -> None:
        if self._stats_task is not None:
            self._stats_task.cancel()
            await asyncio.gather(self._stats_task, return_exceptions=True)
            self._stats_task = None
        self._last_probe = None
        if self._benchmark_runner is not None:
            await self._benchmark_runner.stop()
        await self._ingest_worker.stop()
        await self._stop_backfill_worker()
        tasks = {
            task for engine in [self.diff_engine, *self._diff_engine_cache.values()]
            for task in engine._bg_tasks
        }
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.embedder.close()
        await self.reranker.close()
        for engine in self._embedder_cache.values():
            with contextlib.suppress(Exception):
                await engine.close()
        for engine in self._reranker_cache.values():
            with contextlib.suppress(Exception):
                await engine.close()
        await self.storage.close()
        self._initialized = False

    async def _rebuild_runtime_components(self) -> None:
        was_running = self._backfill_worker_task is not None and not self._backfill_worker_task.done()
        await self._stop_backfill_worker()
        old_embedder = self.embedder
        old_reranker = self.reranker
        old_bg_tasks = {
            task for engine in (self.diff_engine, *self._diff_engine_cache.values())
            for task in engine._bg_tasks
        }

        self.cfg.storage.default_embedding_dim = self.cfg.models.embedding.dimensions
        self.parser = create_parser(self.cfg.parser)
        self.embedder = create_embedder(
            self.cfg.models.embedding, self.provider_keys,
            allow_local=self.cfg.server.allow_local_provider_urls,
        )
        self.reranker = create_reranker(
            self.cfg.models.reranker, self.provider_keys,
            allow_local=self.cfg.server.allow_local_provider_urls,
        )
        self.diff_engine = DeltaDiffEngine(
            storage=self.storage,
            cas=self.cas,
            parser=self.parser,
            embedder=self.embedder,
            reuse_leaf_vectors=self.cfg.lab.reuse_leaf_vectors,
            lab=self.cfg.lab,
            page_costs=(
                self.cfg.storage.pdf_parse_ms,
                self.cfg.storage.pdf_lookup_ms,
                self.cfg.storage.pdf_move_ms,
            ),
            churn_threshold=self.cfg.storage.churn_reindex_threshold,
        )
        self.retrieval = TemporalRetrievalEngine(
            storage=self.storage,
            cas=self.cas,
            embedder=self.embedder,
            reranker=self.reranker,
            rerank_candidates=self.cfg.models.reranker.top_n_candidates,
            lab=self.cfg.lab,
            rrf_visual_slot_reservation_no_rerank=self.cfg.lab.rrf_visual_slot_reservation_no_rerank,
        )
        for task in old_bg_tasks:
            task.cancel()
        await asyncio.gather(*old_bg_tasks, return_exceptions=True)
        with contextlib.suppress(Exception):
            await old_embedder.close()
        with contextlib.suppress(Exception):
            await old_reranker.close()
        for engine in self._embedder_cache.values():
            with contextlib.suppress(Exception):
                await engine.close()
        for engine in self._reranker_cache.values():
            with contextlib.suppress(Exception):
                await engine.close()
        self._embedder_cache.clear()
        self._reranker_cache.clear()
        self._diff_engine_cache.clear()
        self._retrieval_cache.clear()
        if was_running:
            self._start_backfill_worker()

    # --- Model profiles & per-collection model resolution ---

    def _embedding_config_for_profile(
        self, profile_id: str, *, dimensions: int | None = None,
    ) -> EmbeddingModelConfig:
        profile = self.cfg.models.profile(profile_id)
        if profile is None or profile.role != "embedding":
            cfg = self.cfg.models.embedding
        else:
            cfg = EmbeddingModelConfig(
                provider=profile.provider,  # type: ignore[arg-type]
                model=profile.model,
                base_url=profile.base_url or self.cfg.models.embedding.base_url,
                api_key=profile.resolved_api_key() or None,
                api_key_env=profile.api_key_env,
                dimensions=profile.dimensions,
                supports_vision=profile.supports_vision,
                batch_size=profile.batch_size,
                timeout_seconds=profile.timeout_seconds,
            )
        if dimensions is not None and dimensions != cfg.dimensions:
            return cfg.model_copy(update={"dimensions": dimensions})
        return cfg

    def _reranker_config_for_profile(self, profile_id: str) -> RerankerModelConfig:
        profile = self.cfg.models.profile(profile_id)
        if profile is None or profile.role != "reranker":
            return self.cfg.models.reranker
        return RerankerModelConfig(
            provider=profile.provider,  # type: ignore[arg-type]
            model=profile.model,
            base_url=profile.base_url or self.cfg.models.reranker.base_url,
            api_key=profile.resolved_api_key() or None,
            api_key_env=profile.api_key_env,
            supports_vision=profile.supports_vision,
            top_n_candidates=profile.top_n_candidates,
            timeout_seconds=profile.timeout_seconds,
        )

    def _embedder_signature(self, emb_cfg: EmbeddingModelConfig) -> str:
        return (
            f"{emb_cfg.provider}:{emb_cfg.model}:{emb_cfg.dimensions}:"
            f"{emb_cfg.base_url}:{int(emb_cfg.supports_vision)}"
        )

    def _reranker_signature(self, rr_cfg: RerankerModelConfig) -> str:
        return f"{rr_cfg.provider}:{rr_cfg.model}:{rr_cfg.base_url}"

    def _embedder_for_profile(self, profile_id: str, *, dimensions: int | None = None):
        cfg = self._embedding_config_for_profile(profile_id, dimensions=dimensions)
        if cfg is self.cfg.models.embedding:
            return self.embedder
        key = self._embedder_signature(cfg)
        cached = self._embedder_cache.get(key)
        if cached is None:
            cached = create_embedder(
                cfg, self.provider_keys, allow_local=self.cfg.server.allow_local_provider_urls,
            )
            self._embedder_cache[key] = cached
        return cached

    def _reranker_for_profile(self, profile_id: str):
        cfg = self._reranker_config_for_profile(profile_id)
        if not profile_id:
            return self.reranker
        key = self._reranker_signature(cfg)
        cached = self._reranker_cache.get(key)
        if cached is None:
            cached = create_reranker(
                cfg, self.provider_keys, allow_local=self.cfg.server.allow_local_provider_urls,
            )
            self._reranker_cache[key] = cached
        return cached

    def embedder_for_collection(self, collection: CollectionInfo):
        return self._embedder_for_profile(
            collection.embedding_profile_id, dimensions=collection.embedding_dim,
        )

    def reranker_for_collection(self, collection: CollectionInfo):
        return self._reranker_for_profile(collection.rerank_profile_id)

    def diff_engine_for(self, embedder) -> DeltaDiffEngine:
        if embedder is self.embedder:
            return self.diff_engine
        key = id(embedder)
        engine = self._diff_engine_cache.get(key)
        if engine is None:
            engine = DeltaDiffEngine(
                storage=self.storage,
                cas=self.cas,
                parser=self.parser,
                embedder=embedder,
                reuse_leaf_vectors=self.cfg.lab.reuse_leaf_vectors,
                lab=self.cfg.lab,
                page_costs=(
                    self.cfg.storage.pdf_parse_ms,
                    self.cfg.storage.pdf_lookup_ms,
                    self.cfg.storage.pdf_move_ms,
                ),
                churn_threshold=self.cfg.storage.churn_reindex_threshold,
            )
            self._diff_engine_cache[key] = engine
        return engine

    def _assert_vision_capable(self, collection: CollectionInfo) -> None:
        if not collection.requires_vision:
            return
        embedder = self.embedder_for_collection(collection)
        if not embedder.supports_vision:
            raise ValueError(
                f"Knowledge base '{collection.name}' is marked multimodal but "
                f"'{embedder.model_name}' has no image support. Bind a multimodal embedding model."
            )

    def retrieval_for_collection(self, collection: CollectionInfo) -> TemporalRetrievalEngine:
        embedder = self.embedder_for_collection(collection)
        reranker = self.reranker_for_collection(collection)
        if embedder is self.embedder and reranker is self.reranker:
            return self.retrieval
        emb_cfg = self._embedding_config_for_profile(
            collection.embedding_profile_id, dimensions=collection.embedding_dim,
        )
        rr_cfg = self._reranker_config_for_profile(collection.rerank_profile_id)
        key = (
            f"{self._embedder_signature(emb_cfg)}|{self._reranker_signature(rr_cfg)}"
            f"|{rr_cfg.top_n_candidates}"
        )
        engine = self._retrieval_cache.get(key)
        if engine is None:
            engine = TemporalRetrievalEngine(
                storage=self.storage,
                cas=self.cas,
                embedder=embedder,
                reranker=reranker,
                rerank_candidates=rr_cfg.top_n_candidates,
                lab=self.cfg.lab,
                rrf_visual_slot_reservation_no_rerank=self.cfg.lab.rrf_visual_slot_reservation_no_rerank,
            )
            self._retrieval_cache[key] = engine
        return engine

    def resolve_chat_llm_config(self, model: str):
        """Return the chat config for a model name, honouring cross-vendor profiles."""
        profile = self.cfg.models.chat_profile_for_model(model)
        if profile is None:
            cfg = self.cfg.models.llm
            base_url = compatible_model_base(cfg.base_url)
            return cfg if base_url == cfg.base_url else cfg.model_copy(update={"base_url": base_url})

        provider = profile.provider
        base_url = profile.base_url or self.cfg.models.llm.base_url
        if provider == "dashscope":
            provider = "openai_compat"
            base_url = dashscope_compatible_url(profile.base_url)
        elif provider not in _VALID_LLM_PROVIDERS:
            provider = "openai_compat"
        return LLMModelConfig(
            provider=provider,  # type: ignore[arg-type]
            model=profile.model,
            default_model=self.cfg.models.llm.default_model,
            extra_models=list(self.cfg.models.llm.extra_models),
            base_url=compatible_model_base(base_url),
            api_key=profile.resolved_api_key() or None,
            api_key_env=profile.api_key_env,
            timeout_seconds=profile.timeout_seconds,
        )

    def resolve_purpose_model(self, purpose: ModelPurpose) -> LLMModelConfig | None:
        base = self.cfg.models.llm
        choice = base.purposes.get(purpose, PurposeModelConfig())
        if not choice.enabled:
            return None
        model = choice.model.strip() or base.resolved_default_model()
        cfg = self.resolve_chat_llm_config(model)
        if cfg.provider == "none" or not model:
            return None
        if cfg.provider not in {"ollama", "vllm"} and not (cfg.resolved_api_key().strip() or self.provider_keys.managed(cfg, model)):
            return None
        return cfg.model_copy(update={"model": model})

    async def _load_persisted_settings(self) -> None:
        if self.cfg.demo.enabled:
            enforce_demo_config(self.cfg)
            return
        row = await self.storage.get_setting(RUNTIME_SETTINGS_KEY)
        if not row:
            return
        data, updated_at = row
        self._settings_updated_at = updated_at

        if isinstance(data.get("lab"), dict):
            self.cfg.lab = LabConfig.model_validate(data["lab"])

        emb_data = data.get("embedding")
        if isinstance(emb_data, dict):
            if emb_data.get("provider") in _VALID_EMBED_PROVIDERS:
                self.cfg.models.embedding.provider = emb_data["provider"]
            if emb_data.get("model"):
                self.cfg.models.embedding.model = str(emb_data["model"])
            if emb_data.get("base_url"):
                self.cfg.models.embedding.base_url = str(emb_data["base_url"])
            if emb_data.get("dimensions") is not None:
                self.cfg.models.embedding.dimensions = int(emb_data["dimensions"])
            if emb_data.get("supports_vision") is not None:
                self.cfg.models.embedding.supports_vision = bool(emb_data["supports_vision"])
            if emb_data.get("batch_size") is not None:
                self.cfg.models.embedding.batch_size = int(emb_data["batch_size"])
            if emb_data.get("timeout_seconds") is not None:
                self.cfg.models.embedding.timeout_seconds = float(emb_data["timeout_seconds"])
            enc_key = emb_data.get("api_key_enc")
            self.cfg.models.embedding.api_key = self.secret_box.decrypt(enc_key) or None

        rr_data = data.get("reranker")
        if isinstance(rr_data, dict):
            if rr_data.get("provider") in _VALID_RERANK_PROVIDERS:
                self.cfg.models.reranker.provider = rr_data["provider"]
            if rr_data.get("model"):
                self.cfg.models.reranker.model = str(rr_data["model"])
            if rr_data.get("base_url"):
                self.cfg.models.reranker.base_url = str(rr_data["base_url"])
            if rr_data.get("supports_vision") is not None:
                self.cfg.models.reranker.supports_vision = bool(rr_data["supports_vision"])
            if rr_data.get("top_n_candidates") is not None:
                self.cfg.models.reranker.top_n_candidates = int(rr_data["top_n_candidates"])
            if rr_data.get("timeout_seconds") is not None:
                self.cfg.models.reranker.timeout_seconds = float(rr_data["timeout_seconds"])
            enc_key = rr_data.get("api_key_enc")
            self.cfg.models.reranker.api_key = self.secret_box.decrypt(enc_key) or None

        llm_data = data.get("llm")
        if isinstance(llm_data, dict):
            if llm_data.get("provider") in _VALID_LLM_PROVIDERS:
                self.cfg.models.llm.provider = llm_data["provider"]
            if llm_data.get("model"):
                self.cfg.models.llm.model = str(llm_data["model"])
            if llm_data.get("default_model") is not None:
                self.cfg.models.llm.default_model = str(llm_data["default_model"])
            if isinstance(llm_data.get("purposes"), dict):
                self.cfg.models.llm.purposes = LLMModelConfig(purposes=llm_data["purposes"]).purposes
            if isinstance(llm_data.get("extra_models"), list):
                self.cfg.models.llm.extra_models = [
                    str(x).strip() for x in llm_data["extra_models"] if str(x).strip()
                ]
            if llm_data.get("base_url"):
                self.cfg.models.llm.base_url = str(llm_data["base_url"])
            if llm_data.get("timeout_seconds") is not None:
                self.cfg.models.llm.timeout_seconds = float(llm_data["timeout_seconds"])
            enc_key = llm_data.get("api_key_enc")
            self.cfg.models.llm.api_key = self.secret_box.decrypt(enc_key) or None

        profiles_data = data.get("model_profiles")
        if isinstance(profiles_data, list):
            profiles: list[ModelProfileConfig] = []
            for item in profiles_data:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                try:
                    profile = ModelProfileConfig(
                        id=str(item["id"]),
                        label=str(item.get("label") or ""),
                        role=item.get("role") or "llm",
                        provider=str(item.get("provider") or "openai_compat"),
                        model=str(item.get("model") or ""),
                        base_url=str(item.get("base_url") or ""),
                        api_key=self.secret_box.decrypt(item.get("api_key_enc")) or None,
                        api_key_env=str(item.get("api_key_env") or "DASHSCOPE_API_KEY"),
                        dimensions=int(item.get("dimensions") or 1024),
                        supports_vision=bool(item.get("supports_vision")),
                        supports_thinking=bool(item.get("supports_thinking")),
                        context_window=(
                            int(item["context_window"])
                            if item.get("context_window") is not None
                            else None
                        ),
                        batch_size=int(item.get("batch_size") or 8),
                        top_n_candidates=int(
                            item.get("top_n_candidates") or DEFAULT_RERANK_CANDIDATES
                        ),
                        timeout_seconds=float(item.get("timeout_seconds") or 60.0),
                        source=str(item.get("source") or "manual"),
                    )
                except Exception as exc:
                    logger.warning("Dropping malformed model profile entry: %s", exc)
                    continue
                profiles.append(profile)
            self.cfg.models.profiles = profiles

        ws_data = data.get("web_search")
        if isinstance(ws_data, dict):
            if ws_data.get("provider") in _VALID_WEB_SEARCH_PROVIDERS:
                self.cfg.models.web_search.provider = ws_data["provider"]
            if ws_data.get("base_url"):
                self.cfg.models.web_search.base_url = str(ws_data["base_url"])
            if ws_data.get("max_results") is not None:
                self.cfg.models.web_search.max_results = int(ws_data["max_results"])
            if ws_data.get("search_depth") in {"basic", "advanced"}:
                self.cfg.models.web_search.search_depth = ws_data["search_depth"]
            if ws_data.get("timeout_seconds") is not None:
                self.cfg.models.web_search.timeout_seconds = float(ws_data["timeout_seconds"])
            enc_key = ws_data.get("api_key_enc")
            self.cfg.models.web_search.api_key = self.secret_box.decrypt(enc_key) or None

        self.cfg.models.web_fetch = self._read_web_fetch_config(data)

        parser_data = data.get("parser")
        if isinstance(parser_data, dict):
            if parser_data.get("backend") in {"docling", "mineru"}:
                self.cfg.parser.backend = parser_data["backend"]
            if parser_data.get("enable_page_skip") is not None:
                self.cfg.parser.enable_page_skip = bool(parser_data["enable_page_skip"])
            if parser_data.get("render_dpi") is not None:
                self.cfg.parser.render_dpi = int(parser_data["render_dpi"])
            if parser_data.get("min_text_chunk_chars") is not None:
                self.cfg.parser.min_text_chunk_chars = int(parser_data["min_text_chunk_chars"])
            if parser_data.get("max_text_chunk_chars") is not None:
                self.cfg.parser.max_text_chunk_chars = int(parser_data["max_text_chunk_chars"])
            if parser_data.get("mineru_base_url"):
                try:
                    self.cfg.parser.mineru_base_url = normalize_mineru_base_url(
                        str(parser_data["mineru_base_url"])
                    )
                except ValueError:
                    logger.warning("Ignoring a stored MinerU base URL that is not an http(s) address.")
            enc_key = parser_data.get("mineru_api_key_enc")
            self.cfg.parser.mineru_api_key = self.secret_box.decrypt(enc_key) or ""

        engine_data = data.get("engine")
        if isinstance(engine_data, dict):
            if engine_data.get("default_fusion_mode") in {"rrf", "potas"}:
                self.cfg.engine.default_fusion_mode = engine_data["default_fusion_mode"]
            if engine_data.get("default_tree_boost") is not None:
                self.cfg.engine.default_tree_boost = bool(engine_data["default_tree_boost"])
            if engine_data.get("default_async_embed") is not None:
                self.cfg.engine.default_async_embed = bool(engine_data["default_async_embed"])

        await self._rebuild_runtime_components()

    def _mask_role_view(self, role: str) -> ProviderRoleSettingsView:
        if role == "embedding":
            m = self.cfg.models.embedding
            env_val = m.resolved_api_key() if m.provider != "ollama" else ""
            ui_val = (m.api_key or "").strip()
            source = "ui" if ui_val else ("env" if env_val else "none")
            resolved = ui_val or env_val
            return ProviderRoleSettingsView(
                provider=m.provider,
                model=m.model,
                base_url=m.base_url,
                dimensions=m.dimensions,
                supports_vision=(
                    jina_vision_capable("embedding", m.model) if m.provider == "jina"
                    else m.supports_vision and m.provider != "ollama"
                ),
                batch_size=m.batch_size,
                timeout_seconds=m.timeout_seconds,
                api_key_env=m.key_env_name(),
                has_api_key=bool(resolved),
                api_key_masked=mask_secret(resolved),
                api_key_source=source,
            )
        if role == "reranker":
            m = self.cfg.models.reranker
            env_val = m.resolved_api_key()
            ui_val = (m.api_key or "").strip()
            source = "ui" if ui_val else ("env" if env_val else "none")
            resolved = ui_val or env_val
            return ProviderRoleSettingsView(
                provider=m.provider,
                model=m.model,
                base_url=m.base_url,
                supports_vision=(
                    jina_vision_capable("reranker", m.model) if m.provider == "jina" else m.supports_vision
                ),
                top_n_candidates=m.top_n_candidates,
                timeout_seconds=m.timeout_seconds,
                api_key_env=m.key_env_name(),
                has_api_key=bool(resolved),
                api_key_masked=mask_secret(resolved),
                api_key_source=source,
            )
        m = self.cfg.models.llm
        env_val = os.getenv(m.key_env_name(), "").strip() if m.provider != "ollama" else ""
        ui_val = (m.api_key or "").strip()
        source = "ui" if ui_val else ("env" if env_val else "none")
        resolved = ui_val or env_val
        return ProviderRoleSettingsView(
            provider=m.provider,
            model=m.model,
            default_model=m.default_model,
            purposes=m.purposes,
            extra_models=list(m.extra_models),
            base_url=m.base_url,
            supports_vision=False,
            timeout_seconds=m.timeout_seconds,
            api_key_env=m.key_env_name(),
            has_api_key=bool(resolved),
            api_key_masked=mask_secret(resolved),
            api_key_source=source,
        )

    def _mask_web_search_view(self) -> WebSearchSettingsView:
        ws = self.cfg.models.web_search
        env_name = ws.key_env_name()
        env_val = os.getenv(env_name, "").strip()
        ui_val = (ws.api_key or "").strip() if env_name else ""
        source: Any = "ui" if ui_val else ("env" if env_val else "none")
        resolved = ui_val or env_val
        return WebSearchSettingsView(
            provider=ws.provider,
            base_url=ws.resolved_base_url(),
            max_results=ws.max_results,
            search_depth=ws.search_depth,
            timeout_seconds=ws.timeout_seconds,
            api_key_env=env_name,
            has_api_key=bool(resolved),
            api_key_masked=mask_secret(resolved),
            api_key_source=source,
        )

    def _read_web_fetch_config(self, data: dict[str, Any]) -> WebFetchConfig:
        current = self.cfg.models.web_fetch
        saved = data.get("web_fetch")
        if not isinstance(saved, dict):
            return current
        return WebFetchConfig(
            provider=saved["provider"],
            fallback_to_builtin=saved.get("fallback_to_builtin", current.fallback_to_builtin),
            timeout_seconds=saved["timeout_seconds"],
            api_key=self.secret_box.decrypt(saved.get("api_key_enc")) or None,
        )

    async def read_shared_web_fetch_config(self) -> WebFetchConfig:
        row = await self.storage.get_setting(RUNTIME_SETTINGS_KEY)
        return self._read_web_fetch_config(row[0]) if row else self.cfg.models.web_fetch

    def _mask_web_fetch_view(self) -> WebFetchSettingsView:
        cfg = self.cfg.models.web_fetch
        key = cfg.resolved_api_key()
        return WebFetchSettingsView(
            provider=cfg.provider,
            fallback_to_builtin=cfg.fallback_to_builtin,
            timeout_seconds=cfg.timeout_seconds,
            has_api_key=bool(key),
            api_key_masked=mask_secret(key),
            api_key_source="ui" if cfg.api_key and key else ("env" if key else "none"),
        )

    async def _compute_collection_warnings(self, tenant_id: str | None = None) -> list[CollectionCompatibilityWarning]:
        scope = tenant_scope(tenant_id) if tenant_id else system_rls_bypass("Read platform collection warnings")
        with scope:
            cols = await self.storage.list_collections()
        emb = self.cfg.models.embedding
        warnings: list[CollectionCompatibilityWarning] = []
        for c in cols:
            if tenant_id is not None and c.tenant_id != tenant_id:
                continue
            total_chunks = c.active_chunks + c.staged_chunks + c.history_chunks
            if total_chunks == 0:
                continue
            # Collections bound to an explicit profile are expected to differ from the
            # global default; only collections that follow the default can drift.
            if c.embedding_profile_id:
                profile = self.cfg.models.profile(c.embedding_profile_id)
                if profile is not None and profile.role == "embedding":
                    continue
            if (
                c.embed_provider != emb.provider
                or c.embed_model != emb.model
            ):
                warnings.append(
                    CollectionCompatibilityWarning(
                        collection_name=c.name,
                        collection_provider=c.embed_provider,
                        collection_model=c.embed_model,
                        collection_dim=c.embedding_dim,
                        chunk_count=total_chunks,
                    )
                )
        return warnings

    def _mask_profile_view(self, profile: ModelProfileConfig) -> ModelProfileView:
        ui_key = (profile.api_key or "").strip()
        env_key = profile.resolved_api_key()
        resolved = ui_key or env_key
        return ModelProfileView(
            id=profile.id,
            label=profile.label,
            role=profile.role,
            provider=profile.provider,
            model=profile.model,
            base_url=profile.base_url,
            dimensions=profile.dimensions,
            supports_vision=profile.supports_vision,
            supports_thinking=profile.supports_thinking,
            context_window=profile.context_window,
            batch_size=profile.batch_size,
            top_n_candidates=profile.top_n_candidates,
            timeout_seconds=profile.timeout_seconds,
            source=profile.source,
            has_api_key=bool(resolved),
            api_key_masked=mask_secret(resolved) if resolved else "",
            api_key_source="ui" if ui_key else ("env" if env_key else "none"),
        )

    def _parser_settings_view(self) -> ParserSettingsView:
        from deltarag.parsers.mineru_remote import mineru_api_token, uses_cloud_api

        stored = (self.cfg.parser.mineru_api_key or "").strip()
        env_key = mineru_api_token()
        resolved = stored or env_key
        if stored:
            source = "ui"
        elif env_key:
            source = "env"
        else:
            source = "none"
        return ParserSettingsView(
            backend=self.cfg.parser.backend,
            mineru_base_url=self.cfg.parser.mineru_base_url,
            mineru_has_api_key=bool(resolved),
            mineru_api_key_masked=mask_secret(resolved) if resolved else "",
            mineru_api_key_source=source,
            mineru_requires_api_key=uses_cloud_api(self.cfg.parser.mineru_base_url),
            enable_page_skip=self.cfg.parser.enable_page_skip,
            render_dpi=self.cfg.parser.render_dpi,
            min_text_chunk_chars=self.cfg.parser.min_text_chunk_chars,
            max_text_chunk_chars=self.cfg.parser.max_text_chunk_chars,
        )

    async def get_masked_settings(
        self, *, warning_tenant_id: str | None = None
    ) -> SystemSettingsResponse:
        warnings = await self._compute_collection_warnings(warning_tenant_id)
        return SystemSettingsResponse(
            lab=self.cfg.lab,
            embedding=self._mask_role_view("embedding"),
            reranker=self._mask_role_view("reranker"),
            llm=self._mask_role_view("llm"),
            web_search=self._mask_web_search_view(),
            web_fetch=self._mask_web_fetch_view(),
            parser=self._parser_settings_view(),
            engine=EngineDefaultsView(
                default_fusion_mode=self.cfg.engine.default_fusion_mode,
                default_tree_boost=self.cfg.engine.default_tree_boost,
                default_async_embed=self.cfg.engine.default_async_embed,
            ),
            model_profiles=[self._mask_profile_view(p) for p in self.cfg.models.profiles],
            security=SecurityPostureView(
                bind_host=self.cfg.server.host,
                encryption_enabled=True,
                master_key_source=self.secret_box.source,
                admin_token_required=bool(self.cfg.server.resolved_admin_token()),
                allow_local_provider_urls=self.cfg.server.allow_local_provider_urls,
            ),
            updated_at=self._settings_updated_at,
            collection_warnings=warnings,
        )

    async def import_platform_config(
        self, snapshot: dict[str, Any], *, revision: str | None,
    ) -> dict[str, Any]:
        from deltarag.engine.config_import import StaleConfigImport, plan_config_import

        async with self._settings_lock:
            update, plan = plan_config_import(self.cfg, snapshot)
            if revision is None:
                return plan | {"applied": False}
            if revision != plan["revision"]:
                raise StaleConfigImport("Platform settings changed. Preview the import again.")
            if plan["changes"]:
                # Retain keys configured directly on the destination, including
                # deployments that have not yet persisted an encrypted runtime key.
                for role in ("embedding", "reranker", "llm", "web_search", "web_fetch"):
                    if (entry := getattr(update, role)) is not None:
                        entry.api_key = getattr(self.cfg.models, role).api_key
                await self._update_settings(update, warning_tenant_id=None)
            return plan | {"applied": bool(plan["changes"])}

    async def update_settings(
        self, req: SystemSettingsUpdateRequest, *, warning_tenant_id: str | None = None
    ) -> SystemSettingsResponse:
        async with self._settings_lock:
            return await self._update_settings(req, warning_tenant_id=warning_tenant_id)

    async def _update_settings(
        self, req: SystemSettingsUpdateRequest, *, warning_tenant_id: str | None,
    ) -> SystemSettingsResponse:
        if req.lab is not None and self.cfg.demo.enabled:
            raise ValueError("Lab settings are locked in Demo mode.")
        allow_local = self.cfg.server.allow_local_provider_urls
        existing_row = await self.storage.get_setting(RUNTIME_SETTINGS_KEY)
        stored: dict[str, Any] = dict(existing_row[0]) if existing_row else {}

        if req.embedding is not None:
            upd = req.embedding
            if self.cfg.storage.backend == "postgres":
                dimension = upd.dimensions or self.cfg.models.embedding.dimensions
                if dimension > POSTGRES_VECTOR_DIMENSIONS:
                    raise ValueError(
                        f"PostgreSQL supports up to {POSTGRES_VECTOR_DIMENSIONS} embedding dimensions"
                    )
            if upd.provider not in _VALID_EMBED_PROVIDERS:
                raise ValueError(f"Unsupported embedding provider: {upd.provider}")
            base_url = upd.base_url.strip()
            if upd.provider == "jina":
                base_url = base_url or JINA_BASE_URL
            if upd.provider != "mock":
                base_url = validate_provider_base_url(base_url, allow_local=allow_local)

            prev_enc = (stored.get("embedding") or {}).get("api_key_enc", "")
            if upd.clear_api_key or upd.provider == "ollama":
                new_enc = ""
                live_key: str | None = None
            elif upd.api_key is not None and upd.api_key.strip():
                live_key = upd.api_key.strip()
                new_enc = self.secret_box.encrypt(live_key)
            elif (self.cfg.models.embedding.provider, self.cfg.models.embedding.base_url) != (upd.provider, base_url) and (
                "jina" in {self.cfg.models.embedding.provider, upd.provider}
                or dashscope_endpoint_changed(base_url, self.cfg.models.embedding.base_url)
            ):
                new_enc, live_key = "", None
            else:
                new_enc = prev_enc
                live_key = self.secret_box.decrypt(prev_enc) or self.cfg.models.embedding.api_key

            self.cfg.models.embedding.provider = upd.provider  # type: ignore[assignment]
            self.cfg.models.embedding.model = upd.model.strip()
            self.cfg.models.embedding.base_url = base_url
            if upd.dimensions is not None:
                self.cfg.models.embedding.dimensions = upd.dimensions
            if upd.supports_vision is not None:
                self.cfg.models.embedding.supports_vision = upd.supports_vision
            if upd.provider == "ollama":
                self.cfg.models.embedding.supports_vision = False
            if upd.batch_size is not None:
                self.cfg.models.embedding.batch_size = upd.batch_size
            if upd.timeout_seconds is not None:
                self.cfg.models.embedding.timeout_seconds = upd.timeout_seconds
            self.cfg.models.embedding.api_key = live_key

            if upd.provider == "jina":
                self.cfg.models.embedding.supports_vision = jina_vision_capable(
                    "embedding", self.cfg.models.embedding.model,
                )

            stored["embedding"] = {
                "provider": self.cfg.models.embedding.provider,
                "model": self.cfg.models.embedding.model,
                "base_url": self.cfg.models.embedding.base_url,
                "dimensions": self.cfg.models.embedding.dimensions,
                "supports_vision": self.cfg.models.embedding.supports_vision,
                "batch_size": self.cfg.models.embedding.batch_size,
                "timeout_seconds": self.cfg.models.embedding.timeout_seconds,
                "api_key_enc": new_enc,
            }

        if req.reranker is not None:
            upd = req.reranker
            if upd.provider not in _VALID_RERANK_PROVIDERS:
                raise ValueError(f"Unsupported reranker provider: {upd.provider}")
            base_url = upd.base_url.strip()
            if upd.provider == "jina":
                base_url = base_url or JINA_BASE_URL
            if upd.provider not in {"mock", "none"}:
                base_url = validate_provider_base_url(base_url, allow_local=allow_local)

            prev_enc = (stored.get("reranker") or {}).get("api_key_enc", "")
            if upd.clear_api_key:
                new_enc = ""
                live_key = None
            elif upd.api_key is not None and upd.api_key.strip():
                live_key = upd.api_key.strip()
                new_enc = self.secret_box.encrypt(live_key)
            elif (self.cfg.models.reranker.provider, self.cfg.models.reranker.base_url) != (upd.provider, base_url) and (
                "jina" in {self.cfg.models.reranker.provider, upd.provider}
                or dashscope_endpoint_changed(base_url, self.cfg.models.reranker.base_url)
            ):
                new_enc, live_key = "", None
            else:
                new_enc = prev_enc
                live_key = self.secret_box.decrypt(prev_enc) or self.cfg.models.reranker.api_key

            self.cfg.models.reranker.provider = upd.provider  # type: ignore[assignment]
            self.cfg.models.reranker.model = upd.model.strip()
            self.cfg.models.reranker.base_url = base_url
            if upd.supports_vision is not None:
                self.cfg.models.reranker.supports_vision = upd.supports_vision
            if upd.top_n_candidates is not None:
                self.cfg.models.reranker.top_n_candidates = upd.top_n_candidates
            if upd.timeout_seconds is not None:
                self.cfg.models.reranker.timeout_seconds = upd.timeout_seconds
            self.cfg.models.reranker.api_key = live_key

            if upd.provider == "jina":
                self.cfg.models.reranker.supports_vision = jina_vision_capable(
                    "reranker", self.cfg.models.reranker.model,
                )

            stored["reranker"] = {
                "provider": self.cfg.models.reranker.provider,
                "model": self.cfg.models.reranker.model,
                "base_url": self.cfg.models.reranker.base_url,
                "supports_vision": self.cfg.models.reranker.supports_vision,
                "top_n_candidates": self.cfg.models.reranker.top_n_candidates,
                "timeout_seconds": self.cfg.models.reranker.timeout_seconds,
                "api_key_enc": new_enc,
            }

        if req.llm is not None:
            upd = req.llm
            if upd.provider not in _VALID_LLM_PROVIDERS:
                raise ValueError(f"Unsupported LLM provider: {upd.provider}")
            base_url = upd.base_url.strip()
            if upd.provider != "none":
                base_url = validate_provider_base_url(base_url, allow_local=allow_local)

            prev_enc = (stored.get("llm") or {}).get("api_key_enc", "")
            if upd.clear_api_key or upd.provider == "ollama":
                new_enc = ""
                live_key = None
            elif upd.api_key is not None and upd.api_key.strip():
                live_key = upd.api_key.strip()
                new_enc = self.secret_box.encrypt(live_key)
            elif (upd.provider, base_url) != (self.cfg.models.llm.provider, self.cfg.models.llm.base_url):
                new_enc, live_key = "", None
            else:
                new_enc = prev_enc
                live_key = self.secret_box.decrypt(prev_enc) or self.cfg.models.llm.api_key

            self.cfg.models.llm.provider = upd.provider  # type: ignore[assignment]
            self.cfg.models.llm.model = upd.model.strip()
            if upd.default_model is not None:
                self.cfg.models.llm.default_model = upd.default_model.strip()
            if upd.purposes is not None:
                self.cfg.models.llm.purposes = upd.purposes
            if upd.extra_models is not None:
                cleaned_extra: list[str] = []
                for item in upd.extra_models:
                    val = item.strip()
                    if val and val != self.cfg.models.llm.model and val not in cleaned_extra:
                        cleaned_extra.append(val)
                self.cfg.models.llm.extra_models = cleaned_extra
            self.cfg.models.llm.base_url = base_url
            if upd.timeout_seconds is not None:
                self.cfg.models.llm.timeout_seconds = upd.timeout_seconds
            self.cfg.models.llm.api_key = live_key

            stored["llm"] = {
                "provider": self.cfg.models.llm.provider,
                "model": self.cfg.models.llm.model,
                "default_model": self.cfg.models.llm.default_model,
                "purposes": {key: value.model_dump() for key, value in self.cfg.models.llm.purposes.items()},
                "extra_models": self.cfg.models.llm.extra_models,
                "base_url": self.cfg.models.llm.base_url,
                "timeout_seconds": self.cfg.models.llm.timeout_seconds,
                "api_key_enc": new_enc,
            }

        if req.web_search is not None:
            wsu = req.web_search
            if wsu.provider not in _VALID_WEB_SEARCH_PROVIDERS:
                raise ValueError(f"Unsupported web search provider: {wsu.provider}")
            default_ws_url = WEB_SEARCH_URLS.get(wsu.provider, "")
            ws_base = (wsu.base_url or "").strip() or default_ws_url
            if wsu.provider in {"exa", "tavily", "deepseek"}:
                ws_base = validate_provider_base_url(ws_base, allow_local=allow_local)

            prev_enc = (stored.get("web_search") or {}).get("api_key_enc", "")
            if wsu.clear_api_key or wsu.provider in {"none", "exa_free"}:
                new_enc = ""
                live_key = None
            elif wsu.api_key is not None and wsu.api_key.strip():
                live_key = wsu.api_key.strip()
                new_enc = self.secret_box.encrypt(live_key)
            elif (wsu.provider, ws_base) != (self.cfg.models.web_search.provider, self.cfg.models.web_search.resolved_base_url()):
                new_enc, live_key = "", None
            else:
                new_enc = prev_enc
                live_key = self.secret_box.decrypt(prev_enc) or self.cfg.models.web_search.api_key

            self.cfg.models.web_search.provider = wsu.provider
            self.cfg.models.web_search.base_url = ws_base
            if wsu.max_results is not None:
                self.cfg.models.web_search.max_results = wsu.max_results
            if wsu.search_depth is not None:
                self.cfg.models.web_search.search_depth = wsu.search_depth
            if wsu.timeout_seconds is not None:
                self.cfg.models.web_search.timeout_seconds = wsu.timeout_seconds
            self.cfg.models.web_search.api_key = live_key

            stored["web_search"] = {
                "provider": self.cfg.models.web_search.provider,
                "base_url": self.cfg.models.web_search.base_url,
                "max_results": self.cfg.models.web_search.max_results,
                "search_depth": self.cfg.models.web_search.search_depth,
                "timeout_seconds": self.cfg.models.web_search.timeout_seconds,
                "api_key_enc": new_enc,
            }

        if req.web_fetch is not None:
            update = req.web_fetch
            current = self.cfg.models.web_fetch
            config = WebFetchConfig(
                provider=update.provider,
                timeout_seconds=update.timeout_seconds,
                fallback_to_builtin=(
                    current.fallback_to_builtin if update.fallback_to_builtin is None else update.fallback_to_builtin
                ),
            )
            if config.key_env_name() and not update.clear_api_key:
                config.api_key = (update.api_key or "").strip() or (
                    current.api_key if config.provider == current.provider else None
                )
            self.cfg.models.web_fetch = config
            stored["web_fetch"] = {
                "provider": config.provider,
                "fallback_to_builtin": config.fallback_to_builtin,
                "timeout_seconds": config.timeout_seconds,
                "api_key_enc": self.secret_box.encrypt(config.api_key or ""),
            }

        if req.parser is not None:
            self.cfg.parser.backend = req.parser.backend
            self.cfg.parser.mineru_base_url = normalize_mineru_base_url(req.parser.mineru_base_url)
            self.cfg.parser.enable_page_skip = req.parser.enable_page_skip
            self.cfg.parser.render_dpi = max(72, min(400, req.parser.render_dpi))
            self.cfg.parser.min_text_chunk_chars = max(20, req.parser.min_text_chunk_chars)
            self.cfg.parser.max_text_chunk_chars = max(
                self.cfg.parser.min_text_chunk_chars + 100, req.parser.max_text_chunk_chars
            )
            if req.parser.clear_mineru_api_key:
                self.cfg.parser.mineru_api_key = ""
            elif req.parser.mineru_api_key.strip():
                self.cfg.parser.mineru_api_key = req.parser.mineru_api_key.strip()
            stored["parser"] = self.cfg.parser.model_dump()
            stored["parser"]["mineru_api_key_enc"] = self.secret_box.encrypt(self.cfg.parser.mineru_api_key)

        if req.engine is not None:
            self.cfg.engine.default_fusion_mode = req.engine.default_fusion_mode
            self.cfg.engine.default_tree_boost = req.engine.default_tree_boost
            self.cfg.engine.default_async_embed = req.engine.default_async_embed
            stored["engine"] = self.cfg.engine.model_dump()

        if req.model_profiles is not None or req.deleted_profile_ids is not None:
            await self._apply_profile_updates(
                req.model_profiles,
                deleted_ids=req.deleted_profile_ids,
                stored=stored,
                allow_local=allow_local,
            )

        if req.lab is not None:
            stored["lab"] = self.cfg.lab.model_dump() | req.lab.model_dump(exclude_unset=True)
        self._settings_updated_at = await self.storage.put_setting(RUNTIME_SETTINGS_KEY, stored)
        if req.lab is not None:
            self.cfg.lab = LabConfig.model_validate(stored["lab"])
        if req.model_fields_set == {"lab"}:
            for writer in (self.diff_engine, *self._diff_engine_cache.values()):
                writer.lab = self.cfg.lab
                writer.reuse_leaf_vectors = self.cfg.lab.reuse_leaf_vectors
            for engine in (self.retrieval, *self._retrieval_cache.values()):
                engine.configure_lab(self.cfg.lab)
                engine.rrf_visual_slot_reservation_no_rerank = self.cfg.lab.rrf_visual_slot_reservation_no_rerank
            return await self.get_masked_settings(warning_tenant_id=warning_tenant_id)
        await self._rebuild_runtime_components()

        # Auto-align completely empty collections (like fresh 'default') to the new embedding spec
        with system_rls_bypass("Align empty collections following the platform embedding model"):
            for c in await self.storage.list_collections():
                if c.active_chunks or c.staged_chunks or c.history_chunks or c.embedding_profile_id:
                    continue
                await self.storage.update_collection_embed_spec(
                    c.collection_id,
                    embed_provider=self.embedder.provider_name,
                    embed_model=self.embedder.model_name,
                    embedding_dim=self.embedder.dimensions,
                )

        return await self.get_masked_settings(warning_tenant_id=warning_tenant_id)

    async def _apply_profile_updates(
        self,
        updates: list[ModelProfileUpdate] | None,
        *,
        deleted_ids: list[str] | None,
        stored: dict[str, Any],
        allow_local: bool,
    ) -> None:
        """Persist the optional per-role model pool and guard bound collections."""
        previous = {p.id: p for p in self.cfg.models.profiles}
        prev_enc = {
            str(item.get("id")): str(item.get("api_key_enc") or "")
            for item in (stored.get("model_profiles") or [])
            if isinstance(item, dict)
        }
        deleted = {str(i) for i in (deleted_ids or []) if str(i).strip()}
        with system_rls_bypass("Check platform model profile bindings across all workspaces"):
            cols = await self.storage.list_collections()

        if updates is not None:
            profiles: list[ModelProfileConfig] = []
            seen: set[str] = set()
            for upd in updates:
                role = upd.role
                valid = (
                    _VALID_EMBED_PROVIDERS
                    if role == "embedding"
                    else _VALID_RERANK_PROVIDERS
                    if role == "reranker"
                    else _VALID_LLM_PROVIDERS | {"dashscope"}
                )
                if upd.provider not in valid:
                    raise ValueError(f"Unsupported {role} provider: {upd.provider}")
                model = upd.model.strip()
                if not model:
                    raise ValueError("Model profile requires a model name.")
                base_url = upd.base_url.strip()
                if upd.provider == "jina":
                    base_url = base_url or JINA_BASE_URL
                if upd.provider not in {"mock", "none", "ollama"} and base_url:
                    base_url = validate_provider_base_url(base_url, allow_local=allow_local)
                pid = (upd.id or "").strip() or uuid.uuid4().hex[:12]
                if pid in seen:
                    raise ValueError(f"Duplicate model profile id: {pid}")
                seen.add(pid)
                prior = previous.get(pid)
                if upd.clear_api_key or upd.provider == "ollama":
                    enc = ""
                    live_key = None
                elif upd.api_key is not None and upd.api_key.strip():
                    live_key = upd.api_key.strip()
                    enc = self.secret_box.encrypt(live_key)
                elif prior and (prior.provider, prior.base_url) != (upd.provider, base_url) and (
                    "jina" in {prior.provider, upd.provider}
                    or dashscope_endpoint_changed(base_url, prior.base_url)
                ):
                    enc, live_key = "", None
                else:
                    enc = prev_enc.get(pid, "")
                    live_key = self.secret_box.decrypt(enc) or (prior.api_key if prior else None)
                dimensions = upd.dimensions or (prior.dimensions if prior else 1024)
                if (
                    role == "embedding"
                    and self.cfg.storage.backend == "postgres"
                    and dimensions > POSTGRES_VECTOR_DIMENSIONS
                ):
                    raise ValueError(
                        f"PostgreSQL supports up to {POSTGRES_VECTOR_DIMENSIONS} embedding dimensions"
                    )
                profiles.append(
                    ModelProfileConfig(
                        id=pid,
                        label=(upd.label or (prior.label if prior else "")).strip(),
                        role=role,
                        provider=upd.provider,
                        model=model,
                        base_url=base_url,
                        api_key=live_key,
                        api_key_env=prior.api_key_env if prior else "DASHSCOPE_API_KEY",
                        dimensions=dimensions,
                        supports_vision=(
                            upd.supports_vision
                            if upd.supports_vision is not None
                            else (prior.supports_vision if prior else False)
                        ),
                        supports_thinking=(
                            upd.supports_thinking
                            if upd.supports_thinking is not None
                            else (prior.supports_thinking if prior else False)
                        ),
                        context_window=(
                            upd.context_window
                            if upd.context_window is not None
                            else (prior.context_window if prior else None)
                        ),
                        batch_size=upd.batch_size or (prior.batch_size if prior else 8),
                        top_n_candidates=(
                            upd.top_n_candidates
                            or (prior.top_n_candidates if prior else DEFAULT_RERANK_CANDIDATES)
                        ),
                        timeout_seconds=(
                            upd.timeout_seconds or (prior.timeout_seconds if prior else 60.0)
                        ),
                        source=(upd.source or (prior.source if prior else "manual")),
                    )
                )
            profiles = [p for p in profiles if p.id not in deleted]
            by_id = {p.id: p for p in profiles}
            for col in cols:
                if not col.has_vectors:
                    continue
                for pid, field in (
                    (col.embedding_profile_id, "embedding"),
                    (col.rerank_profile_id, "reranker"),
                ):
                    if not pid:
                        continue
                    if pid not in by_id:
                        raise ValueError(
                            f"Knowledge base '{col.name}' still uses model profile '{pid}'. "
                            "Clear it before removing the profile."
                        )
                    new_prof = by_id[pid]
                    if field == "embedding" and (
                        new_prof.role != "embedding"
                        or new_prof.provider != col.embed_provider
                        or new_prof.model != col.embed_model
                        or (not col.embedding_dim_custom and new_prof.dimensions != col.embedding_dim)
                    ):
                        raise ValueError(
                            f"Knowledge base '{col.name}' already contains vectors from "
                            f"{col.embed_model} ({col.embedding_dim}d). Clearing is required before "
                            "changing its embedding profile."
                        )
            self.cfg.models.profiles = profiles
        else:
            for col in cols:
                if not col.has_vectors:
                    continue
                if col.embedding_profile_id in deleted or col.rerank_profile_id in deleted:
                    raise ValueError(
                        f"Knowledge base '{col.name}' still uses a model profile you tried to remove. "
                        "Clear it or rebind it first."
                    )
            self.cfg.models.profiles = [p for p in self.cfg.models.profiles if p.id not in deleted]

        stored["model_profiles"] = [
            {
                "id": p.id,
                "label": p.label,
                "role": p.role,
                "provider": p.provider,
                "model": p.model,
                "base_url": p.base_url,
                "api_key_env": p.api_key_env,
                "dimensions": p.dimensions,
                "supports_vision": p.supports_vision,
                "supports_thinking": p.supports_thinking,
                "context_window": p.context_window,
                "batch_size": p.batch_size,
                "top_n_candidates": p.top_n_candidates,
                "timeout_seconds": p.timeout_seconds,
                "source": p.source,
                "api_key_enc": self.secret_box.encrypt(p.api_key or ""),
            }
            for p in self.cfg.models.profiles
        ]

    async def test_provider_connection(
        self, req: TestConnectionRequest, *, usage_tenant_id: str = "default",
    ) -> TestConnectionResponse:
        allow_local = self.cfg.server.allow_local_provider_urls
        base_url = req.base_url.strip()
        if req.provider == "jina" and req.role in {"embedding", "reranker"}:
            base_url = base_url or JINA_BASE_URL
        if req.role != "web_fetch" and req.provider not in {"mock", "none", "exa_free"}:
            if req.role == "web_search" and not base_url:
                base_url = WEB_SEARCH_URLS.get(req.provider, "")
            base_url = validate_provider_base_url(base_url, allow_local=allow_local)
            # Local model servers remain an explicit deployment choice. Hostnames
            # intended for public providers must always use the DNS-pinned client.
            allow_local = allow_local and is_local_or_private_url(base_url)

        t0 = time.perf_counter()

        def _format_exc(exc: Exception) -> str:
            if isinstance(exc, httpx.HTTPStatusError):
                return f"Provider returned HTTP {exc.response.status_code}."
            return "The provider connection could not be verified. Check the endpoint and credentials."

        def _resolve_test_key(saved_provider: str, saved_base_url: str, saved_key: str) -> str:
            if req.api_key and req.api_key.strip():
                return req.api_key.strip()
            if req.profile_id:
                profile = self.cfg.models.profile(req.profile_id)
                if (
                    profile is not None
                    and profile.role == req.role
                    and saved_model_endpoint_matches(req.provider, base_url, profile.provider, profile.base_url)
                ):
                    return profile.resolved_api_key()
            if saved_model_endpoint_matches(req.provider, base_url, saved_provider, saved_base_url):
                return saved_key
            return ""

        if req.role == "embedding":
            if req.provider not in _VALID_EMBED_PROVIDERS:
                raise ValueError(f"Unsupported embedding provider: {req.provider}")
            effective_key = _resolve_test_key(
                self.cfg.models.embedding.provider,
                self.cfg.models.embedding.base_url,
                self.cfg.models.embedding.resolved_api_key(),
            )
            tmp_cfg = EmbeddingModelConfig(
                provider=req.provider,  # type: ignore[arg-type]
                model=req.model.strip(),
                base_url=base_url or "local://mock",
                api_key=effective_key or None,
                api_key_env="DASHSCOPE_API_KEY" if req.provider == "jina" else "",
                dimensions=req.dimensions,
                supports_vision=req.supports_vision,
                timeout_seconds=req.timeout_seconds,
            )
            embedder = create_embedder(tmp_cfg, None if req.api_key else self.provider_keys, allow_local=allow_local)
            try:
                probe = ModalInput(text="DeltaRAG connection verification")
                with model_usage_scope(self.usage, usage_tenant_id):
                    vec = await measure_model_call(
                        embedder.embed_query(probe), embedder, "settings.embed", [probe],
                    )
                ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return TestConnectionResponse(
                    ok=True,
                    role="embedding",
                    provider=req.provider,
                    model=req.model,
                    latency_ms=ms,
                    dimensions=len(vec),
                    detail=f"Connected · {len(vec)}d vector ready",
                )
            except Exception as exc:
                ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return TestConnectionResponse(
                    ok=False,
                    role="embedding",
                    provider=req.provider,
                    model=req.model,
                    latency_ms=ms,
                    detail=_format_exc(exc),
                )
            finally:
                await embedder.close()

        if req.role == "reranker":
            if req.provider not in _VALID_RERANK_PROVIDERS:
                raise ValueError(f"Unsupported reranker provider: {req.provider}")
            if req.provider == "none":
                return TestConnectionResponse(
                    ok=True,
                    role="reranker",
                    provider="none",
                    model="disabled",
                    latency_ms=0.0,
                    detail="Reranker disabled (fast retrieval only)",
                )
            effective_key = _resolve_test_key(
                self.cfg.models.reranker.provider,
                self.cfg.models.reranker.base_url,
                self.cfg.models.reranker.resolved_api_key(),
            )
            tmp_cfg = RerankerModelConfig(
                provider=req.provider,  # type: ignore[arg-type]
                model=req.model.strip(),
                base_url=base_url or "local://mock",
                api_key=effective_key or None,
                api_key_env="DASHSCOPE_API_KEY" if req.provider == "jina" else "",
                supports_vision=req.supports_vision,
                timeout_seconds=req.timeout_seconds,
            )
            reranker = create_reranker(tmp_cfg, None if req.api_key else self.provider_keys, allow_local=allow_local)
            try:
                probe = ModalInput(text="DeltaRAG incremental RAG")
                documents = [
                    ModalInput(text="DeltaRAG uses BLAKE3 chunk diffing and bi-temporal isolation."),
                    ModalInput(text="Today's weather forecast is sunny with light breeze."),
                ]
                with model_usage_scope(self.usage, usage_tenant_id):
                    ranked = await measure_model_call(
                        reranker.rerank(probe, documents, top_n=2),
                        reranker, "settings.rerank", [probe, *documents],
                    )
                ms = round((time.perf_counter() - t0) * 1000.0, 2)
                top_score = ranked[0].score if ranked else 0.0
                return TestConnectionResponse(
                    ok=True,
                    role="reranker",
                    provider=req.provider,
                    model=req.model,
                    latency_ms=ms,
                    detail=f"Connected · ranked {len(ranked)} docs (top score {top_score:.3f})",
                )
            except Exception as exc:
                ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return TestConnectionResponse(
                    ok=False,
                    role="reranker",
                    provider=req.provider,
                    model=req.model,
                    latency_ms=ms,
                    detail=_format_exc(exc),
                )
            finally:
                await reranker.close()

        if req.role == "web_fetch":
            saved = self.cfg.models.web_fetch
            cfg = WebFetchConfig.model_validate({
                "provider": req.provider,
                "timeout_seconds": req.timeout_seconds,
                "fallback_to_builtin": req.fallback_to_builtin,
                "api_key": (req.api_key or "").strip() or (
                    saved.api_key if req.provider == saved.provider and not req.clear_api_key else None
                ),
            })
            result = await execute_web_fetch(cfg, req.test_url or "https://www.iana.org/domains/reserved")
            return TestConnectionResponse(
                ok=result["ok"], role="web_fetch", provider=cfg.provider, model=cfg.provider,
                latency_ms=result["latency_ms"], detail=result.get("summary") or result["error"],
            )

        if req.role == "web_search":
            if req.provider not in _VALID_WEB_SEARCH_PROVIDERS:
                raise ValueError(f"Unsupported web search provider: {req.provider}")
            if req.provider == "none":
                return TestConnectionResponse(
                    ok=True,
                    role="web_search",
                    provider="none",
                    model="disabled",
                    latency_ms=0.0,
                    detail="Web search disabled",
                )
            effective_key = _resolve_test_key(
                self.cfg.models.web_search.provider,
                self.cfg.models.web_search.resolved_base_url(),
                self.cfg.models.web_search.resolved_api_key(),
            )
            default_ws_url = WEB_SEARCH_URLS.get(req.provider, "")
            tmp_ws = WebSearchConfig(
                provider=req.provider,  # type: ignore[arg-type]
                base_url=base_url or default_ws_url,
                api_key=effective_key or None,
                api_key_env=self.cfg.models.web_search.api_key_env,
                max_results=2,
                timeout_seconds=req.timeout_seconds,
            )
            res = await execute_web_search(
                tmp_ws,
                "DeltaRAG incremental retrieval",
                max_results=2,
                allow_local=allow_local,
            )
            ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return TestConnectionResponse(
                ok=bool(res.get("ok")),
                role="web_search",
                provider=req.provider,
                model=req.provider,
                latency_ms=ms,
                detail=str(res.get("summary")) if res.get("ok") else "The search provider connection could not be verified.",
            )

        # role == "llm"
        if req.provider not in _VALID_LLM_PROVIDERS | {"dashscope"}:
            raise ValueError(f"Unsupported LLM provider: {req.provider}")
        if req.provider == "none":
            return TestConnectionResponse(
                ok=True,
                role="llm",
                provider="none",
                model="disabled",
                latency_ms=0.0,
                detail="LLM disabled (DeltaRAG ingestion is 100% LLM-free)",
            )
        effective_key = _resolve_test_key(
            self.cfg.models.llm.provider,
            self.cfg.models.llm.base_url,
            self.cfg.models.llm.resolved_api_key(),
        )
        headers = {"Content-Type": "application/json"}
        if effective_key and req.provider != "ollama":
            headers["Authorization"] = f"Bearer {effective_key}"
        provider = "openai_compat" if req.provider == "dashscope" else req.provider
        probe_cfg = LLMModelConfig(
            provider=provider, model=req.model.strip(), base_url=base_url,
        )
        if req.provider == "ollama":
            base_url = ollama_base_url(base_url)
        else:
            base_url = compatible_model_base(base_url)
            probe_cfg = probe_cfg.model_copy(update={"base_url": base_url})
        endpoint_url = (
            base_url
            if base_url.endswith("/chat/completions")
            else (
                f"{base_url}/chat/completions"
                if base_url.endswith("/v1")
                else f"{base_url}/v1/chat/completions"
            )
        )
        async with runtime_model_client(base_url, timeout=req.timeout_seconds, allow_local=allow_local) as client:
            try:
                payload = {
                    "model": req.model.strip(),
                    "messages": [{"role": "user", "content": "Reply with OK"}],
                    "max_tokens": 4,
                }
                if req.api_key:
                    resp = await client.post(endpoint_url, headers=headers, json=payload)
                else:
                    resp = await self.provider_keys.post(probe_cfg, client, endpoint_url, headers=headers, json=payload)
                resp.raise_for_status()
                with contextlib.suppress(ValueError, AttributeError):
                    data = resp.json()
                    choices = data.get("choices") or []
                    output = (choices[0].get("message") or {}).get("content", "") if choices else ""
                    await record_chat_usage(
                        self.usage, payload=payload, reported=data, provider=req.provider,
                        source="settings.chat", tenant_id=usage_tenant_id, output=str(output or ""),
                    )
                ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return TestConnectionResponse(
                    ok=True,
                    role="llm",
                    provider=req.provider,
                    model=req.model,
                    latency_ms=ms,
                    detail="Connected · chat completions ready",
                )
            except Exception as exc:
                ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return TestConnectionResponse(
                    ok=False,
                    role="llm",
                    provider=req.provider,
                    model=req.model,
                    latency_ms=ms,
                    detail=_format_exc(exc),
                )

    async def fetch_model_catalog(
        self,
        *,
        query: str = "",
        role: str = "",
        provider: str = "",
        limit: int = 200,
        refresh: bool = False,
    ) -> ModelCatalogResponse:
        """Browse the builtin + live model catalogue (models.dev / OpenRouter)."""
        catalog = catalog_service(offline=self.cfg.demo.enabled)
        response = await catalog.load(refresh=refresh)
        response.models = catalog.filter(
            response,
            query=query,
            role=role,
            provider=provider,
            limit=max(1, min(limit, 500)),
        )
        return response

    def model_binding_options(self) -> list[ModelProfileView]:
        """Masked model pool for knowledge-base binding (no credentials leave the server)."""
        return [
            self._mask_profile_view(p)
            for p in self.cfg.models.profiles
            if p.role in {"embedding", "reranker"}
        ]

    def profile_entries(self, role: str | None = None) -> list[ModelCatalogEntry]:
        """Expose the configured pool in catalogue shape so the UI can merge both sources."""
        entries: list[ModelCatalogEntry] = []
        for profile in self.cfg.models.profiles:
            if role and profile.role != role:
                continue
            entries.append(
                ModelCatalogEntry(
                    id=f"profile:{profile.id}",
                    name=profile.display_label(),
                    provider=profile.provider,
                    provider_label=f"Configured · {profile.provider}",
                    role_hint=profile.role,
                    base_url=profile.base_url,
                    dimensions=profile.dimensions if profile.role == "embedding" else None,
                    supports_vision=profile.supports_vision,
                    supports_thinking=profile.supports_thinking,
                    context_window=profile.context_window,
                    input_modalities=["text", "image"]
                    if profile.supports_vision
                    else ["text"],
                    source="builtin",
                )
            )
        return entries

    async def fetch_provider_models(
        self, req: FetchModelsRequest
    ) -> FetchModelsResponse:
        """Fetch live models via OpenAI-compatible GET /models, mapping DashScope native URLs automatically."""
        allow_local = self.cfg.server.allow_local_provider_urls
        provider = req.provider.strip()
        if provider in {"mock", "none"}:
            return FetchModelsResponse(ok=True, source="curated", models=[], detail="No remote models for mock/none")

        if provider == "ollama" and req.role not in {"embedding", "llm"}:
            raise ValueError(f"Unsupported Ollama role: {req.role}")

        raw_base = req.base_url.strip()
        if provider == "jina" and req.role != "llm" and raw_base.rstrip("/") in {"", JINA_BASE_URL, "https://api.jina.ai"}:
            entries, _ = catalog_service().cached_entries()
            return FetchModelsResponse(
                ok=True, source="curated",
                models=[
                    {"id": entry.model_id, "owned_by": "jina"}
                    for entry in entries
                    if entry.provider == "jina" and entry.role_hint == req.role and entry.source == "builtin"
                ],
            )
        if not raw_base:
            return FetchModelsResponse(ok=False, source="fallback", models=[], detail="Base URL is empty")

        base_url = validate_provider_base_url(raw_base, allow_local=allow_local)

        role_cfg = getattr(self.cfg.models, req.role)
        profile = self.cfg.models.profile(req.profile_id or "")
        effective_key = (req.api_key or "").strip()
        if not effective_key:
            if profile and profile.role == req.role and saved_model_endpoint_matches(
                provider, base_url, profile.provider, profile.base_url,
            ):
                effective_key = profile.resolved_api_key()
            elif saved_model_endpoint_matches(provider, base_url, role_cfg.provider, role_cfg.base_url):
                effective_key = role_cfg.resolved_api_key()

        base_url = compatible_model_base(base_url)
        if provider == "ollama":
            models_url = f"{ollama_base_url(base_url)}/api/tags"
        elif base_url.endswith("/models"):
            models_url = base_url
        elif base_url.endswith("/chat/completions"):
            models_url = base_url[: -len("/chat/completions")] + "/models"
        elif base_url.endswith("/embeddings"):
            models_url = base_url[: -len("/embeddings")] + "/models"
        elif base_url.endswith("/rerank"):
            models_url = base_url[: -len("/rerank")] + "/models"
        elif base_url.endswith(("/v1", "/compatible-mode/v1")):
            models_url = f"{base_url}/models"
        else:
            models_url = f"{base_url}/v1/models"

        headers: dict[str, str] = {"Accept": "application/json"}
        if effective_key and req.provider != "ollama":
            headers["Authorization"] = f"Bearer {effective_key}"

        try:
            async with runtime_model_client(base_url, timeout=req.timeout_seconds, allow_local=allow_local) as client:
                resp = await client.get(models_url, headers=headers)
                resp.raise_for_status()
                payload = resp.json()
            list_key = "models" if provider == "ollama" else "data"
            raw_list = payload.get(list_key) if isinstance(payload, dict) else payload
            if not isinstance(raw_list, list):
                raw_list = []

            seen: set[str] = set()
            models: list[dict[str, Any]] = []
            for item in raw_list:
                if isinstance(item, str):
                    mid = item.strip()
                    owned = ""
                elif isinstance(item, dict):
                    mid = str(item.get("id") or item.get("model") or item.get("name") or "").strip()
                    owned = str(item.get("owned_by") or "")
                else:
                    continue
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                models.append({"id": mid, "owned_by": owned})

            # Sort smartly by role relevance so matching models appear near the top
            def _role_rank(m: dict[str, Any]) -> tuple[int, str]:
                low = m["id"].lower()
                if req.role == "embedding":
                    if "embed" in low or "bge" in low or "e5" in low or "jina" in low:
                        return (0, low)
                    return (1, low)
                if req.role == "reranker":
                    if "rerank" in low or "gte-rerank" in low:
                        return (0, low)
                    return (1, low)
                if "embed" in low or "rerank" in low or "tts" in low or "asr" in low or "whisper" in low:
                    return (2, low)
                return (0, low)

            models.sort(key=_role_rank)
            return FetchModelsResponse(
                ok=True,
                source="remote",
                models=models,
                detail=f"Loaded {len(models)} models from {models_url}",
            )
        except Exception as exc:
            detail = (
                f"HTTP {exc.response.status_code}: {exc.response.text[:160]}"
                if isinstance(exc, httpx.HTTPStatusError)
                else str(exc)[:200]
            )
            return FetchModelsResponse(
                ok=False,
                source="fallback",
                models=[],
                detail=detail,
            )

    # --- External MCP Servers ---

    async def _load_external_mcp_raw(self) -> list[dict[str, Any]]:
        return await ResourceStore(self, PLATFORM_SKILLS, "mcp").list()

    def _mask_external_mcp(self, item: dict[str, Any]) -> ExternalMcpServerView:
        token_enc = str(item.get("auth_token_enc") or "")
        plain = self.secret_box.decrypt(token_enc) if token_enc else ""
        return ExternalMcpServerView(
            id=str(item.get("id") or ""),
            name=str(item.get("name") or ""),
            transport=item.get("transport") if item.get("transport") in {"http", "stdio"} else "http",
            url=str(item.get("url") or ""),
            command=str(item.get("command") or ""),
            args=[str(a) for a in (item.get("args") or [])],
            has_auth_token=bool(plain),
            auth_token_masked=mask_secret(plain) if plain else "",
            enabled=bool(item.get("enabled", True)),
            status=item.get("status") if item.get("status") in {"untested", "connected", "error"} else "untested",
            last_error=str(item.get("last_error") or ""),
            tools=list(item.get("tools") or []),
            updated_at=str(item.get("updated_at") or ""),
        )

    async def list_external_mcp_servers(self) -> list[ExternalMcpServerView]:
        raw = await self._load_external_mcp_raw()
        return [self._mask_external_mcp(item) for item in raw]

    async def get_enabled_external_mcp_servers_decrypted(self) -> list[dict[str, Any]]:
        raw = await self._load_external_mcp_raw()
        out: list[dict[str, Any]] = []
        for item in raw:
            if not item.get("enabled", True):
                continue
            token_enc = str(item.get("auth_token_enc") or "")
            out.append(
                {
                    "id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "transport": item.get("transport", "http"),
                    "url": str(item.get("url") or ""),
                    "command": str(item.get("command") or ""),
                    "args": [str(a) for a in (item.get("args") or [])],
                    "auth_token": self.secret_box.decrypt(token_enc) if token_enc else "",
                    "tools": list(item.get("tools") or []),
                }
            )
        return out

    async def create_external_mcp_server(
        self, req: ExternalMcpServerCreateRequest
    ) -> ExternalMcpServerView:
        allow_local = self.cfg.server.allow_local_provider_urls
        clean_url = ""
        if req.transport == "http":
            if not req.url.strip():
                raise ValueError("HTTP MCP server requires a valid URL.")
            clean_url = validate_provider_base_url(req.url.strip(), allow_local=allow_local)
        else:
            if not req.command.strip():
                raise ValueError("Stdio MCP server requires a command.")
            command = req.command.strip()
            if not self.cfg.server.mcp_stdio_enabled:
                raise ValueError(
                    "Stdio MCP servers execute host commands and are disabled by default. "
                    "Set server.mcp_stdio_enabled: true to opt in."
                )
            # An empty allowlist means "no command is permitted", never "allow everything".
            # Permitting the full set requires the explicit `..._allow_any_command` switch.
            allowed = self.cfg.server.mcp_stdio_allowed_commands
            if not self.cfg.server.mcp_stdio_allow_any_command:
                if not allowed:
                    raise ValueError(
                        "No stdio commands are permitted. Configure "
                        "server.mcp_stdio_allowed_commands with absolute executable paths."
                    )
                if command not in allowed:
                    raise ValueError(
                        f"Command '{command}' is not permitted by "
                        "server.mcp_stdio_allowed_commands. Entries must match the command "
                        "exactly; basename matching is not allowed."
                    )

        token_plain = (req.auth_token or "").strip()
        token_enc = self.secret_box.encrypt(token_plain) if token_plain else ""
        now_iso = datetime.now(UTC).isoformat()

        entry: dict[str, Any] = {
            "name": req.name.strip(),
            "transport": req.transport,
            "url": clean_url,
            "command": req.command.strip(),
            "args": [a.strip() for a in req.args if a.strip()],
            "auth_token_enc": token_enc,
            "enabled": req.enabled,
            "status": "untested",
            "last_error": "",
            "tools": [],
            "updated_at": now_iso,
        }
        created = await ResourceStore(self, PLATFORM_SKILLS, "mcp").write(entry)
        return self._mask_external_mcp(created)

    async def toggle_external_mcp_server(
        self, server_id: str, enabled: bool
    ) -> ExternalMcpServerView:
        item = await ResourceStore(self, PLATFORM_SKILLS, "mcp").write(
            {"enabled": enabled, "updated_at": datetime.now(UTC).isoformat()}, resource_id=server_id,
        )
        return self._mask_external_mcp(item)

    async def delete_external_mcp_server(self, server_id: str) -> bool:
        try:
            await ResourceStore(self, PLATFORM_SKILLS, "mcp").write(None, resource_id=server_id)
        except KeyError:
            return False
        return True

    async def test_external_mcp_server(self, server_id: str) -> ExternalMcpServerView:
        items = await self._load_external_mcp_raw()
        for item in items:
            if item.get("id") == server_id:
                token_enc = str(item.get("auth_token_enc") or "")
                token_plain = self.secret_box.decrypt(token_enc) if token_enc else ""
                ok, tools, detail = await probe_external_mcp_server(
                    transport=str(item.get("transport") or "http"),
                    url=str(item.get("url") or ""),
                    command=str(item.get("command") or ""),
                    args=[str(a) for a in (item.get("args") or [])],
                    auth_token=token_plain,
                    allow_local=self.cfg.server.allow_local_provider_urls,
                )
                changes = {
                    "status": "connected" if ok else "error", "last_error": "" if ok else detail,
                    "tools": tools if ok else [], "updated_at": datetime.now(UTC).isoformat(),
                    "discovery_revision": DISCOVERY_REVISION,
                }
                updated = await ResourceStore(self, PLATFORM_SKILLS, "mcp").write(
                    changes, resource_id=server_id, version=item["version"],
                )
                return self._mask_external_mcp(updated)
        raise KeyError(f"External MCP server '{server_id}' not found.")

    @property
    def skills(self) -> ScopedSkills:
        return ScopedSkills(self.storage)

    # --- Collections ---

    def _validate_vision_binding(
        self, embedding_profile_id: str, rerank_profile_id: str
    ) -> None:
        emb_cfg = self._embedding_config_for_profile(embedding_profile_id)
        if not emb_cfg.supports_vision:
            raise ValueError(
                f"'{emb_cfg.model}' cannot embed images. Bind a multimodal embedding model first."
            )
        rr_cfg = self._reranker_config_for_profile(rerank_profile_id)
        if rr_cfg.provider != "none" and not rr_cfg.supports_vision:
            raise ValueError(
                f"'{rr_cfg.model}' cannot rerank images. Bind a vision-capable rerank model first."
            )

    def _validate_collection_models(
        self,
        *,
        embedding_profile_id: str,
        rerank_profile_id: str,
        embedding_dim: int | None,
        requires_vision: bool,
    ) -> tuple[EmbeddingModelConfig, RerankerModelConfig]:
        """Resolve and validate a knowledge base's embedding/rerank bindings."""
        emb_profile = self.cfg.models.profile(embedding_profile_id)
        if embedding_profile_id and (emb_profile is None or emb_profile.role != "embedding"):
            raise ValueError(f"Unknown embedding model profile: {embedding_profile_id}")
        rr_profile = self.cfg.models.profile(rerank_profile_id)
        if rerank_profile_id and (rr_profile is None or rr_profile.role != "reranker"):
            raise ValueError(f"Unknown reranker model profile: {rerank_profile_id}")
        emb_cfg = self._embedding_config_for_profile(embedding_profile_id)
        rr_cfg = self._reranker_config_for_profile(rerank_profile_id)
        effective_dim = emb_cfg.dimensions if embedding_dim is None else embedding_dim
        if not 16 <= effective_dim <= 4096:
            raise ValueError("Embedding dimensions must be between 16 and 4096.")
        if self.cfg.storage.backend == "postgres" and effective_dim > POSTGRES_VECTOR_DIMENSIONS:
            raise ValueError(
                f"PostgreSQL supports up to {POSTGRES_VECTOR_DIMENSIONS} embedding dimensions."
            )
        if requires_vision:
            if not emb_cfg.supports_vision:
                raise ValueError(
                    f"'{emb_cfg.model}' cannot embed images. A multimodal knowledge base needs a "
                    "vision-capable embedding model."
                )
            if rr_cfg.provider not in {"none"} and not rr_cfg.supports_vision:
                raise ValueError(
                    f"'{rr_cfg.model}' cannot rerank images. A multimodal knowledge base needs a "
                    "vision-capable rerank model."
                )
        return emb_cfg.model_copy(update={"dimensions": effective_dim}), rr_cfg

    async def _remember_source_bytes(self, lineage_id: str, data: bytes, ext: str) -> None:
        uri, _digest, _size = await asyncio.to_thread(self.cas.put_bytes, data, ext or "bin")
        await self.storage.set_lineage_source_blob(lineage_id, uri)

    # --- API keys -----------------------------------------------------------

    async def create_api_key(
        self, *, name: str, scopes: list[str], tenant_id: str, created_by: str
    ) -> tuple[dict[str, Any], str]:
        """Create a key and return its public view plus the one-time plaintext."""
        cleaned = normalise_scopes(scopes)
        plaintext, digest, prefix = generate_key()
        key = await self.storage.create_api_key(
            key_id=uuid.uuid4().hex,
            name=(name.strip() or "Untitled key")[:80],
            key_hash=digest,
            prefix=prefix,
            tenant_id=tenant_id or "default",
            created_by=created_by,
            scopes=cleaned,
        )
        return public_key_view(key), plaintext

    async def list_api_keys(self, tenant_id: str) -> list[dict[str, Any]]:
        keys = await self.storage.list_api_keys(tenant_id or "default")
        return [public_key_view(key) for key in keys]

    async def revoke_api_key(self, key_id: str, tenant_id: str) -> bool:
        return await self.storage.revoke_api_key(key_id, tenant_id or "default")

    async def authenticate_api_key(self, token: str) -> dict[str, Any] | None:
        with system_rls_bypass("Authenticate a workspace API key by its digest"):
            key = await self.storage.get_api_key_by_hash(hash_key(token))
        if not key or key.get("revoked_at") or not await self.rbac.workspace_exists(key["tenant_id"]):
            return None
        with tenant_scope(key["tenant_id"]), contextlib.suppress(Exception):
            await self.storage.touch_api_key(key["key_id"])
        return key

    @staticmethod
    def api_key_can(key: dict[str, Any], scope: str) -> bool:
        return key_can(key, scope)

    # --- Usage --------------------------------------------------------------

    async def usage_summary(
        self,
        tenant_id: str,
        *,
        days: int = 30,
        user_id: str = "",
        refresh_pricing: bool = False,
    ) -> dict[str, Any]:
        return await self.usage.summary(
            tenant_id, days=days, user_id=user_id, refresh_pricing=refresh_pricing
        )

    # --- Benchmarks ---------------------------------------------------------

    def benchmark_runner(self) -> BenchmarkRunner:
        if self._benchmark_runner is None:
            self._benchmark_runner = BenchmarkRunner(self)
        return self._benchmark_runner

    @staticmethod
    def benchmark_datasets() -> list[dict[str, Any]]:
        return list_datasets()

    async def ensure_collection(
        self,
        name: str,
        description: str = "",
        *,
        tenant_id: str = "default",
        created_by: str = "",
        embedding_profile_id: str = "",
        rerank_profile_id: str = "",
        embedding_dim: int | None = None,
        requires_vision: bool = False,
        formal_only: bool = False,
    ) -> CollectionInfo:
        existing = await self.storage.get_collection(name)
        if existing:
            if formal_only and not existing.formal_only:
                raise ValueError("A regular collection already uses this name. Create a new formal library.")
            return existing
        emb_cfg, rr_cfg = self._validate_collection_models(
            embedding_profile_id=embedding_profile_id,
            rerank_profile_id=rerank_profile_id,
            embedding_dim=embedding_dim,
            requires_vision=requires_vision,
        )
        created = await self.storage.create_collection(
            name=name,
            formal_only=formal_only,
            embed_provider=emb_cfg.provider,
            embed_model=emb_cfg.model,
            embedding_dim=emb_cfg.dimensions,
            embedding_dim_custom=embedding_dim is not None,
            description=description,
            tenant_id=tenant_id,
            created_by=created_by,
            embedding_profile_id=embedding_profile_id,
            rerank_provider=rr_cfg.provider,
            rerank_model=rr_cfg.model,
            rerank_profile_id=rerank_profile_id,
            requires_vision=requires_vision,
        )
        if formal_only and not created.formal_only:
            raise ValueError("A regular collection already uses this name. Create a new formal library.")
        return created

    async def list_collections(self) -> list[CollectionInfo]:
        return [col for col in await self.storage.list_collections() if col.tenant_id != BENCHMARK_TENANT]

    async def get_collection(self, name: str) -> CollectionInfo | None:
        return await self.storage.get_collection(name)

    async def update_collection(
        self,
        name: str,
        *,
        new_name: str | None = None,
        description: str | None = None,
        embedding_profile_id: str | None = None,
        rerank_profile_id: str | None = None,
        embedding_dim: int | None = None,
        requires_vision: bool | None = None,
    ) -> CollectionInfo:
        current = await self.get_collection(name)
        if current is None:
            raise KeyError(name)
        target = new_name.strip() if new_name is not None else name

        binding_requested = any(
            value is not None
            for value in (
                embedding_profile_id,
                rerank_profile_id,
                embedding_dim,
                requires_vision,
            )
        )
        if binding_requested:
            next_embed_pid = (
                current.embedding_profile_id
                if embedding_profile_id is None
                else embedding_profile_id.strip()
            )
            next_rerank_pid = (
                current.rerank_profile_id
                if rerank_profile_id is None
                else rerank_profile_id.strip()
            )
            next_vision = current.requires_vision if requires_vision is None else requires_vision

            if next_embed_pid == current.embedding_profile_id and embedding_dim is None:
                # Only rerank/vision changed: keep the stored embedding spec untouched so a
                # legacy width mismatch can never masquerade as a model change.
                embed_provider, embed_model, embed_dim = (
                    current.embed_provider,
                    current.embed_model,
                    current.embedding_dim,
                )
                if next_vision:
                    self._validate_vision_binding(next_embed_pid, next_rerank_pid)
            else:
                emb_cfg, _ = self._validate_collection_models(
                    embedding_profile_id=next_embed_pid,
                    rerank_profile_id=next_rerank_pid,
                    embedding_dim=(
                        current.embedding_dim
                        if embedding_dim is None and current.embedding_dim_custom
                        else embedding_dim
                    ),
                    requires_vision=next_vision,
                )
                embed_provider, embed_model, embed_dim = (
                    emb_cfg.provider,
                    emb_cfg.model,
                    emb_cfg.dimensions,
                )
                embedding_changed = (
                    embed_provider != current.embed_provider
                    or embed_model != current.embed_model
                    or embed_dim != current.embedding_dim
                    or next_embed_pid != current.embedding_profile_id
                )
                if embedding_changed and current.has_vectors:
                    raise ValueError(
                        f"'{name}' already contains vectors built with {current.embed_model} "
                        f"({current.embedding_dim}d). Embedding models are immutable once data is "
                        "indexed — clear the knowledge base and rebuild it to switch models."
                    )

            if rerank_profile_id is not None:
                rr_profile = self.cfg.models.profile(next_rerank_pid)
                if next_rerank_pid and (rr_profile is None or rr_profile.role != "reranker"):
                    raise ValueError(f"Unknown reranker model profile: {next_rerank_pid}")
                rr_cfg = self._reranker_config_for_profile(next_rerank_pid)
                if next_vision and rr_cfg.provider != "none" and not rr_cfg.supports_vision:
                    raise ValueError(
                        f"'{rr_cfg.model}' cannot rerank images. A multimodal knowledge base "
                        "needs a vision-capable rerank model."
                    )
            else:
                rr_cfg = None

            await self.storage.update_collection_bindings(
                current.collection_id,
                embed_provider=embed_provider,
                embed_model=embed_model,
                embedding_dim=embed_dim,
                embedding_dim_custom=current.embedding_dim_custom or embedding_dim is not None,
                embedding_profile_id=next_embed_pid,
                rerank_provider=(rr_cfg.provider if rr_cfg else current.rerank_provider),
                rerank_model=(rr_cfg.model if rr_cfg else current.rerank_model),
                rerank_profile_id=next_rerank_pid,
                requires_vision=next_vision,
            )

        updated = await self.storage.update_collection_profile(
            name,
            new_name=target if target != name else None,
            description=None if description is None else description.strip(),
        )
        if updated is None:
            raise KeyError(name)
        if target != name:
            await self.rbac.rename_collection(name, target)
        return await self.get_collection(target) or updated

    async def delete_collection(self, name: str) -> int:
        zero_blobs = await self.storage.delete_collection(name)
        purged = 0
        for uri in zero_blobs:
            if await purge_unreferenced_blob(self.storage, self.cas, uri):
                purged += 1
        return purged

    async def clear_collection(self, collection_id: str) -> int:
        current = await self.storage.get_collection_by_id(collection_id)
        unreferenced_blobs = await self.storage.clear_collection(
            collection_id,
            embed_provider=self.embedder.provider_name,
            embed_model=self.embedder.model_name,
            embedding_dim=self.embedder.dimensions,
            embedding_profile_id="",
            rerank_provider=self.reranker.provider_name,
            rerank_model=self.reranker.model_name,
            rerank_profile_id="",
            requires_vision=(
                bool(current.requires_vision) if current is not None else None
            )
            if self.cfg.models.embedding.supports_vision
            else False,
        )
        purged = 0
        for uri in unreferenced_blobs:
            if await purge_unreferenced_blob(self.storage, self.cas, uri):
                purged += 1
        return purged

    # --- Ingestion, Bi-Temporal Staging & Deletion ---

    async def enqueue_file_ingest(
        self, *, collection_name: str, external_id: str,
        file_path: str | Path | None = None, upload: BinaryIO | None = None,
        source_filename: str | None = None, title: str | None = None,
        publication_status: PublicationStatus | None = None,
        valid_from: datetime | None = None, valid_to: datetime | None = None,
        async_embed: bool = True, initiator_user_id: str = "",
    ) -> IngestJobRecord:
        if self.cfg.demo.enabled:
            raise PermissionError("Asynchronous file ingestion is disabled in online demo mode.")
        collection = await self.storage.get_collection(collection_name)
        if collection is None:
            raise KeyError("Knowledge base not found.")
        self._assert_vision_capable(collection)
        source = Path(file_path) if file_path is not None else upload
        if source is None or (file_path is not None and upload is not None):
            raise ValueError("Provide one file path or upload stream.")
        return await self._ingest_worker.enqueue(
            collection, external_id, source,
            source_filename or (source.name if isinstance(source, Path) else "upload.txt"),
            title, valid_from, valid_to, async_embed, initiator_user_id, publication_status,
        )

    async def get_ingest_job(self, collection_name: str, job_id: str) -> IngestJobRecord:
        collection = await self.storage.get_collection(collection_name)
        record = await self.storage.get_ingest_job(collection.collection_id, job_id) if collection else None
        if record is None:
            raise KeyError("Ingest job not found.")
        return record

    async def list_ingest_jobs(self, collection_name: str, limit: int = 50) -> list[IngestJobRecord]:
        collection = await self.storage.get_collection(collection_name)
        if collection is None:
            raise KeyError("Knowledge base not found.")
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200.")
        return await self.storage.list_ingest_jobs(collection.collection_id, limit)

    async def ingest_job_metrics(self, collection_name: str) -> IngestJobMetrics:
        collection = await self.storage.get_collection(collection_name)
        if collection is None:
            raise KeyError("Knowledge base not found.")
        return summarize_ingest_metrics(await self.storage.ingest_jobs.ingest_metric_rows(collection.collection_id))

    async def _mirror_git_document(
        self, collection: str, external_id: str, payload: bytes | None,
    ) -> None:
        if self.cfg.demo.enabled:
            return
        try:
            from deltarag.git_ingest import mirror_document

            await mirror_document(self, collection, external_id, payload)
        except Exception:
            logger.warning("Git mirror failed for %s", external_id, exc_info=True)

    async def upsert_file(
        self,
        *,
        collection_name: str,
        external_id: str,
        file_path: str | Path,
        source_filename: str | None = None,
        title: str | None = None,
        publication_status: PublicationStatus | None = None,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        async_embed: bool = False,
        source_digest: str = "",
        source_format: str = "",
        expect_version: int | None = None,
    ) -> DiffReceipt:
        if expect_version:
            existing = await self.get_document_by_external_id(collection_name, external_id)
            current = 0 if existing is None or existing.is_deleted else existing.current_version
            if current != expect_version:
                raise ConcurrencyConflictError(
                    f"Document {external_id} is version {current}, not {expect_version}."
                )
        col = await self.ensure_collection(
            collection_name, tenant_id=current_tenant_context().tenant_id or "default"
        )
        self._assert_vision_capable(col)
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")
        with model_usage_scope(self.usage, col.tenant_id, col.name):
            receipt = await self.diff_engine_for(self.embedder_for_collection(col)).upsert(
                collection=col,
                external_id=external_id,
                title=title or path.stem,
                file_path=path,
                source_filename=source_filename,
                publication_status=publication_status,
                valid_from=valid_from,
                valid_to=valid_to,
                async_embed=async_embed,
                source_digest=source_digest,
                source_format=source_format or "md",
            )
        from deltarag.directory_binding import bound_target

        await self._remember_source_bytes(
            receipt.lineage_id, path.read_bytes(), path.suffix.lstrip(".") or "bin",
        )
        if bound_target(self.cfg, collection_name, external_id) is None:
            payload = _git_file_bytes(path)
            if payload is not None:
                await self._mirror_git_document(collection_name, external_id, payload)
        return receipt

    async def upsert_text(
        self,
        *,
        collection_name: str,
        external_id: str,
        text_content: str,
        title: str | None = None,
        source_format: str = "md",
        publication_status: PublicationStatus | None = None,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        async_embed: bool = False,
        editor_actor: str = "",
        metadata: dict[str, str] | KeepMetadata = KEEP_METADATA,
        source_digest: str = "",
        expect_version: int | None = None,
    ) -> DiffReceipt:
        from deltarag.directory_binding import CommitPendingError, bound_target, replace_text
        from deltarag.engine.hasher import compute_blake3_bytes

        if expect_version:
            existing = await self.get_document_by_external_id(collection_name, external_id)
            current = 0 if existing is None or existing.is_deleted else existing.current_version
            if current != expect_version:
                raise ConcurrencyConflictError(
                    f"Document {external_id} is version {current}, not {expect_version}."
                )
        target = bound_target(self.cfg, collection_name, external_id)
        digest = source_digest
        if target is not None:
            replace_text(target, text_content)
            digest = compute_blake3_bytes(target.read_bytes())
        try:
            col = await self.ensure_collection(
                collection_name, tenant_id=current_tenant_context().tenant_id or "default"
            )
            self._assert_vision_capable(col)
            check_publication(col, publication_status, valid_from, title or external_id)
            parsed = await parse_inline_images(
                self, col, text_content, title or external_id, source_format, editor_actor,
            )
            with model_usage_scope(self.usage, col.tenant_id, col.name):
                receipt = await self.diff_engine_for(self.embedder_for_collection(col)).upsert(
                    collection=col,
                    external_id=external_id,
                    title=title or external_id,
                    text_content=text_content,
                    parsed_override=parsed,
                    source_format=source_format,
                    publication_status=publication_status,
                    valid_from=valid_from,
                    valid_to=valid_to,
                    async_embed=async_embed,
                    metadata=metadata,
                    source_digest=digest,
                )
        except Exception as exc:
            if target is not None:
                raise CommitPendingError(
                    "The file is updated and the version was not confirmed. Retry the ingest."
                ) from exc
            raise
        await self.storage.set_lineage_source_blob(receipt.lineage_id, "")
        if target is None:
            await self._mirror_git_document(collection_name, external_id, text_content.encode("utf-8"))
        return receipt

    async def upsert_parsed(
        self,
        *,
        collection_name: str,
        external_id: str,
        title: str,
        parsed: ParseResult,
        publication_status: PublicationStatus | None = None,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        async_embed: bool = False,
    ) -> DiffReceipt:
        col = await self.ensure_collection(
            collection_name, tenant_id=current_tenant_context().tenant_id or "default"
        )
        self._assert_vision_capable(col)
        with model_usage_scope(self.usage, col.tenant_id, col.name):
            return await self.diff_engine_for(self.embedder_for_collection(col)).upsert(
                collection=col,
                external_id=external_id,
                title=title,
                parsed_override=parsed,
                publication_status=publication_status,
                valid_from=valid_from,
                valid_to=valid_to,
                async_embed=async_embed,
            )

    async def activate_due_staged(self, now: datetime | None = None) -> int:
        return await self.storage.activate_due_staged(now or datetime.now(UTC))

    async def delete_document(
        self,
        *,
        collection_name: str,
        external_id: str,
        hard_delete: bool = False,
    ) -> DeleteReceipt:
        col = await self.storage.get_collection(collection_name)
        if not col:
            raise KeyError(f"Collection '{collection_name}' not found.")
        receipt = await self.diff_engine_for(self.embedder_for_collection(col)).delete(
            collection=col, external_id=external_id, hard_delete=hard_delete
        )
        await self._mirror_git_document(collection_name, external_id, None)
        return receipt

    # --- Documents, Versions & TOC Navigation ---

    async def list_documents(
        self, collection_name: str, include_deleted: bool = True
    ) -> list[DocLineage]:
        col = await self.storage.get_collection(collection_name)
        if not col:
            return []
        return await self.storage.list_lineages(col.collection_id, include_deleted=include_deleted)

    async def get_document_by_lineage(self, lineage_id: str) -> DocLineage | None:
        return await self.storage.get_lineage(lineage_id)

    async def get_document_by_external_id(
        self, collection_name: str, external_id: str
    ) -> DocLineage | None:
        col = await self.storage.get_collection(collection_name)
        if not col:
            return None
        return await self.storage.get_lineage_by_external_id(col.collection_id, external_id)

    async def document_editor_content(
        self, collection_name: str, external_id: str
    ) -> dict[str, Any]:
        """Reconstruct editable Markdown from the active version's text chunks."""
        lineage = await self.get_document_by_external_id(collection_name, external_id)
        if lineage is None:
            raise KeyError(f"Document '{external_id}' not found.")
        version = await self.storage.get_active_version_for_lineage(lineage.lineage_id)
        if version is None:
            version = lineage.current_version
        chunks = await self.storage.get_chunks_for_version(lineage.lineage_id, version)
        text_chunks = [
            chunk
            for chunk in chunks
            if chunk.modality == "text" and (chunk.text_content or "").strip()
        ]
        blocks: list[str] = []
        current_section = ""
        for chunk in text_chunks:
            section = (chunk.section_path or lineage.title or "Document").strip()
            if section != current_section:
                current_section = section
                parts = [part.strip() for part in section.split(" > ") if part.strip()]
                level = min(6, max(1, len(parts)))
                blocks.append(f"{'#' * level} {parts[-1] if parts else section}")
            blocks.append(chunk.text_content.strip())
        original = await self.storage.get_version_markdown(lineage.lineage_id, version)
        fmt = (lineage.source_format or "md").lower()
        return {
            "external_id": lineage.external_id,
            "title": lineage.title,
            "source_format": fmt,
            "version": version,
            "editable": fmt in EDITABLE_TEXT_FORMATS and bool(text_chunks or original),
            "content": original if original is not None else "\n\n".join(blocks),
            "chunk_count": len(text_chunks),
            "reason": ""
            if fmt in EDITABLE_TEXT_FORMATS
            else "Only Markdown and plain-text documents can be edited in Studio.",
        }

    async def list_versions(
        self, lineage_id: str, *, collection_name: str | None = None
    ) -> list[DocVersion]:
        if collection_name is not None:
            col = await self.storage.get_collection(collection_name)
            lineage = await self.storage.get_lineage(lineage_id)
            if not col or not lineage or lineage.collection_id != col.collection_id:
                raise KeyError("Document lineage not found in collection.")
        return await self.storage.list_versions(lineage_id)

    async def get_version(self, lineage_id: str, version: int) -> DocVersion | None:
        return await self.storage.get_version(lineage_id, version)

    async def get_recent_commits(
        self, collection_name: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        col = await self.storage.get_collection(collection_name)
        if not col:
            return []
        return await self.storage.get_recent_commits(col.collection_id, limit=limit)

    async def get_anchor_chain(
        self, collection_name: str, anchor_id: str
    ) -> list[ChunkRecord]:
        col = await self.storage.get_collection(collection_name)
        if not col:
            return []
        return await self.storage.get_anchor_chain(col.collection_id, anchor_id)

    async def compare_versions(
        self,
        *,
        collection_name: str,
        external_id: str | None = None,
        lineage_id: str | None = None,
        version_a: int | None = None,
        version_b: int | None = None,
    ) -> VersionCompareResult:
        lineage: DocLineage | None = None
        if lineage_id:
            col = await self.storage.get_collection(collection_name)
            cand = await self.storage.get_lineage(lineage_id)
            if col and cand and cand.collection_id == col.collection_id:
                lineage = cand
        elif external_id:
            lineage = await self.get_document_by_external_id(collection_name, external_id)
        if not lineage:
            raise KeyError("Document lineage not found.")

        vb = version_b if version_b is not None else lineage.current_version
        va = version_a if version_a is not None else max(1, vb - 1)

        doc_va = await self.storage.get_version(lineage.lineage_id, va)
        doc_vb = await self.storage.get_version(lineage.lineage_id, vb)
        if not doc_va or not doc_vb:
            raise KeyError(f"Requested versions v{va}/v{vb} not found for '{lineage.external_id}'.")

        chunks_a = await self.storage.get_chunks_for_version(lineage.lineage_id, va)
        chunks_b = await self.storage.get_chunks_for_version(lineage.lineage_id, vb)
        if va < vb:
            edges_b = await self.storage.list_lineage_edges(
                lineage.lineage_id,
                from_version_exclusive=va,
                to_version_inclusive=vb,
            )
        else:
            edges_b = await self.storage.list_lineage_edges(lineage.lineage_id, vb)
        toc_diff = diff_toc_trees(
            doc_va.toc_tree,
            doc_vb.toc_tree,
            chunks_a=chunks_a,
            chunks_b=chunks_b,
            lineage_edges=edges_b,
        )
        anchor_changes, counts = diff_version_chunks_by_anchor(chunks_a, chunks_b, edges_b)

        return VersionCompareResult(
            collection=collection_name,
            lineage_id=lineage.lineage_id,
            external_id=lineage.external_id,
            title=lineage.title,
            version_a=va,
            version_b=vb,
            toc_diff=toc_diff,
            section_changes=section_changes(
                lineage.lineage_id, lineage.external_id, va, vb,
                doc_va.toc_tree, doc_vb.toc_tree, diff=toc_diff,
                chunks_a=chunks_a, chunks_b=chunks_b,
            ) if self.cfg.lab.tree_diff_change_routing else None,
            anchor_changes=anchor_changes,
            lineage_edges=edges_b,
            summary=counts,
        )

    async def browse_doc_tree(
        self,
        *,
        collection_name: str,
        external_id: str | None = None,
        lineage_id: str | None = None,
        version: int | None = None,
        section_path: str = "",
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
    ) -> dict[str, Any]:
        historical = at_time is not None or at_tx_time is not None
        if historical and version is not None:
            raise ValueError("Use either a version or snapshot timestamps.")
        lineage: DocLineage | None = None
        if lineage_id:
            col = await self.storage.get_collection(collection_name)
            cand = await self.storage.get_lineage(lineage_id)
            if col and cand and cand.collection_id == col.collection_id:
                lineage = cand
        else:
            lineage = await self.get_document_by_external_id(collection_name, external_id or "")
        if not lineage:
            raise KeyError("Document lineage not found.")

        snapshot: dict[str, Any] = {}
        if historical:
            valid = at_time or datetime.now(UTC)
            bind = self.cfg.lab.snapshot_citation_binding
            known = at_tx_time or (datetime.now(UTC) if bind else None)
            visible = await self.storage.get_lineage_chunks_at(
                lineage.lineage_id, valid, known
            )
            if not visible:
                raise KeyError("No visible document content at the requested snapshot.")
            ver_num = max(chunk.version for chunk in visible)
            if bind and known is not None:
                from deltarag.engine.identifier_lookup import bind_snapshot

                document = await bind_snapshot(self.storage, lineage, visible, valid, known)
                if document.members and all(
                    c.version == document.version or document.binding(c) for c in visible
                ):
                    ver_num = document.version
                    visible = [
                        c if c.version == ver_num else c.model_copy(
                            update={"version": ver_num, "origin_version": c.version}
                        )
                        for c in visible
                    ]
            prefix = section_path.strip().casefold()
            chunks = sorted(
                (chunk for chunk in visible if chunk.section_path.casefold().startswith(prefix)),
                key=lambda chunk: (chunk.page_num or 0, chunk.section_path, chunk.chunk_id),
            )
            refs = await historical_cross_refs(self.storage, chunks)
            snapshot = {
                "at_time": valid.isoformat(),
                "at_tx_time": at_tx_time.isoformat() if at_tx_time else None,
                "cross_refs": {
                    key: [edge.model_dump(mode="json") for edge in edges]
                    for key, edges in refs.items()
                },
            }
        elif version is not None:
            ver_num = version
        else:
            active_ver = await self.storage.get_active_version_for_lineage(lineage.lineage_id)
            ver_num = active_ver if active_ver is not None else lineage.current_version
        doc_ver = await self.storage.get_version(lineage.lineage_id, ver_num)
        toc: list[TocNode] = doc_ver.toc_tree if doc_ver else lineage.active_toc
        if historical and doc_ver is None:
            raise KeyError("Document version not found for the requested snapshot.")
        if not historical:
            chunks = await self.storage.get_section_chunks(
                lineage.lineage_id, ver_num, section_path_prefix=section_path
            )
        return {
            **snapshot,
            "collection": collection_name,
            "lineage_id": lineage.lineage_id,
            "external_id": lineage.external_id,
            "title": lineage.title,
            "version": ver_num,
            "section_path": section_path,
            "toc_tree": [n.model_dump(mode="json") for n in toc],
            "chunks": [c.model_dump(mode="json") for c in chunks],
        }

    # --- Retrieval ---

    @limit_searches
    async def routed_search(
        self, *, collection_name: str, request: RoutedSearchRequest, image_bytes: bytes | None = None,
    ) -> RoutedSearchResponse:
        check_query(request.query)
        col = await self.storage.get_collection(collection_name)
        if col is None:
            raise KeyError(f"Collection '{collection_name}' not found.")
        if "intent_routing" not in request.model_fields_set and self.cfg.lab.intent_routing_default:
            request = request.model_copy(update={"intent_routing": True})
        if "historical_tree_boost" not in request.model_fields_set:
            request = request.model_copy(
                update={"historical_tree_boost": self.cfg.lab.historical_tree_boost_default}
            )
        with model_usage_scope(self.usage, col.tenant_id, col.name):
            result = await routed_search(
                self.storage,
                self.retrieval_for_collection(col),
                col,
                request,
                self.cfg.engine.default_fusion_mode,
                change_routing=self.cfg.lab.tree_diff_change_routing,
                image_bytes=image_bytes,
            )
            if request.outline_rerank or (
                not image_bytes
                and "outline_rerank" not in request.model_fields_set
                and auto_outline(self.cfg.lab, request, result)
            ):
                from deltarag.engine.outline_rerank import rerank_outline

                started = time.perf_counter()
                result.outline_rerank = await rerank_outline(
                    self, col, request, result, visual=bool(image_bytes)
                )
                result.latency_ms = round(
                    result.latency_ms + (time.perf_counter() - started) * 1000, 2
                )
            return result

    @limit_searches
    async def search(
        self,
        *,
        collection_name: str,
        query: str,
        image_bytes: bytes | None = None,
        temporal_mode: SearchTemporalMode = "latest",
        latency_mode: SearchLatencyMode = "accurate",
        fusion_mode: FusionMode | None = None,
        tree_boost_enabled: bool = True,
        historical_tree_boost: bool | None = None,
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
        top_k: int = 5,
        lineage_ids: list[str] | None = None,
        frozen_now: datetime | None = None,
        structural_hop: bool = False,
        max_hop2_chunks: int = 4,
        metadata_filter: dict | None = None,
    ) -> SearchResponse:
        check_query(query)
        parsed_filter = parse_filter(metadata_filter)
        if parsed_filter is not None and (
            image_bytes is not None or temporal_mode == "timeline_diff" or structural_hop
        ):
            raise ValueError(
                "Metadata filters apply only to single-collection text search without structural hops."
            )
        fusion_mode = fusion_mode or self.cfg.engine.default_fusion_mode
        if historical_tree_boost is None:
            historical_tree_boost = self.cfg.lab.historical_tree_boost_default
        col = await self.storage.get_collection(collection_name)
        if not col:
            raise KeyError(f"Collection '{collection_name}' not found.")

        def with_warnings(response: SearchResponse) -> SearchResponse:
            if self.cfg.lab.historical_evidence_warnings and temporal_mode == "point_in_time" and not image_bytes:
                response.evidence_gaps = evidence_gaps(query, response.hits)
            return response

        if (
            parsed_filter is None
            and should_route(self.cfg.lab, query, lineage_ids, temporal_mode, latency_mode)
            and not image_bytes
            and frozen_now is None
            and not structural_hop
            and top_k <= 30
        ):
            routed = await self._search_via_route(
                col,
                query=query,
                temporal_mode=temporal_mode,
                latency_mode=latency_mode,
                fusion_mode=fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                historical_tree_boost=historical_tree_boost,
                at_time=at_time,
                at_tx_time=at_tx_time,
                top_k=top_k,
                lineage_ids=lineage_ids,
            )
            if routed is not None:
                return with_warnings(routed)
        engine = self.retrieval_for_collection(col)
        with model_usage_scope(self.usage, col.tenant_id, col.name):
            response = await engine.search(
                collection=col,
                query=query,
                image_bytes=image_bytes,
                temporal_mode=temporal_mode,
                latency_mode=latency_mode,
                fusion_mode=fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                historical_tree_boost=historical_tree_boost,
                at_time=at_time,
                at_tx_time=at_tx_time,
                top_k=top_k,
                lineage_ids=lineage_ids,
                frozen_now=frozen_now,
                structural_hop=structural_hop,
                max_hop2_chunks=max_hop2_chunks,
                metadata_filter=parsed_filter,
            )
        return with_warnings(response)

    async def _search_via_route(
        self, collection: CollectionInfo, *, lineage_ids: list[str] | None = None, **options: Any,
    ) -> SearchResponse | None:
        ids = None
        if lineage_ids:
            selectors = set(lineage_ids)
            documents = await self.list_documents(collection.name, include_deleted=True)
            ids = [
                d.lineage_id
                for d in documents
                if d.lineage_id in selectors or d.external_id in selectors
            ]
            if not ids or len(ids) > 100:
                return None
        route = await self.routed_search(
            collection_name=collection.name,
            request=RoutedSearchRequest(
                route_mode="auto" if self.cfg.lab.intent_routing_default else "blended",
                intent_routing=self.cfg.lab.intent_routing_default,
                lineage_ids=ids,
                **options,
            ),
        )
        return await materialize(self.storage, route, collection, options, self.cfg.lab)

    @limit_searches
    async def search_two_hop(
        self,
        *,
        collection_names: list[str],
        query: str,
        lineage_ids: list[str] | None = None,
        temporal_mode: SearchTemporalMode = "latest",
        latency_mode: SearchLatencyMode = "fast",
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
        budget: HopBudget | None = None,
        rewriter: BridgeRewriter | None = None,
        frozen_now: datetime | None = None,
    ) -> TwoHopResult:
        """Semantic two-hop over one frozen scope. The rewriter, if any, is caller-supplied."""
        check_query(query)
        locked = frozen_now or datetime.now(UTC)
        if temporal_mode != "point_in_time":
            await self.storage.activate_due_staged(locked)
        retriever = BudgetedTwoHopRetriever(
            self.search,
            latency_mode=latency_mode,
            rerank_enabled=self.retrieval.reranker.provider_name not in {"", "none"},
            rewriter=rewriter,
        )
        return await retriever.retrieve(
            collections=collection_names,
            query=query,
            lineage_ids=lineage_ids,
            temporal_mode=temporal_mode,
            at_time=at_time,
            at_tx_time=at_tx_time,
            budget=budget or HopBudget(),
            frozen_now=locked,
        )

    @limit_searches
    async def search_multi(
        self,
        *,
        collection_names: list[str],
        query: str,
        image_bytes: bytes | None = None,
        temporal_mode: SearchTemporalMode = "latest",
        latency_mode: SearchLatencyMode = "accurate",
        fusion_mode: FusionMode | None = None,
        tree_boost_enabled: bool = True,
        historical_tree_boost: bool | None = None,
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
        top_k: int = 5,
        lineage_ids: list[str] | None = None,
        health: SearchHealth | None = None,
    ) -> tuple[list[tuple[str, Any]], float, list[str]]:
        """Federated search across multiple collections, optionally filtered to specific lineage_ids.

        Pass ``health`` to receive the aggregated readiness report (status, channels,
        degradations) for the searched knowledge bases.
        """
        check_query(query)
        fusion_mode = fusion_mode or self.cfg.engine.default_fusion_mode
        if historical_tree_boost is None:
            historical_tree_boost = self.cfg.lab.historical_tree_boost_default
        all_cols = await self.list_collections()
        existing_map = {c.name: c for c in all_cols}
        if not collection_names or "*" in collection_names:
            targets = list(existing_map.keys())
        else:
            seen: set[str] = set()
            targets = []
            for name in collection_names:
                n = name.strip()
                if n in existing_map and n not in seen:
                    seen.add(n)
                    targets.append(n)
        if not targets:
            if health is not None:
                health.result_status = "empty"
                health.vector_readiness = "unknown"
                health.degradations = [
                    SearchDegradation(
                        code="index_empty",
                        severity="info",
                        detail="No knowledge base matched the requested scope.",
                    )
                ]
            return [], 0.0, []

        target_cols = [existing_map[col_name] for col_name in targets]
        lab = self.cfg.lab
        policy = (
            lab.exact_identifier_retrieval
            or lab.snapshot_citation_binding
            or lab.intent_routing_default
            or lab.adaptive_outline_rerank
            or lab.routed_retrieval_default
        )
        owner = target_cols[0] if len(target_cols) == 1 else None
        if policy and owner is None and lineage_ids and len(lineage_ids) == 1:
            owner = await unique_owner(self.storage, target_cols, lineage_ids[0].strip())
        if (
            policy
            and owner
            and temporal_mode != "timeline_diff"
            and not image_bytes
            and (lineage_ids or not lab.intent_routing_default)
        ):
            started = time.perf_counter()
            result = await self.search(
                collection_name=owner.name,
                query=query,
                temporal_mode=temporal_mode,
                latency_mode=latency_mode,
                fusion_mode=fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                historical_tree_boost=historical_tree_boost,
                at_time=at_time,
                at_tx_time=at_tx_time,
                top_k=top_k,
                lineage_ids=lineage_ids,
            )
            if health is not None:
                health.result_status = result.result_status
                health.channels = result.channels
                health.vector_readiness = result.vector_readiness
                health.degradations = result.degradations
                health.counts = result.chunk_counts
            return (
                [(owner.name, h) for h in result.hits],
                round((time.perf_counter() - started) * 1000, 2),
                targets,
            )
        frozen = datetime.now(UTC)

        async def refine(pairs, elapsed):
            if image_bytes or lineage_ids or not pairs:
                return pairs, elapsed, targets
            from deltarag.engine.runtime_policy import refine_federated

            started_at = time.perf_counter()
            pit = temporal_mode == "point_in_time"
            refined = await refine_federated(
                self,
                pairs,
                existing_map,
                query,
                temporal_mode,
                latency_mode,
                fusion_mode,
                (at_time or frozen) if pit else frozen,
                (at_tx_time or frozen) if pit else frozen,
            )
            return refined, round(elapsed + (time.perf_counter() - started_at) * 1000, 2), targets

        groups: dict[int, tuple[TemporalRetrievalEngine, list[CollectionInfo]]] = {}
        for col in target_cols:
            engine = self.retrieval_for_collection(col)
            entry = groups.setdefault(id(engine), (engine, []))
            entry[1].append(col)

        if len(groups) == 1:
            engine, group_cols = next(iter(groups.values()))
            merged_hits, elapsed_ms = await self._search_group(
                engine, group_cols,
                query=query,
                image_bytes=image_bytes,
                temporal_mode=temporal_mode,
                latency_mode=latency_mode,
                fusion_mode=fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                historical_tree_boost=historical_tree_boost,
                at_time=at_time,
                at_tx_time=at_tx_time,
                top_k=top_k,
                lineage_ids=lineage_ids,
                health=health,
            )
            return await refine(merged_hits, elapsed_ms)

        # Heterogeneous knowledge bases: each group embeds the query with its own model,
        # then results are fused by rank so scores from different vector spaces never mix.
        started = time.perf_counter()
        group_healths = [SearchHealth() for _ in groups]

        async def search_group(engine, group_cols, group_health):
            return await self._search_group(
                engine, group_cols,
                query=query,
                image_bytes=image_bytes,
                temporal_mode=temporal_mode,
                latency_mode=latency_mode,
                fusion_mode=fusion_mode,
                tree_boost_enabled=tree_boost_enabled,
                historical_tree_boost=historical_tree_boost,
                at_time=at_time,
                at_tx_time=at_tx_time,
                top_k=max(top_k, engine.rerank_candidates),
                lineage_ids=lineage_ids,
                health=group_health,
            )

        work = list(zip(groups.values(), group_healths, strict=True))
        results = []
        for offset in range(0, len(work), SCAN_WORKERS):
            results.extend(await asyncio.gather(
                *(search_group(engine, cols, group_health)
                  for (engine, cols), group_health in work[offset:offset + SCAN_WORKERS]),
                return_exceptions=True,
            ))

        fused: list[tuple[float, str, Any]] = []
        seen: set[str] = set()
        for result in results:
            if isinstance(result, BaseException):
                continue
            pairs, _ = result
            for rank, (col_name, hit) in enumerate(pairs, start=1):
                cid = hit.chunk.chunk_id
                if cid in seen:
                    continue
                seen.add(cid)
                fused.append((1.0 / (60.0 + rank), col_name, hit))
        fused.sort(key=lambda item: item[0], reverse=True)
        merged = [(col_name, hit) for _, col_name, hit in fused[:top_k]]
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if health is not None:
            self._merge_group_health(health, group_healths, len(merged))
        return await refine(merged, elapsed_ms)

    async def _search_group(
        self, engine: TemporalRetrievalEngine, collections: list[CollectionInfo], **options: Any
    ) -> tuple[list[tuple[str, Any]], float]:
        first = collections[0]
        with model_usage_scope(self.usage, first.tenant_id, first.name if len(collections) == 1 else ""):
            return await engine.search_multi(collections=collections, **options)

    @staticmethod
    def _merge_group_health(
        health: SearchHealth, groups: list[SearchHealth], hit_count: int
    ) -> None:
        """Combine per-embedding-model health reports without mixing their vector spaces."""
        counts: dict[str, int] = {}
        channels = SearchChannelReport()
        degradations: list[SearchDegradation] = []
        seen: set[tuple[str, str]] = set()
        for group in groups:
            for key, value in group.counts.items():
                counts[key] = counts.get(key, 0) + int(value)
            channels.dense_text += group.channels.dense_text
            channels.dense_visual += group.channels.dense_visual
            channels.lexical += group.channels.lexical
            channels.tree += group.channels.tree
            for note in group.degradations:
                key_pair = (note.code, note.detail)
                if key_pair in seen:
                    continue
                seen.add(key_pair)
                degradations.append(note)
        ready_chunks = counts.get("ready_text", 0) + counts.get("ready_visual_region", 0)
        total_chunks = sum(counts.values())
        health.result_status = classify_result_status(
            hit_count=hit_count,
            ready_chunks=ready_chunks,
            total_chunks=total_chunks,
            degradations=degradations,
        )
        readiness = {group.vector_readiness for group in groups} - {"unknown"}
        if not readiness:
            health.vector_readiness = "unknown"
        elif len(readiness) == 1:
            health.vector_readiness = readiness.pop()  # type: ignore[assignment]
        elif "partial_pending" in readiness or "mixed" in readiness:
            health.vector_readiness = "mixed"
        else:
            health.vector_readiness = "failed_chunks"
        health.channels = channels
        health.degradations = degradations
        health.counts = counts

    # --- Maintenance, Demo Seed & Health ---

    async def seed_demo(
        self, collection_name: str = "default", dataset: str = "saas_sla"
    ) -> list[DiffReceipt]:
        await self.ensure_collection(collection_name, description="DeltaRAG Interactive Demo")
        return await seed_demo_documents(self, collection_name, dataset=dataset)

    async def compact_collection(self, collection_name: str) -> dict[str, Any]:
        col = await self.storage.get_collection(collection_name)
        if not col:
            raise KeyError(f"Collection '{collection_name}' not found.")
        return await self.storage.compact_index(col.collection_id)

    def infrastructure_status(self) -> list[dict[str, Any]]:
        endpoint = self.cfg.parser.mineru_base_url if self.cfg.parser.backend == "mineru" else ""
        if os.getenv("DELTARAG_MINERU_URL", "").strip():
            endpoint = self.cfg.parser.mineru_base_url
        return inspect_infrastructure_readiness(
            self.cfg.storage,
            parser_backend=self.cfg.parser.backend,
            mineru_endpoint=endpoint,
            demo_enabled=self.cfg.demo.enabled,
            demo_workspace=self.cfg.demo.workspace_name,
        )

    async def _refresh_cas_stats(self) -> None:
        try:
            self._cas_stats = await asyncio.to_thread(self.cas.stats)
        except OSError:
            # A concurrent deletion can invalidate a directory entry mid-scan.
            logger.warning("Cannot refresh CAS statistics; keeping last sample", exc_info=True)

    async def _sample_cas_stats(self) -> None:
        while True:
            await self._refresh_cas_stats()
            await asyncio.sleep(300)

    async def _probe_embedding(self) -> tuple[bool, float, str]:
        async with self._probe_lock:
            cached = self._last_probe
            embedder = self.embedder
            if cached and cached[1] is embedder and time.monotonic() - cached[0] < 10:
                return cached[2]
            result = await ping_embedder(embedder)
            self._last_probe = time.monotonic(), embedder, result
            return result

    async def health(self, probe_embedder: bool = False) -> SystemHealth:
        providers = inspect_providers_config(self.cfg, self.provider_keys)
        if probe_embedder:
            ok, ms, detail = await self._probe_embedding()
            for p in providers:
                if p.role == "embedding":
                    p.latency_ms = ms
                    p.status = "ready" if ok else "error"
                    p.detail = detail
        blob_count, blob_bytes = self._cas_stats
        rls_warning = getattr(self.storage, "rls_warning", "")
        rls_status = (
            {"rls_enforced": getattr(self.storage, "rls_enforced", False), "rls_warning": rls_warning}
            if self.cfg.storage.postgres_rls_enabled and self.storage.backend_name == "postgres"
            else {}
        )
        return SystemHealth(
            status="degraded" if rls_warning else "ok",
            version=__version__,
            storage_backend=self.storage.backend_name,
            parser_backend=health_parser_backend(self.parser.name),
            docling_available=is_docling_available(),
            embedding_dim=self.embedder.dimensions,
            cas_blob_count=blob_count,
            cas_total_bytes=blob_bytes,
            demo_mode=self.cfg.demo.enabled,
            providers=providers,
            extra={
                "object_store_backend": self.cas.backend_name,
                "vector_backend": self.cfg.storage.vector_backend,
                "cache_backend": self.event_bus.backend_name,
                **rls_status,
            },
        )
