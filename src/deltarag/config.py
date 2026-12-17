from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from deltarag.dashscope_endpoints import dashscope_key_env

JINA_BASE_URL = "https://api.jina.ai/v1"
MINERU_CLOUD_BASE_URL = "https://mineru.net/api/v4"
DEFAULT_RERANK_CANDIDATES = 8
DEFAULT_QDRANT_DELETED_THRESHOLD = 0.1
DEFAULT_QDRANT_VACUUM_MIN_VECTOR_NUMBER = 256


def validate_postgres_rls_role(role: str) -> str:
    if role and not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,62}", role):
        raise ValueError("PostgreSQL RLS role must be a SQL identifier of at most 63 bytes.")
    return role


class StorageConfig(BaseModel):
    backend: Literal["postgres", "sqlite"] = "sqlite"
    postgres_dsn: str = "postgresql://deltarag:deltarag@localhost:5432/deltarag"
    postgres_rls_enabled: bool = False
    postgres_rls_role: str = ""
    sqlite_path: str = "./data/deltarag.db"
    cas_dir: str = "./data/blobs"
    default_embedding_dim: int = 1024
    churn_reindex_threshold: float = Field(default=0.25, gt=0, le=1)
    reindex_cooldown_seconds: int = Field(default=3600,ge=60)
    pdf_parse_ms: float = Field(default=20,gt=0)
    pdf_lookup_ms: float = Field(default=0.5,ge=0)
    pdf_move_ms: float = Field(default=2,ge=0)

    # Pluggable Object Store (Local CAS vs RustFS / S3-compatible)
    object_store_backend: Literal["local", "rustfs_s3"] = "local"
    s3_endpoint_url: str = "http://127.0.0.1:9000"
    s3_bucket: str = "deltarag-blobs"
    s3_region: str = "us-east-1"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_access_key_env: str = "RUSTFS_ACCESS_KEY"
    s3_secret_key_env: str = "RUSTFS_SECRET_KEY"

    # Pluggable Vector Store (Embedded SQLite/pgvector vs external Qdrant)
    vector_backend: Literal["embedded", "pgvector", "qdrant"] = "embedded"
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: str | None = None
    qdrant_api_key_env: str = "QDRANT_API_KEY"
    qdrant_collection_prefix: str = "deltarag_"
    qdrant_deleted_threshold: float = Field(DEFAULT_QDRANT_DELETED_THRESHOLD, gt=0, le=1)
    qdrant_vacuum_min_vector_number: int = Field(DEFAULT_QDRANT_VACUUM_MIN_VECTOR_NUMBER, ge=1)

    # Pluggable Cache & Stream Event Bus (In-Memory vs Redis)
    cache_backend: Literal["memory", "redis"] = "memory"
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_prefix: str = "deltarag:"

    @field_validator("postgres_rls_role")
    @classmethod
    def _validate_rls_role(cls, value: str) -> str:
        return validate_postgres_rls_role(value)

    def resolved_s3_access_key(self) -> str:
        return self.s3_access_key or os.getenv(self.s3_access_key_env, "")

    def resolved_s3_secret_key(self) -> str:
        return self.s3_secret_key or os.getenv(self.s3_secret_key_env, "")

    def resolved_qdrant_api_key(self) -> str:
        return self.qdrant_api_key or os.getenv(self.qdrant_api_key_env, "")


class AuthConfig(BaseModel):
    enabled: bool = True
    allow_open_signup: bool = True
    default_signup_role: Literal["member", "viewer", "pending"] = "member"
    session_ttl_hours: int = 168  # 7 days


def normalize_mineru_base_url(value: str) -> str:
    """Keep a MinerU service address as an http(s) origin plus path, without secrets."""
    raw = (value or "").strip()
    if not raw:
        return MINERU_CLOUD_BASE_URL
    parsed = urlsplit(raw)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError("MinerU base URL must be an http(s) URL without credentials.")
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


