from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Environment ──────────────────────────────────────────────────────────
    environment: str = "development"
    log_level: str = "INFO"

    # ── Supabase ─────────────────────────────────────────────────────────────
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str
    supabase_jwt_issuer: str  # https://<project>.supabase.co/auth/v1
    supabase_jwt_secret: str = ""  # HS256 secret; leave empty if RS256

    # ── Database (direct / session pooler — NOT transaction pooler) ──────────
    database_url: str  # postgresql+asyncpg://...

    # Run the outbox worker and harvester inside the API process
    # (off when a worker service runs).
    run_worker_in_api: bool = True

    # ── Qdrant ───────────────────────────────────────────────────────────────
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str = ""
    qdrant_collection_prefix: str = ""  # isolates test runs

    # ── Redis ────────────────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379"

    # ── Provider APIs ────────────────────────────────────────────────────────
    semantic_scholar_api_key: str = ""
    openalex_api_key: str = ""  # optional; raises the free daily budget
    crossref_email: str = ""
    unpaywall_email: str = ""

    # Keep complete provider responses in paper_sources.raw_metadata. Off by default:
    # abstract indexes and reference lists are already stored and dominate the size.
    store_full_raw_metadata: bool = False

    # ── Harvester (runs next to the outbox worker) ───────────────────────────
    harvest_enabled: bool = True
    harvest_topics: str = (
        "large language models,retrieval augmented generation,information retrieval,"
        "natural language processing,computer vision,graph neural networks,"
        "reinforcement learning,recommender systems,diffusion models,transformer architectures"
    )
    harvest_min_papers: int = 2000
    # No refresh or reference expansion beyond this size (storage budget).
    harvest_max_papers: int = 10000
    harvest_page_size: int = Field(default=50, ge=1, le=100)
    harvest_interval_hours: int = Field(default=24, ge=1)
    harvest_reference_expansion: int = Field(default=100, ge=0)

    # ── LLM ──────────────────────────────────────────────────────────────────
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str = ""
    groq_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    ollama_base_url: str = "http://localhost:11434"
    llm_provider: str = Field(
        default="ollama", validation_alias="PAPERTRAIL_LLM_PROVIDER"
    )  # ollama | openai | openai_compat | anthropic | groq | gemini

    # ── Embeddings ───────────────────────────────────────────────────────────
    embedding_model: str = "BAAI/bge-base-en-v1.5"
    embedding_model_version: str = "1.5.0"
    embedding_dimensions: int = 768
    # "fastembed" runs the model above. "hash" is accepted only for ENVIRONMENT=test.
    embedding_backend: str = "fastembed"
    reranker_model: str = "BAAI/bge-reranker-base"
    bm25_model: str = "Qdrant/bm25"
    bm25_k1: float = 1.2
    bm25_b: float = 0.75
    bm25_avg_len: float = 256.0
    # Downloaded model files; empty means ~/.cache/papertrail/models.
    fastembed_cache_dir: str = ""
    grobid_url: str = "http://localhost:8070"

    # ── Answering and citation validation ────────────────────────────────────
    nli_model: str = "cross-encoder/nli-deberta-v3-small"
    nli_revision: str = "fa2804872c3b4bd748f38c0185cc85775361e735"  # pinned
    nli_onnx_file: str = "onnx/model.onnx"
    rag_candidates: int = Field(default=100, ge=10, le=200)  # passages reranked
    rag_context_passages: int = Field(default=10, ge=1, le=30)
    rag_context_tokens: int = Field(default=6000, ge=500)
    rag_grounding_threshold: float = Field(default=0.6, ge=0.0, le=1.0)

    # ── Security ─────────────────────────────────────────────────────────────
    allowed_origins: str = "http://localhost:3000"
    rate_limit: str = "200/minute"  # per client address, on every route
    pdf_fetch_allowed_domains: str = "arxiv.org,export.arxiv.org,europepmc.org"

    # ── Sentry ───────────────────────────────────────────────────────────────
    sentry_dsn: str = ""

    # ── Derived ──────────────────────────────────────────────────────────────
    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def harvest_topics_list(self) -> list[str]:
        return [t.strip() for t in self.harvest_topics.split(",") if t.strip()]

    @property
    def pdf_allowed_domains_list(self) -> list[str]:
        return [d.strip() for d in self.pdf_fetch_allowed_domains.split(",") if d.strip()]

    @field_validator("database_url")
    @classmethod
    def reject_transaction_pooler(cls, v: str) -> str:
        if ":6543" in v:
            raise ValueError(
                "DATABASE_URL must not use port 6543 (transaction pooler). "
                "Use port 5432 (direct connection or session pooler). "
                "See ADR-007."
            )
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
