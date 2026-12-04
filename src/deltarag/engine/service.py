from __future__ import annotations

import contextlib
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from deltarag import __version__
from deltarag.config import (
    DeltaRAGConfig,
    EmbeddingModelConfig,
    RerankerModelConfig,
    load_config,
)
from deltarag.engine.demo_seed import seed_demo_documents
from deltarag.engine.diff_engine import DeltaDiffEngine
from deltarag.engine.retrieval import TemporalRetrievalEngine
from deltarag.engine.tree_diff import diff_toc_trees, diff_version_chunks_by_anchor
from deltarag.models import (
    ChunkRecord,
    CollectionCompatibilityWarning,
    CollectionInfo,
    DeleteReceipt,
    DiffReceipt,
    DocLineage,
    DocVersion,
    EngineDefaultsView,
    FusionMode,
    ParserSettingsView,
    ProviderRoleSettingsView,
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
)
from deltarag.parsers.base import ParseResult
from deltarag.parsers.factory import create_parser, is_docling_available
from deltarag.providers.base import ModalInput
from deltarag.providers.factory import (
    create_embedder,
    create_reranker,
    inspect_providers_config,
    ping_embedder,
)
from deltarag.security import SecretBox, mask_secret, validate_provider_base_url
from deltarag.storage.cas import LocalCAS
from deltarag.storage.factory import create_storage

RUNTIME_SETTINGS_KEY = "runtime_config"
_VALID_EMBED_PROVIDERS = {"dashscope", "vllm", "openai_compat", "mock"}
_VALID_RERANK_PROVIDERS = {"dashscope", "vllm", "openai_compat", "none", "mock"}
_VALID_LLM_PROVIDERS = {"openai_compat", "vllm", "none"}


