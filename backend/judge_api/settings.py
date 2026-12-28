from ipaddress import ip_network
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JUDGE_",
        env_file=REPOSITORY_ROOT / ".env",
        # Validation errors must never echo a rejected credential.
        hide_input_in_errors=True,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = "judge"
    db_user: str = "judge"
    db_password: SecretStr | None = None
    legislation_storage: Path = REPOSITORY_ROOT / "data" / "legislation"
    legislation_sources_file: Path | None = None
    rag_provider: Literal["none", "mock", "openai"] = "none"
    rag_openai_api_key: SecretStr | None = None
    rag_openai_model: Literal["text-embedding-3-small", "text-embedding-3-large"] = (
        "text-embedding-3-small"
    )
    rag_openai_dimensions: int = Field(default=1536, ge=1, le=3072)
    rag_mock_dimensions: int = Field(default=256, ge=16, le=1536)
    rag_embedding_batch_size: int = Field(default=32, ge=1, le=64)
    llm_provider: Literal["mock", "openai"] = "mock"
    llm_openai_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_reasoning_effort: (
        Literal["none", "minimal", "low", "medium", "high", "xhigh"] | None
    ) = None
    llm_max_output_tokens: int = Field(default=1500, ge=128, le=4000)
    llm_timeout_seconds: float = Field(default=45, gt=0, le=120)
    # Agent retrieval and context budgets. Lexical retrieval is the offline default.
    agent_retrieval_mode: Literal["lexical", "semantic", "hybrid"] = "lexical"
    agent_lexical_fallback: bool = True
    agent_retrieval_top_k: int = Field(default=3, ge=1, le=10)
    agent_excerpt_tokens: int = Field(default=100, ge=40, le=800)
    agent_max_segments: int = Field(default=2, ge=1, le=8)
    agent_search_context_tokens: int = Field(default=230, ge=0, le=2000)
    agent_hierarchy_tokens: int = Field(default=70, ge=20, le=600)
    agent_hierarchy_items: int = Field(default=4, ge=1, le=20)
    agent_legal_context_tokens: int = Field(default=3000, ge=200, le=20000)
    agent_max_input_tokens: int = Field(default=12000, ge=1000, le=100000)
    agent_role_limits: dict[str, dict[str, int | str | bool]] = Field(
        default_factory=dict
    )
    # Workflow defaults. The workflow CLI and WorkflowConfig can override them.
    workflow_max_agent_executions: int = Field(default=24, ge=1, le=60)
    workflow_max_concurrency: int = Field(default=2, ge=1, le=6)
    workflow_max_seconds: float = Field(default=900, ge=10, le=7200)
    # Phase 7 background execution. Conservative defaults for one local worker.
    workflow_execution_enabled: bool = True
    workflow_worker_enabled: bool = True
    workflow_worker_id: str | None = Field(default=None, max_length=80)
    workflow_max_concurrent_runs: int = Field(default=1, ge=1, le=8)
    workflow_max_queued_runs: int = Field(default=20, ge=1, le=500)
    workflow_poll_seconds: float = Field(default=1.0, ge=0.02, le=60)
    workflow_flush_seconds: float = Field(default=0.25, ge=0.01, le=10)
    workflow_lease_seconds: float = Field(default=30, ge=0.2, le=600)
    workflow_recovery_seconds: float = Field(default=15, ge=0.05, le=600)
    workflow_shutdown_grace_seconds: float = Field(default=5, ge=0, le=120)
    workflow_use_corpus: bool = True
    # Execution permissions. Remote providers stay off unless enabled here.
    workflow_allow_remote_generation: bool = False
    workflow_allow_remote_embedding: bool = False
    workflow_allow_research_mode: bool = True
    workflow_allow_benchmark_research: bool = False
    execution_token: SecretStr | None = None
    execution_allowed_networks: list[str] = Field(
        default_factory=lambda: ["127.0.0.0/8", "::1/128"], max_length=20
    )
    # Host names accepted on case and run endpoints (DNS-rebinding defence).
    # "backend" is the Compose service name used by the frontend container.
    execution_allowed_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "::1", "backend"],
        max_length=20,
    )
    cases_allow_deletion: bool = False
    # Phase 9 evaluation. The scheduler only advances experiments that were
    # explicitly started; paid experiments also need a recorded confirmation.
    evaluation_scheduler_enabled: bool = True
    evaluation_poll_seconds: float = Field(default=2.0, ge=0.05, le=60)
    # API limits.
    api_page_limit: int = Field(default=100, ge=10, le=500)
    event_page_limit: int = Field(default=500, ge=10, le=5000)
    max_request_bytes: int = Field(default=1_048_576, ge=16_384, le=16_777_216)
    sse_heartbeat_seconds: float = Field(default=15, ge=0.05, le=300)
    sse_poll_seconds: float = Field(default=1.0, ge=0.02, le=30)
    app_commit: str | None = Field(default=None, pattern=r"^[0-9a-f]{7,40}$")

    @field_validator("execution_allowed_networks")
    @classmethod
    def check_networks(cls, value: list[str]) -> list[str]:
        for network in value:
            ip_network(network, strict=False)
        return value

    @field_validator("execution_token")
    @classmethod
    def check_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < 24:
            raise ValueError("The execution token must be at least 24 characters.")
        return value
