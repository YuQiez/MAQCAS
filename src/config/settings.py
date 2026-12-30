"""Pydantic v2 configuration and strict runtime constraints for MACQAS."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_TOKEN_BUDGET_CAP = 100_000
MAX_CONCURRENT_REVIEWS_CAP = 50


class MACQASSettings(BaseSettings):
    """Application settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = Field(default="MACQAS", description="Service display name.")
    environment: str = Field(default="development", description="Runtime environment.")
    log_level: str = Field(default="INFO", description="Logging verbosity level.")

    # Commercial AI API & Deterministic Inference (Cloud OpenAI-compatible or local Ollama)
    llm_provider: Literal["openai_compatible", "ollama"] = Field(
        default="openai_compatible",
        description="LLM transport protocol: 'openai_compatible' (cloud or Ollama /v1) or native 'ollama' (/api/chat).",
    )
    llm_api_base_url: str = Field(
        default="https://api.openai.com/v1",
        description="Base URL for OpenAI-compatible commercial AI API or local Ollama endpoint.",
    )
    llm_api_key: SecretStr = Field(
        default=SecretStr(""),
        description="Commercial AI API key (never commit secrets).",
    )
    llm_model: str = Field(
        default="gpt-4o-mini",
        description="Model identifier used by the Security Agent.",
    )
    llm_temperature: float = Field(
        default=0.0,
        ge=0.0,
        le=0.0,
        description="Strict deterministic inference temperature (must be 0.0).",
    )
    llm_top_p: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Top-p value paired with greedy/deterministic decoding.",
    )
    llm_do_sample: bool = Field(
        default=False,
        description="Sampling flag; must remain False for deterministic decoding.",
    )
    llm_seed: int = Field(
        default=42,
        ge=0,
        description="Fixed random seed passed to providers that support seeded decoding.",
    )
    llm_max_output_tokens: int = Field(
        default=4096,
        ge=256,
        le=32_768,
        description="Maximum response tokens reserved for structured JSON output.",
    )
    llm_max_context_tokens: int = Field(
        default=16_384,
        ge=2048,
        le=MAX_TOKEN_BUDGET_CAP,
        description="Per-call model context window limit (prevents Ollama/local LLM system-prompt truncation).",
    )
    llm_timeout_seconds: float = Field(
        default=60.0,
        gt=0.0,
        description="HTTP timeout for commercial LLM requests.",
    )

    # Privacy, Budget (CR_07), and Concurrency (CR_08) Constraints
    token_budget: int = Field(
        default=MAX_TOKEN_BUDGET_CAP,
        ge=1000,
        le=MAX_TOKEN_BUDGET_CAP,
        description="Hard upper bound on total tokens per PR review (CR_07).",
    )
    max_concurrent_reviews: int = Field(
        default=MAX_CONCURRENT_REVIEWS_CAP,
        ge=1,
        le=MAX_CONCURRENT_REVIEWS_CAP,
        description="Maximum concurrent PR reviews per instance (CR_08).",
    )

    # GitHub Webhook & REST API (Least Privilege: contents:read, pull_requests:write)
    github_api_base_url: str = Field(
        default="https://api.github.com",
        description="GitHub REST API base URL.",
    )
    github_token: SecretStr = Field(
        default=SecretStr(""),
        description="GitHub PAT or App installation token (contents:read, pull_requests:write).",
    )
    github_webhook_secret: SecretStr = Field(
        default=SecretStr(""),
        description="Shared secret for HMAC-SHA256 verification of GitHub webhooks.",
    )
    github_timeout_seconds: float = Field(
        default=30.0,
        gt=0.0,
        description="HTTP timeout for GitHub REST API requests.",
    )
    fetch_python_file_contents: bool = Field(
        default=True,
        description="Whether to fetch changed Python files via contents:read for AST line normalization.",
    )

    # Redis Async Queue
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        description="Redis connection URL for async job queueing.",
    )
    redis_queue_key: str = Field(
        default="macqas:review_jobs",
        description="Redis list key storing queued PR review jobs.",
    )
    enable_background_worker: bool = Field(
        default=False,
        description="Start the background Redis worker inside the FastAPI lifespan.",
    )

    # Debate, Consensus & Internal Dashboard API Settings
    enable_consensus_debate: bool = Field(
        default=True,
        description="Enable multi-round cross-examination debate and consensus routing.",
    )
    consensus_threshold: float = Field(
        default=0.7,
        ge=0.0,
        le=1.0,
        description="Weighted voting acceptance threshold.",
    )
    similarity_threshold: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="Minimum normalized description similarity to cluster peer claims.",
    )
    auto_post_threshold: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="Consensus confidence threshold for auto-posting inline PR comments.",
    )
    human_review_threshold: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="Minimum consensus confidence to flag for human review (below is discarded).",
    )
    max_debate_rounds: int = Field(
        default=3,
        ge=1,
        le=3,
        description="Hard upper limit on multi-agent debate rounds (max 3 to protect CR_07).",
    )
    macqas_internal_api_token: SecretStr = Field(
        default=SecretStr("macqas-dev-internal-token"),
        description="Bearer token protecting internal FastAPI /api/v1 endpoints consumed by Laravel.",
    )
    dashboard_base_url: str = Field(
        default="http://localhost:8080",
        description="Base URL of the decoupled Laravel System Dashboard for PR audit trail links.",
    )
    macqas_state_db_path: str = Field(
        default="data/macqas_state.db",
        description="Path to SQLite state DB storing sanitized repo profiles and scrubbed audits (CR_09).",
    )

    @field_validator("llm_do_sample")
    @classmethod
    def _enforce_no_sampling(cls, value: bool) -> bool:
        if value:
            raise ValueError("llm_do_sample must be False to guarantee deterministic decoding.")
        return value

    @field_validator("llm_api_base_url", "github_api_base_url", "dashboard_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")


@lru_cache(maxsize=1)
def get_settings() -> MACQASSettings:
    """Return cached application settings."""
    return MACQASSettings()
