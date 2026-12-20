"""Load environment settings and validate YAML model profiles."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parent


class ModelConfig(BaseModel):
    """Define provider capabilities, request limits and optional token pricing."""
    model_config = ConfigDict(extra="forbid")
    provider: Literal[
        "openai", "azure_openai", "google", "groq", "anthropic", "bedrock"
    ]
    model_name: str = Field(min_length=1)
    temperature: float = Field(default=0, ge=0, le=1)
    context_window: int = Field(default=8192, ge=1024)
    max_output_tokens: int = Field(default=2048, ge=128)
    tokens_per_minute: int | None = Field(default=None, ge=256)
    requests_per_minute: int | None = Field(default=None, ge=1)
    timeout_seconds: float = Field(default=30, gt=0, le=300)
    structured_output: bool = True
    tool_calling: bool = True
    fallback: str | None = None
    input_usd_per_million: float | None = Field(default=None, ge=0)
    output_usd_per_million: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_window(self):
        """Ensure the requested output fits inside the model token limit."""
        if self.max_output_tokens >= self.request_token_limit:
            raise ValueError(
                "max_output_tokens must be smaller than the request token limit"
            )
        return self

    @property
    def request_token_limit(self) -> int:
        """Use the stricter of context size and configured per-minute token capacity."""
        return min(self.context_window, self.tokens_per_minute or self.context_window)


class ModelCatalog(BaseModel):
    """Collect named model profiles and optional agent-specific model assignments."""
    llm: dict[str, ModelConfig]
    agent_models: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_references(self):
        """Reject agent assignments or fallbacks that reference unknown profiles."""
        referenced = set(self.agent_models.values())
        referenced.update(
            config.fallback for config in self.llm.values() if config.fallback
        )
        if missing := referenced - self.llm.keys():
            raise ValueError(f"Unknown model profiles: {', '.join(sorted(missing))}")
        return self


class Settings(BaseSettings):
    """Read runtime settings, storage paths and provider credentials from the environment."""
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    config_path: Path = PACKAGE / "config" / "configuration.yaml"
    data_dir: Path = ROOT / "data"
    report_dir: Path = ROOT / "generated_report"
    cookie_secure: bool = False
    jwt_secret: SecretStr | None = None
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_days: int = Field(default=7, ge=1, le=30)
    research_concurrency: int = Field(default=4, ge=1, le=12)
    job_retries: int = Field(default=2, ge=0, le=5)
    auth_rate_per_minute: int = Field(default=15, ge=1, le=120)
    report_retention_days: int = Field(default=90, ge=1, le=3650)
    search_full_text: bool = False
    langsmith_metadata_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "local-research"
    llm_provider: str = "openai"
    openai_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    azure_openai_api_key: SecretStr | None = None
    azure_openai_endpoint: str | None = None
    azure_openai_api_version: str | None = None
    aws_region: str | None = None
    tavily_api_key: SecretStr | None = None

    def sqlite_url(self) -> URL:
        """Build the SQLAlchemy URL for the application database."""
        return URL.create(
            "sqlite", database=str(self.data_dir.resolve() / "research.db")
        )

    @property
    def checkpoint_path(self) -> Path:
        """Return the SQLite file used for LangGraph checkpoints."""
        return self.data_dir.resolve() / "checkpoints.db"


def read_config(path: Path) -> dict:
    """Load and validate a YAML configuration mapping."""
    with path.open(encoding="utf-8") as stream:
        config = yaml.safe_load(stream)
    if not isinstance(config, dict):
        raise TypeError("Configuration must be a YAML mapping")
    return config


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
