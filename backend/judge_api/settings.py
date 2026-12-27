from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JUDGE_",
        env_file=REPOSITORY_ROOT / ".env",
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