class ParserConfig(BaseModel):
    backend: Literal["docling", "mineru"] = "docling"
    mineru_base_url: str = MINERU_CLOUD_BASE_URL
    # Filled from Studio or the environment. Excluded so YAML and settings dumps stay free of the secret.
    mineru_api_key: str = Field(default="", exclude=True)
    enable_page_skip: bool = True
    render_dpi: int = 150
    min_text_chunk_chars: int = 60
    max_text_chunk_chars: int = 1400
    # Accepted from legacy configs. PDF OCR is controlled by the page-scoped fallback.
    docling_do_ocr: bool | None = None
    docling_do_table_structure: bool | None = None
    docling_generate_picture_images: bool = True
    docling_generate_table_images: bool = True
    # off: never OCR. scanned_only: region OCR for pages with no reliable text layer.
    ocr_fallback: Literal["off", "scanned_only"] = "scanned_only"
    ocr_provider: Literal["auto", "rapidocr", "docling", "trocr", "none"] = "auto"
    ocr_confidence_threshold: float = 0.55
    ocr_cache_dir: str = ""


def jina_vision_capable(role: str, model: str) -> bool:
    return model.rsplit("/", 1)[-1].lower() == {"embedding": "jina-embeddings-v4", "reranker": "jina-reranker-m0"}.get(role)


def model_key_env(provider: str, base_url: str, configured: str) -> str:
    if provider != "jina":
        return "" if configured == "JINA_API_KEY" else dashscope_key_env(base_url, configured)
    if configured not in {"DASHSCOPE_API_KEY", "JINA_API_KEY"}:
        return configured
    endpoint = urlsplit(base_url or JINA_BASE_URL)
    if endpoint.scheme == "https" and endpoint.netloc == "api.jina.ai":
        return "JINA_API_KEY"
    return ""


def _jina_defaults(data: Any, role: str) -> Any:
    if not isinstance(data, dict) or data.get("provider") != "jina":
        return data
    model = data.get("model") or {
        "embedding": "jina-embeddings-v4", "reranker": "jina-reranker-m0",
    }.get(role, "")
    return {
        **data, "model": model, "base_url": data.get("base_url") or JINA_BASE_URL,
        "supports_vision": jina_vision_capable(role, model),
    }


class EmbeddingModelConfig(BaseModel):
    provider: Literal["dashscope", "vllm", "ollama", "openai_compat", "jina", "mock"] = "mock"
    model: str = "qwen3-vl-embedding"
    base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    api_key: str | None = None
    api_key_env: str = "DASHSCOPE_API_KEY"
    dimensions: int = 1024
    supports_vision: bool = True
    batch_size: int = 8
    timeout_seconds: float = 60.0

    @model_validator(mode="before")
    @classmethod
    def _apply_jina_defaults(cls, data: Any) -> Any:
        return _jina_defaults(data, "embedding")

    def key_env_name(self) -> str:
        return model_key_env(self.provider, self.base_url, self.api_key_env)

    def resolved_api_key(self) -> str:
        return self.api_key or os.getenv(self.key_env_name(), "")


class RerankerModelConfig(BaseModel):
    provider: Literal["dashscope", "vllm", "openai_compat", "jina", "none", "mock"] = "mock"
    model: str = "qwen3-vl-rerank"
    base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    api_key: str | None = None
    api_key_env: str = "DASHSCOPE_API_KEY"
    supports_vision: bool = True
    top_n_candidates: int = DEFAULT_RERANK_CANDIDATES
    timeout_seconds: float = 60.0

    @model_validator(mode="before")
    @classmethod
    def _apply_jina_defaults(cls, data: Any) -> Any:
        return _jina_defaults(data, "reranker")

    def key_env_name(self) -> str:
        return model_key_env(self.provider, self.base_url, self.api_key_env)

    def resolved_api_key(self) -> str:
        return self.api_key or os.getenv(self.key_env_name(), "")


ModelPurpose = Literal["title", "follow_ups", "writing"]


class PurposeModelConfig(BaseModel):
    enabled: bool = True
    model: str = Field(default="", max_length=250)


