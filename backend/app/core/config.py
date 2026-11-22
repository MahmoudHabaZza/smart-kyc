"""Environment-driven application settings.

A single cached ``Settings`` instance is used by the web app, the Celery
worker and Alembic, so all processes agree on the same configuration.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_SECRET_PREFIX = "change-me"
_PLACEHOLDER_SECRET_DEV = "dev-only-insecure-secret"


class Settings(BaseSettings):
    """Typed configuration loaded from environment variables / ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "Smart e-KYC Platform"
    environment: Literal["development", "testing", "staging", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"
    log_json: bool = True

    # PostgreSQL
    database_url: str = "postgresql+asyncpg://kyc:kyc_dev_password@localhost:5432/kyc"
    db_pool_size: int = Field(default=5, gt=0)
    db_max_overflow: int = Field(default=10, ge=0)

    # Redis / Celery
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    health_check_timeout_seconds: float = Field(default=2.0, gt=0)

    # Security (real values come from the environment; see .env.example)
    jwt_secret_key: str = "dev-only-insecure-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_access_token_ttl_seconds: int = Field(default=900, gt=0)

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        """Accept mixed-case log level names."""
        return value.upper()

    @model_validator(mode="after")
    def require_real_secret_in_production(self) -> Settings:
        """Fail fast if obvious placeholder secrets reach a deployed environment."""
        if self.environment in {"staging", "production"} and (
            self.jwt_secret_key.startswith(_PLACEHOLDER_SECRET_PREFIX)
            or self.jwt_secret_key.startswith(_PLACEHOLDER_SECRET_DEV)
        ):
            msg = "JWT_SECRET_KEY must be replaced before deploying to staging/production."
            raise ValueError(msg)
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