class DeltaRAGService:
    """High-level v0.2 application facade shared identically by FastAPI REST and MCP Server."""

    def __init__(self, cfg: DeltaRAGConfig | None = None) -> None:
        self.cfg = cfg or load_config()
        self.storage = create_storage(self.cfg.storage)
        self.cas = LocalCAS(self.cfg.storage.cas_dir)
        self.secret_box = SecretBox(key_path=self._resolve_master_key_path())
        self.parser = create_parser(self.cfg.parser)
        self.embedder = create_embedder(self.cfg.models.embedding)
        self.reranker = create_reranker(self.cfg.models.reranker)
        self.diff_engine = DeltaDiffEngine(
            storage=self.storage,
            cas=self.cas,
            parser=self.parser,
            embedder=self.embedder,
            churn_threshold=self.cfg.storage.churn_reindex_threshold,
        )
        self.retrieval = TemporalRetrievalEngine(
            storage=self.storage,
            cas=self.cas,
            embedder=self.embedder,
            reranker=self.reranker,
            rerank_candidates=self.cfg.models.reranker.top_n_candidates,
        )
        self._settings_updated_at: datetime | None = None
        self._initialized = False

    def _resolve_master_key_path(self) -> Path:
        if self.cfg.storage.backend == "sqlite":
            return Path(self.cfg.storage.sqlite_path).parent / ".master.key"
        return Path(self.cfg.storage.cas_dir).parent / ".master.key"

    async def start(self) -> None:
        if not self._initialized:
            await self.storage.init()
            await self._load_persisted_settings()
            await self.ensure_collection("default", description="Default DeltaRAG workspace")
            self._initialized = True

    async def stop(self) -> None:
        # Cancel any lingering background async embedding tasks cleanly
        for t in list(self.diff_engine._bg_tasks):
            t.cancel()
        await self.embedder.close()
        await self.reranker.close()
        await self.storage.close()
        self._initialized = False

    async def _rebuild_runtime_components(self) -> None:
        old_embedder = self.embedder
        old_reranker = self.reranker
        old_bg_tasks = list(self.diff_engine._bg_tasks)

        self.cfg.storage.default_embedding_dim = self.cfg.models.embedding.dimensions
        self.parser = create_parser(self.cfg.parser)
        self.embedder = create_embedder(self.cfg.models.embedding)
        self.reranker = create_reranker(self.cfg.models.reranker)
        self.diff_engine = DeltaDiffEngine(
            storage=self.storage,
            cas=self.cas,
            parser=self.parser,
            embedder=self.embedder,
            churn_threshold=self.cfg.storage.churn_reindex_threshold,
        )
        self.retrieval = TemporalRetrievalEngine(
            storage=self.storage,
            cas=self.cas,
            embedder=self.embedder,
            reranker=self.reranker,
            rerank_candidates=self.cfg.models.reranker.top_n_candidates,
        )
        for task in old_bg_tasks:
            task.cancel()
        with contextlib.suppress(Exception):
            await old_embedder.close()
        with contextlib.suppress(Exception):
            await old_reranker.close()

    async def _load_persisted_settings(self) -> None:
        row = await self.storage.get_setting(RUNTIME_SETTINGS_KEY)
        if not row:
            return
        data, updated_at = row
        self._settings_updated_at = updated_at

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
            if llm_data.get("base_url"):
                self.cfg.models.llm.base_url = str(llm_data["base_url"])
            if llm_data.get("timeout_seconds") is not None:
                self.cfg.models.llm.timeout_seconds = float(llm_data["timeout_seconds"])
            enc_key = llm_data.get("api_key_enc")
            self.cfg.models.llm.api_key = self.secret_box.decrypt(enc_key) or None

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
            env_val = os.getenv(m.api_key_env, "").strip()
            ui_val = (m.api_key or "").strip()
            source = "ui" if ui_val else ("env" if env_val else "none")
            resolved = ui_val or env_val
            return ProviderRoleSettingsView(
                provider=m.provider,
                model=m.model,
                base_url=m.base_url,
                dimensions=m.dimensions,
                supports_vision=m.supports_vision,
                batch_size=m.batch_size,
                timeout_seconds=m.timeout_seconds,
                api_key_env=m.api_key_env,
                has_api_key=bool(resolved),
                api_key_masked=mask_secret(resolved),
                api_key_source=source,
            )
        if role == "reranker":
            m = self.cfg.models.reranker
            env_val = os.getenv(m.api_key_env, "").strip()
            ui_val = (m.api_key or "").strip()
            source = "ui" if ui_val else ("env" if env_val else "none")
            resolved = ui_val or env_val
            return ProviderRoleSettingsView(
                provider=m.provider,
                model=m.model,
                base_url=m.base_url,
                supports_vision=m.supports_vision,
                top_n_candidates=m.top_n_candidates,
                timeout_seconds=m.timeout_seconds,
                api_key_env=m.api_key_env,
                has_api_key=bool(resolved),
                api_key_masked=mask_secret(resolved),
                api_key_source=source,
            )
        m = self.cfg.models.llm
        env_val = os.getenv(m.api_key_env, "").strip()
        ui_val = (m.api_key or "").strip()
        source = "ui" if ui_val else ("env" if env_val else "none")
        resolved = ui_val or env_val
        return ProviderRoleSettingsView(
            provider=m.provider,
            model=m.model,
            base_url=m.base_url,
            supports_vision=False,
            timeout_seconds=m.timeout_seconds,
            api_key_env=m.api_key_env,
            has_api_key=bool(resolved),
            api_key_masked=mask_secret(resolved),
            api_key_source=source,
        )

    async def _compute_collection_warnings(self) -> list[CollectionCompatibilityWarning]:
        cols = await self.storage.list_collections()
        emb = self.cfg.models.embedding
        warnings: list[CollectionCompatibilityWarning] = []
        for c in cols:
            total_chunks = c.active_chunks + c.staged_chunks + c.history_chunks
            if total_chunks == 0:
                continue
            if (
                c.embed_provider != emb.provider
                or c.embed_model != emb.model
                or c.embedding_dim != emb.dimensions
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

    async def get_masked_settings(self) -> SystemSettingsResponse:
        warnings = await self._compute_collection_warnings()
        return SystemSettingsResponse(
            embedding=self._mask_role_view("embedding"),
            reranker=self._mask_role_view("reranker"),
            llm=self._mask_role_view("llm"),
            parser=ParserSettingsView(
                backend=self.cfg.parser.backend,
                enable_page_skip=self.cfg.parser.enable_page_skip,
                render_dpi=self.cfg.parser.render_dpi,
                min_text_chunk_chars=self.cfg.parser.min_text_chunk_chars,
                max_text_chunk_chars=self.cfg.parser.max_text_chunk_chars,
            ),
            engine=EngineDefaultsView(
                default_fusion_mode=self.cfg.engine.default_fusion_mode,
                default_tree_boost=self.cfg.engine.default_tree_boost,
                default_async_embed=self.cfg.engine.default_async_embed,
            ),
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

    async def update_settings(
        self, req: SystemSettingsUpdateRequest
    ) -> SystemSettingsResponse:
        allow_local = self.cfg.server.allow_local_provider_urls
        existing_row = await self.storage.get_setting(RUNTIME_SETTINGS_KEY)
        stored: dict[str, Any] = dict(existing_row[0]) if existing_row else {}

        if req.embedding is not None:
            upd = req.embedding
            if upd.provider not in _VALID_EMBED_PROVIDERS:
                raise ValueError(f"Unsupported embedding provider: {upd.provider}")
            base_url = upd.base_url.strip()
            if upd.provider != "mock":
                base_url = validate_provider_base_url(base_url, allow_local=allow_local)

            prev_enc = (stored.get("embedding") or {}).get("api_key_enc", "")
            if upd.clear_api_key:
                new_enc = ""
                live_key: str | None = None
            elif upd.api_key is not None and upd.api_key.strip():
                live_key = upd.api_key.strip()
                new_enc = self.secret_box.encrypt(live_key)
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
            if upd.batch_size is not None:
                self.cfg.models.embedding.batch_size = upd.batch_size
            if upd.timeout_seconds is not None:
                self.cfg.models.embedding.timeout_seconds = upd.timeout_seconds
            self.cfg.models.embedding.api_key = live_key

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
            if upd.provider not in {"mock", "none"}:
                base_url = validate_provider_base_url(base_url, allow_local=allow_local)

            prev_enc = (stored.get("reranker") or {}).get("api_key_enc", "")
            if upd.clear_api_key:
                new_enc = ""
                live_key = None
            elif upd.api_key is not None and upd.api_key.strip():
                live_key = upd.api_key.strip()
                new_enc = self.secret_box.encrypt(live_key)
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
            if upd.clear_api_key:
                new_enc = ""
                live_key = None
            elif upd.api_key is not None and upd.api_key.strip():
                live_key = upd.api_key.strip()
                new_enc = self.secret_box.encrypt(live_key)
            else:
                new_enc = prev_enc
                live_key = self.secret_box.decrypt(prev_enc) or self.cfg.models.llm.api_key

            self.cfg.models.llm.provider = upd.provider  # type: ignore[assignment]
            self.cfg.models.llm.model = upd.model.strip()
            self.cfg.models.llm.base_url = base_url
            if upd.timeout_seconds is not None:
                self.cfg.models.llm.timeout_seconds = upd.timeout_seconds
            self.cfg.models.llm.api_key = live_key

            stored["llm"] = {
                "provider": self.cfg.models.llm.provider,
                "model": self.cfg.models.llm.model,
                "base_url": self.cfg.models.llm.base_url,
                "timeout_seconds": self.cfg.models.llm.timeout_seconds,
                "api_key_enc": new_enc,
            }

        if req.parser is not None:
            self.cfg.parser.backend = req.parser.backend
            self.cfg.parser.enable_page_skip = req.parser.enable_page_skip
            self.cfg.parser.render_dpi = max(72, min(400, req.parser.render_dpi))
            self.cfg.parser.min_text_chunk_chars = max(20, req.parser.min_text_chunk_chars)
            self.cfg.parser.max_text_chunk_chars = max(
                self.cfg.parser.min_text_chunk_chars + 100, req.parser.max_text_chunk_chars
            )
            stored["parser"] = self.cfg.parser.model_dump()

        if req.engine is not None:
            self.cfg.engine.default_fusion_mode = req.engine.default_fusion_mode
            self.cfg.engine.default_tree_boost = req.engine.default_tree_boost
            self.cfg.engine.default_async_embed = req.engine.default_async_embed
            stored["engine"] = self.cfg.engine.model_dump()

        self._settings_updated_at = await self.storage.put_setting(RUNTIME_SETTINGS_KEY, stored)
        await self._rebuild_runtime_components()

        # Auto-align completely empty collections (like fresh 'default') to the new embedding spec
        cols = await self.storage.list_collections()
        for c in cols:
            if c.active_chunks == 0 and c.staged_chunks == 0 and c.history_chunks == 0:
                await self.storage.update_collection_embed_spec(
                    c.collection_id,
                    embed_provider=self.embedder.provider_name,
                    embed_model=self.embedder.model_name,
                    embedding_dim=self.embedder.dimensions,
                )

        return await self.get_masked_settings()

    async def test_provider_connection(
        self, req: TestConnectionRequest
    ) -> TestConnectionResponse:
        allow_local = self.cfg.server.allow_local_provider_urls
        base_url = req.base_url.strip()
        if req.provider not in {"mock", "none"}:
            base_url = validate_provider_base_url(base_url, allow_local=allow_local)

        t0 = time.perf_counter()

        def _format_exc(exc: Exception) -> str:
            if isinstance(exc, httpx.HTTPStatusError):
                snippet = exc.response.text[:220].strip()
                return f"HTTP {exc.response.status_code}: {snippet or exc.response.reason_phrase}"
            return str(exc)

        def _resolve_test_key(saved_provider: str, saved_base_url: str, saved_key: str) -> str:
            if req.api_key and req.api_key.strip():
                return req.api_key.strip()
            # Prevent credential exfiltration: only reuse stored key if provider & base_url match saved config
            if req.provider == saved_provider and base_url == saved_base_url.rstrip("/"):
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
                api_key_env=self.cfg.models.embedding.api_key_env,
                dimensions=req.dimensions,
                supports_vision=req.supports_vision,
                timeout_seconds=req.timeout_seconds,
            )
            embedder = create_embedder(tmp_cfg)
            try:
                vec = await embedder.embed_query(ModalInput(text="DeltaRAG connection verification"))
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
                api_key_env=self.cfg.models.reranker.api_key_env,
                supports_vision=req.supports_vision,
                timeout_seconds=req.timeout_seconds,
            )
            reranker = create_reranker(tmp_cfg)
            try:
                ranked = await reranker.rerank(
                    ModalInput(text="DeltaRAG incremental RAG"),
                    [
                        ModalInput(text="DeltaRAG uses BLAKE3 chunk diffing and bi-temporal isolation."),
                        ModalInput(text="Today's weather forecast is sunny with light breeze."),
                    ],
                    top_n=2,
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

        # role == "llm"
        if req.provider not in _VALID_LLM_PROVIDERS:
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
        if effective_key:
            headers["Authorization"] = f"Bearer {effective_key}"
        endpoint_url = (
            base_url
            if base_url.endswith("/chat/completions")
            else (
                f"{base_url}/chat/completions"
                if base_url.endswith("/v1")
                else f"{base_url}/v1/chat/completions"
            )
        )
        async with httpx.AsyncClient(timeout=req.timeout_seconds) as client:
            try:
                resp = await client.post(
                    endpoint_url,
                    headers=headers,
                    json={
                        "model": req.model.strip(),
                        "messages": [{"role": "user", "content": "Reply with OK"}],
                        "max_tokens": 4,
                    },
                )
                resp.raise_for_status()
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

    # --- Collections ---

    async def ensure_collection(self, name: str, description: str = "") -> CollectionInfo:
        existing = await self.storage.get_collection(name)
        if existing:
            return existing
        return await self.storage.create_collection(
            name=name,
            embed_provider=self.embedder.provider_name,
            embed_model=self.embedder.model_name,
            embedding_dim=self.embedder.dimensions,
            description=description,
        )

    async def list_collections(self) -> list[CollectionInfo]:
        return await self.storage.list_collections()

    async def get_collection(self, name: str) -> CollectionInfo | None:
        return await self.storage.get_collection(name)

    async def delete_collection(self, name: str) -> int:
        zero_blobs = await self.storage.delete_collection(name)
        purged = 0
        for uri in zero_blobs:
            if self.cas.delete_blob(uri):
                purged += 1
        return purged

    # --- Ingestion, Bi-Temporal Staging & Deletion ---

    async def upsert_file(
        self,
        *,
        collection_name: str,
        external_id: str,
        file_path: str | Path,
        title: str | None = None,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        async_embed: bool = False,
    ) -> DiffReceipt:
        col = await self.ensure_collection(collection_name)
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")
        return await self.diff_engine.upsert(
            collection=col,
            external_id=external_id,
            title=title or path.stem,
            file_path=path,
            valid_from=valid_from,
            valid_to=valid_to,
            async_embed=async_embed,
        )

    async def upsert_text(
        self,
        *,
        collection_name: str,
        external_id: str,
        text_content: str,
        title: str | None = None,
        source_format: str = "md",
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        async_embed: bool = False,
    ) -> DiffReceipt:
        col = await self.ensure_collection(collection_name)
        return await self.diff_engine.upsert(
            collection=col,
            external_id=external_id,
            title=title or external_id,
            text_content=text_content,
            source_format=source_format,
            valid_from=valid_from,
            valid_to=valid_to,
            async_embed=async_embed,
        )

    async def upsert_parsed(
        self,
        *,
        collection_name: str,
        external_id: str,
        title: str,
        parsed: ParseResult,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        async_embed: bool = False,
    ) -> DiffReceipt:
        col = await self.ensure_collection(collection_name)
        return await self.diff_engine.upsert(
            collection=col,
            external_id=external_id,
            title=title,
            parsed_override=parsed,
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
        return await self.diff_engine.delete(
            collection=col, external_id=external_id, hard_delete=hard_delete
        )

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

    async def list_versions(self, lineage_id: str) -> list[DocVersion]:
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
            lineage = await self.storage.get_lineage(lineage_id)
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

        toc_diff = diff_toc_trees(doc_va.toc_tree, doc_vb.toc_tree)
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
        anchor_changes, counts = diff_version_chunks_by_anchor(chunks_a, chunks_b, edges_b)

        return VersionCompareResult(
            collection=collection_name,
            lineage_id=lineage.lineage_id,
            external_id=lineage.external_id,
            title=lineage.title,
            version_a=va,
            version_b=vb,
            toc_diff=toc_diff,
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
    ) -> dict[str, Any]:
        lineage = (
            await self.storage.get_lineage(lineage_id)
            if lineage_id
            else await self.get_document_by_external_id(collection_name, external_id or "")
        )
        if not lineage:
            raise KeyError("Document lineage not found.")

        if version is not None:
            ver_num = version
        else:
            active_ver = await self.storage.get_active_version_for_lineage(lineage.lineage_id)
            ver_num = active_ver if active_ver is not None else lineage.current_version
        doc_ver = await self.storage.get_version(lineage.lineage_id, ver_num)
        toc: list[TocNode] = doc_ver.toc_tree if doc_ver else lineage.active_toc
        chunks = await self.storage.get_section_chunks(
            lineage.lineage_id, ver_num, section_path_prefix=section_path
        )
        return {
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

    async def search(
        self,
        *,
        collection_name: str,
        query: str,
        image_bytes: bytes | None = None,
        temporal_mode: SearchTemporalMode = "latest",
        latency_mode: SearchLatencyMode = "accurate",
        fusion_mode: FusionMode = "rrf",
        tree_boost_enabled: bool = True,
        at_time: datetime | None = None,
        at_tx_time: datetime | None = None,
        top_k: int = 5,
    ) -> SearchResponse:
        col = await self.storage.get_collection(collection_name)
        if not col:
            raise KeyError(f"Collection '{collection_name}' not found.")
        return await self.retrieval.search(
            collection=col,
            query=query,
            image_bytes=image_bytes,
            temporal_mode=temporal_mode,
            latency_mode=latency_mode,
            fusion_mode=fusion_mode,
            tree_boost_enabled=tree_boost_enabled,
            at_time=at_time,
            at_tx_time=at_tx_time,
            top_k=top_k,
        )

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

    async def health(self, probe_embedder: bool = False) -> SystemHealth:
        providers = inspect_providers_config(self.cfg)
        if probe_embedder:
            ok, ms, detail = await ping_embedder(self.embedder)
            for p in providers:
                if p.role == "embedding":
                    p.latency_ms = ms
                    p.status = "ready" if ok else "error"
                    p.detail = detail
        blob_count, blob_bytes = self.cas.stats()
        return SystemHealth(
            status="ok",
            version=__version__,
            storage_backend=self.storage.backend_name,
            parser_backend=self.parser.name,
            docling_available=is_docling_available(),
            embedding_dim=self.embedder.dimensions,
            cas_blob_count=blob_count,
            cas_total_bytes=blob_bytes,
            providers=providers,
        )