class LLMModelConfig(BaseModel):
    provider: Literal["openai_compat", "vllm", "ollama", "deepseek", "none"] = "openai_compat"
    model: str = "qwen3.5-plus"
    default_model: str = ""
    purposes: dict[ModelPurpose, PurposeModelConfig] = Field(default_factory=dict)
    inherit_env: bool = True
    public_endpoint_only: bool = False
    extra_models: list[str] = Field(default_factory=list)
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key: str | None = None
    api_key_env: str = "DASHSCOPE_API_KEY"
    timeout_seconds: float = 60.0

    def key_env_name(self) -> str:
        return (
            "DEEPSEEK_API_KEY" if self.provider == "deepseek"
            else dashscope_key_env(self.base_url, self.api_key_env)
        )

    def resolved_api_key(self) -> str:
        return self.api_key or (os.getenv(self.key_env_name(), "") if self.inherit_env else "")

    def resolved_default_model(self) -> str:
        return (self.default_model or "").strip() or self.model


ModelRole = Literal["embedding", "reranker", "llm"]


class ModelProfileConfig(BaseModel):
    """A user-defined model entry, independent of the globally active role preset.

    A profile lets one deployment keep several embedding / rerank / chat models from
    different vendors side by side. Knowledge bases bind to embedding and rerank
    profiles, while chat turns may pick any ``llm`` profile by model name.
    """

    id: str = ""
    label: str = ""
    role: ModelRole = "llm"
    provider: str = "openai_compat"
    model: str = ""
    base_url: str = ""
    api_key: str | None = None
    api_key_env: str = "DASHSCOPE_API_KEY"
    dimensions: int = 1024
    supports_vision: bool = False
    supports_thinking: bool = False
    context_window: int | None = None
    batch_size: int = 8
    top_n_candidates: int = DEFAULT_RERANK_CANDIDATES
    timeout_seconds: float = 60.0
    source: str = "manual"

    @model_validator(mode="before")
    @classmethod
    def _apply_jina_defaults(cls, data: Any) -> Any:
        return _jina_defaults(data, data.get("role", "llm") if isinstance(data, dict) else "llm")

    def key_env_name(self) -> str:
        return model_key_env(self.provider, self.base_url, self.api_key_env)

    def resolved_api_key(self) -> str:
        return self.api_key or os.getenv(self.key_env_name(), "")

    def display_label(self) -> str:
        return self.label.strip() or f"{self.model} · {self.provider}"


WebSearchProvider = Literal["none", "tavily", "exa", "exa_free", "deepseek"]
WebFetchProvider = Literal["none", "builtin", "exa", "firecrawl", "deepseek", "jina"]

WEB_SEARCH_URLS = {
    "tavily": "https://api.tavily.com",
    "exa": "https://api.exa.ai",
    "exa_free": "https://mcp.exa.ai/mcp",
    "deepseek": "https://api.deepseek.com",
}


class WebSearchConfig(BaseModel):
    provider: WebSearchProvider = "exa_free"
    base_url: str = ""
    api_key: str | None = None
    api_key_env: str = "TAVILY_API_KEY"
    max_results: int = 5
    search_depth: Literal["basic", "advanced"] = "basic"
    timeout_seconds: float = 20.0

    def resolved_base_url(self) -> str:
        if self.provider == "exa_free":
            return WEB_SEARCH_URLS["exa_free"]
        return self.base_url or WEB_SEARCH_URLS.get(self.provider, "")

    def resolved_api_key(self) -> str:
        if self.provider in {"none", "exa_free"}:
            return ""
        return self.api_key or os.getenv(self.key_env_name(), "")

    def key_env_name(self) -> str:
        return {
            "exa": "EXA_API_KEY",
            "tavily": self.api_key_env,
            "deepseek": "DEEPSEEK_API_KEY",
        }.get(self.provider, "")

    def configured(self) -> bool:
        return self.provider == "exa_free" or bool(self.resolved_api_key().strip())


class WebFetchConfig(BaseModel):
    provider: WebFetchProvider = "builtin"
    fallback_to_builtin: bool = True
    api_key: str | None = None
    timeout_seconds: float = Field(default=20.0, ge=3.0, le=120.0)

    def key_env_name(self) -> str:
        return {
            "exa": "EXA_API_KEY",
            "firecrawl": "FIRECRAWL_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
            "jina": "JINA_API_KEY",
        }.get(self.provider, "")

    def resolved_api_key(self) -> str:
        env = self.key_env_name()
        return (self.api_key or os.getenv(env, "")) if env else ""

    def configured(self) -> bool:
        return self.provider in {"builtin", "exa", "jina"} or bool(self.resolved_api_key().strip())


    def fallback_enabled(self) -> bool:
        return self.fallback_to_builtin and self.provider not in {"none", "builtin"}

    def available(self) -> bool:
        return self.configured() or self.fallback_enabled()


class ModelsConfig(BaseModel):
    embedding: EmbeddingModelConfig = Field(default_factory=EmbeddingModelConfig)
    reranker: RerankerModelConfig = Field(default_factory=RerankerModelConfig)
    llm: LLMModelConfig = Field(default_factory=LLMModelConfig)
    web_search: WebSearchConfig = Field(default_factory=WebSearchConfig)
    web_fetch: WebFetchConfig = Field(default_factory=WebFetchConfig)
    profiles: list[ModelProfileConfig] = Field(default_factory=list)

    def profile(self, profile_id: str) -> ModelProfileConfig | None:
        clean = (profile_id or "").strip()
        if not clean:
            return None
        return next((p for p in self.profiles if p.id == clean), None)

    def profiles_for(self, role: ModelRole) -> list[ModelProfileConfig]:
        return [p for p in self.profiles if p.role == role]

    def chat_profile_for_model(self, model: str) -> ModelProfileConfig | None:
        clean = (model or "").strip()
        if not clean:
            return None
        return next((p for p in self.profiles if p.role == "llm" and p.model == clean), None)


class EngineDefaultsConfig(BaseModel):
    default_fusion_mode: Literal["rrf", "potas"] = "potas"
    default_tree_boost: bool = True
    default_async_embed: bool = False


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8000
    allow_local_provider_urls: bool = True
    admin_token_env: str = "DELTARAG_ADMIN_TOKEN"
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
    )
    serve_frontend_dist: bool = True

    # Session cookie hardening. `None` means "auto": mark cookies Secure whenever the
    # server is bound to a non-loopback interface, so plain-HTTP local development keeps
    # working while proxied/production deployments get `Secure` by default.
    cookie_secure: bool | None = None
    trusted_proxy_ips: tuple[str, ...] = ()

    # External MCP servers over stdio execute host commands. They stay disabled unless an
    # operator explicitly opts in. When enabled, only commands listed in
    # `mcp_stdio_allowed_commands` may run (exact string match, no basename matching), and
    # an empty list permits nothing. `mcp_stdio_allow_any_command` is the explicit escape
    # hatch for trusting every command, and is intentionally a separate switch so that an
    # empty allowlist can never be mistaken for "allow all".
    mcp_stdio_enabled: bool = False
    mcp_stdio_allowed_commands: list[str] = Field(default_factory=list)
    mcp_stdio_allow_any_command: bool = False

    # Env var holding the one-time bootstrap token that authorises creating the very first
    # administrator on a network-bound instance. Read from the environment only; the token
    # is never persisted. It stops being accepted as soon as the first user exists.
    bootstrap_token_env: str = "DELTARAG_BOOTSTRAP_TOKEN"

    def resolved_bootstrap_token(self) -> str:
        return os.getenv(self.bootstrap_token_env, "").strip()

    def is_loopback_bound(self) -> bool:
        return self.host.strip() in {"127.0.0.1", "localhost", "::1"}

    def resolved_cookie_secure(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return not self.is_loopback_bound()

    def resolved_admin_token(self) -> str:
        return os.getenv(self.admin_token_env, "").strip()


class DemoConfig(BaseModel):
    enabled: bool = False
    sandbox_dir: str = ""
    workspace_name: str = "DeltaRAG Live Demo"
    viewer_email: str = "demo@deltarag.local"
    viewer_name: str = "Demo Visitor"
    reset_interval_hours: int = 6
    max_chat_turns_per_session: int = 30
    max_chat_message_chars: int = 2000
    max_upload_bytes: int = 2 * 1024 * 1024
    rate_limit_rpm: int = 60
    seed_50page_pdf: bool = True
    seed_public_samples: bool = True
    seed_benchmark: bool = True


class LabConfig(BaseModel):
    historical_evidence_warnings: bool = Field(default=False, strict=True)
    clause_evidence_selection: bool = Field(default=False, strict=True)
    snapshot_citation_binding: bool = Field(default=False, strict=True)
    exact_identifier_retrieval: bool = Field(default=False, strict=True)
    structural_recall_rescue: bool = Field(default=False, strict=True)
    adaptive_reranking: bool = Field(default=False, strict=True)
    adaptive_tree_weight: bool = Field(default=False, strict=True)
    exact_query_bypass: bool = Field(default=False, strict=True)
    reuse_leaf_vectors: bool = Field(default=False, strict=True)
    intent_routing_default: bool = Field(default=False, strict=True)
    adaptive_outline_rerank: bool = Field(default=False, strict=True)
    cost_aware_ingest: bool = Field(default=False, strict=True)
    term_dependencies: bool = Field(default=False, strict=True)
    auto_index_maintenance: bool = Field(default=False, strict=True)
    search_model_cache: bool = Field(default=True, strict=True)
    routed_retrieval_default: bool = Field(default=False, strict=True)
    historical_tree_boost_default: bool = Field(default=True, strict=True)
    async_ingest_pipeline: bool = Field(default=False, strict=True)
    tree_diff_change_routing: bool = Field(default=True, strict=True)
    rrf_visual_slot_reservation_no_rerank: bool = Field(default=True, strict=True)
    login_prism_stage: bool = Field(default=True, strict=True)


class DeltaRAGConfig(BaseModel):
    storage: StorageConfig = Field(default_factory=StorageConfig)
    parser: ParserConfig = Field(default_factory=ParserConfig)
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    engine: EngineDefaultsConfig = Field(default_factory=EngineDefaultsConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    demo: DemoConfig = Field(default_factory=DemoConfig)
    lab: LabConfig = Field(default_factory=LabConfig)


def _env_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def enforce_demo_config(cfg: DeltaRAGConfig) -> DeltaRAGConfig:
    """Hard-pin model, tool, and auth settings when online demo mode is enabled.

    Ensures zero upstream API spend, zero host command execution, and no open signup
    regardless of environment variables or previously persisted runtime settings.
    """
    if not cfg.demo.enabled:
        return cfg

    # The sandbox uses product defaults for retrieval and the sign-in style.
    cfg.lab = LabConfig()
    cfg.models.embedding = EmbeddingModelConfig(
        provider="mock",
        model="mock-vl-1024",
        base_url="",
        api_key=None,
        api_key_env="",
        dimensions=1024,
        supports_vision=True,
        batch_size=8,
        timeout_seconds=15.0,
    )
    cfg.models.reranker = RerankerModelConfig(
        provider="mock",
        model="mock-vl-rerank",
        base_url="",
        api_key=None,
        api_key_env="",
        supports_vision=True,
        timeout_seconds=15.0,
    )
    cfg.models.llm = LLMModelConfig(
        provider="none",
        model="demo-retrieval",
        default_model="",
        purposes={},
        inherit_env=False,
        public_endpoint_only=True,
        extra_models=[],
        base_url="",
        api_key=None,
        api_key_env="",
        timeout_seconds=15.0,
    )
    cfg.models.web_search = WebSearchConfig(
        provider="none",
        base_url="",
        api_key=None,
        api_key_env="",
    )
    cfg.models.web_fetch = WebFetchConfig(
        provider="none",
        fallback_to_builtin=False,
        api_key=None,
    )
    cfg.models.profiles = []
    cfg.storage.default_embedding_dim = cfg.models.embedding.dimensions

    cfg.server.mcp_stdio_enabled = False
    cfg.server.mcp_stdio_allowed_commands = []
    cfg.server.mcp_stdio_allow_any_command = False
    cfg.server.allow_local_provider_urls = False

    cfg.auth.allow_open_signup = False
    cfg.auth.default_signup_role = "viewer"
    return cfg


def _apply_env_overrides(cfg: DeltaRAGConfig) -> DeltaRAGConfig:
    """Apply DELTARAG_* environment variable overrides."""
    if v := os.getenv("DELTARAG_STORAGE_BACKEND"):
        cfg.storage.backend = v  # type: ignore[assignment]
    if v := os.getenv("DELTARAG_POSTGRES_DSN"):
        cfg.storage.postgres_dsn = v
    if v := os.getenv("DELTARAG_SQLITE_PATH"):
        cfg.storage.sqlite_path = v
    if v := os.getenv("DELTARAG_CAS_DIR"):
        cfg.storage.cas_dir = v
    if v := os.getenv("DELTARAG_OBJECT_STORE"):
        cfg.storage.object_store_backend = v  # type: ignore[assignment]
    if v := os.getenv("DELTARAG_S3_ENDPOINT"):
        cfg.storage.s3_endpoint_url = v
    if v := os.getenv("DELTARAG_S3_BUCKET"):
        cfg.storage.s3_bucket = v
    if v := os.getenv("DELTARAG_VECTOR_BACKEND"):
        cfg.storage.vector_backend = v  # type: ignore[assignment]
    if v := os.getenv("DELTARAG_QDRANT_URL"):
        cfg.storage.qdrant_url = v
    storage_overrides = {
        key: value
        for key in (
            "qdrant_deleted_threshold", "qdrant_vacuum_min_vector_number",
            "postgres_rls_enabled", "postgres_rls_role",
            "churn_reindex_threshold", "reindex_cooldown_seconds",
            "pdf_parse_ms", "pdf_lookup_ms", "pdf_move_ms",
        )
        if (value := os.getenv(f"DELTARAG_{key.upper()}")) or (key == "postgres_rls_role" and value == "")
    }
    if storage_overrides:
        cfg.storage = StorageConfig.model_validate(cfg.storage.model_dump() | storage_overrides)
    if v := os.getenv("DELTARAG_CACHE_BACKEND"):
        cfg.storage.cache_backend = v  # type: ignore[assignment]
    if v := os.getenv("DELTARAG_REDIS_URL"):
        cfg.storage.redis_url = v
    if (redis_password := os.getenv("DELTARAG_REDIS_PASSWORD")) and cfg.storage.redis_url == "redis://redis:6379/0":
        cfg.storage.redis_url = f"redis://:{quote(redis_password, safe='')}@redis:6379/0"
    if v := os.getenv("DELTARAG_EMBEDDING_DIM"):
        dim = int(v)
        cfg.storage.default_embedding_dim = dim
        cfg.models.embedding.dimensions = dim

    if v := os.getenv("DELTARAG_EMBED_PROVIDER"):
        if v == "jina" and cfg.models.embedding.provider != "jina":
            cfg.models.embedding = EmbeddingModelConfig(provider="jina", dimensions=cfg.models.embedding.dimensions)
        else:
            cfg.models.embedding.provider = v  # type: ignore[assignment]
    if v := os.getenv("DELTARAG_EMBED_MODEL"):
        cfg.models.embedding.model = v
    if v := os.getenv("DELTARAG_EMBED_BASE_URL"):
        cfg.models.embedding.base_url = v
    if cfg.models.embedding.provider == "jina":
        cfg.models.embedding.supports_vision = jina_vision_capable("embedding", cfg.models.embedding.model)

    if v := os.getenv("DELTARAG_RERANK_PROVIDER"):
        if v == "jina" and cfg.models.reranker.provider != "jina":
            cfg.models.reranker = RerankerModelConfig(provider="jina")
        else:
            cfg.models.reranker.provider = v  # type: ignore[assignment]
    if v := os.getenv("DELTARAG_RERANK_MODEL"):
        cfg.models.reranker.model = v
    if v := os.getenv("DELTARAG_RERANK_BASE_URL"):
        cfg.models.reranker.base_url = v
    if cfg.models.reranker.provider == "jina":
        cfg.models.reranker.supports_vision = jina_vision_capable("reranker", cfg.models.reranker.model)

    if v := os.getenv("DELTARAG_PARSER_BACKEND"):
        cfg.parser.backend = v  # type: ignore[assignment]
    if v := os.getenv("DELTARAG_MINERU_URL"):
        cfg.parser.mineru_base_url = normalize_mineru_base_url(v)
    if v := os.getenv("DELTARAG_HOST"):
        cfg.server.host = v
    if v := os.getenv("DELTARAG_PORT"):
        cfg.server.port = int(v)

    if (v := os.getenv("DELTARAG_TRUSTED_PROXY_IPS")) is not None:
        cfg.server.trusted_proxy_ips = tuple(ip.strip() for ip in v.split(",") if ip.strip())

    if v := os.getenv("DELTARAG_COOKIE_SECURE"):
        cfg.server.cookie_secure = _env_truthy(v)

    if (v := os.getenv("DELTARAG_DEMO_MODE")) is not None and v.strip() != "":
        cfg.demo.enabled = _env_truthy(v)
    if v := os.getenv("DELTARAG_DEMO_SANDBOX_DIR"):
        cfg.demo.sandbox_dir = v
    if v := os.getenv("DELTARAG_DEMO_WORKSPACE_NAME"):
        cfg.demo.workspace_name = v.strip()[:60] or cfg.demo.workspace_name
    if v := os.getenv("DELTARAG_DEMO_RESET_INTERVAL_HOURS"):
        cfg.demo.reset_interval_hours = max(1, int(v))
    if v := os.getenv("DELTARAG_DEMO_RATE_LIMIT_RPM"):
        cfg.demo.rate_limit_rpm = max(5, int(v))
    if (v := os.getenv("DELTARAG_DEMO_SEED_50PAGE_PDF")) is not None and v.strip() != "":
        cfg.demo.seed_50page_pdf = _env_truthy(v)
    if (v := os.getenv("DELTARAG_DEMO_SEED_PUBLIC_SAMPLES")) is not None and v.strip() != "":
        cfg.demo.seed_public_samples = _env_truthy(v)
    if (v := os.getenv("DELTARAG_DEMO_SEED_BENCHMARK")) is not None and v.strip() != "":
        cfg.demo.seed_benchmark = _env_truthy(v)

    return cfg


def discover_config_file(config_path: str | Path | None = None) -> Path | None:
    """Return the YAML file load_config would read, if that file exists."""
    explicit = config_path or os.getenv("DELTARAG_CONFIG")
    path = Path(explicit) if explicit else Path("deltarag.yaml")
    return path.resolve() if path.is_file() else None


def load_config(
    config_path: str | Path | None = None, *, apply_demo_lockdown: bool = True
) -> DeltaRAGConfig:
    """Load DeltaRAGConfig from YAML file if present, with env overrides.

    If `deltarag.yaml` exists, loads it; otherwise defaults to SQLite + mock/env-driven
    settings so local demos start cleanly without failing on missing API keys.
    If DASHSCOPE_API_KEY is present and no YAML was found, auto-enables DashScope.
    """
    explicit = config_path or os.getenv("DELTARAG_CONFIG")
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    else:
        candidates.append(Path("deltarag.yaml"))

    raw: dict = {}
    loaded_file = False
    for path in candidates:
        if path.exists():
            with path.open("r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
            loaded_file = True
            break

    cfg = DeltaRAGConfig.model_validate(raw)
    if not loaded_file and os.getenv("DASHSCOPE_API_KEY"):
        cfg.models.embedding.provider = "dashscope"
        cfg.models.reranker.provider = "dashscope"

    cfg = _apply_env_overrides(cfg)
    cfg.storage.default_embedding_dim = cfg.models.embedding.dimensions
    return enforce_demo_config(cfg) if apply_demo_lockdown else cfg
