"""Environment-driven application settings.

A single cached ``Settings`` instance is used by the web app, the Celery
worker and Alembic, so all processes agree on the same configuration.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_PREFIXES = (
    "change-me",
    "dev-only-insecure-secret",
    "dev-only-encryption",
    "dev-only-blind",
    "dev-only-audit",
)


class Settings(BaseSettings):
    """Typed configuration loaded from environment variables / ``.env``.

    ``app.main`` resolves the cached instance at import time, so a validation
    error here prevents the API from starting. Missing secrets fail in every
    environment; placeholder values are rejected in staging/production.
    """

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

    # PII encryption. Each value is an arbitrary secret string; a 32-byte AES
    # key is derived with SHA-256. The version embedded in every ciphertext
    # selects the key used for decryption, so keys can be rotated safely:
    # add the new key to the map, switch the active version, keep old keys.
    # These are REQUIRED: no secret has a default in application code. Local
    # development gets values from .env.example / .env; other environments
    # must supply real values or the app refuses to start.
    encryption_keys: dict[str, str] = Field(min_length=1)
    encryption_active_key_version: str = Field(min_length=1)
    # BLIND_INDEX_KEY is the national-ID HMAC key: it derives the keyed blind
    # index used for abuse counting and equality lookups without decryption.
    # There is deliberately no separate NATIONAL_ID_HMAC_KEY setting; the same
    # independent key serves all blind indexes and is distinct from the AES
    # encryption keys and the audit HMAC key.
    blind_index_key: str = Field(min_length=1)

    # Retry policy (Decision 3: max 3 attempts per stage).
    max_stage_attempts: int = Field(default=3, gt=0)

    # Login throttling (per IP and per email, enforced in Redis).
    login_max_failures: int = Field(default=5, gt=0)
    login_failure_window_seconds: int = Field(default=300, gt=0)
    login_lockout_seconds: int = Field(default=900, gt=0)

    # Tamper-evident audit log. Dedicated HMAC key, no default in code.
    audit_hmac_key: str = Field(min_length=1)
    # Arbitrary fixed key for the PostgreSQL advisory lock that serialises
    # chain appends (only the number matters, and it must be stable).
    audit_chain_lock_key: int = 8_461_320_776

    # Bank integration and client sessions (Step 4).
    session_ttl_seconds: int = Field(default=900, gt=0)
    client_token_ttl_seconds: int = Field(default=600, gt=0)
    api_key_max_requests: int = Field(default=60, gt=0)
    api_key_rate_window_seconds: int = Field(default=60, gt=0)
    launch_redeem_max_failures: int = Field(default=10, gt=0)
    launch_redeem_window_seconds: int = Field(default=300, gt=0)
    personal_info_max_attempts: int = Field(default=10, gt=0)
    personal_info_attempt_window_seconds: int = Field(default=300, gt=0)
    min_age_years: int = Field(default=18, gt=0)
    national_id_max_cases: int = Field(default=3, gt=0)
    national_id_window_seconds: int = Field(default=86_400, gt=0)
    session_expiry_scan_seconds: float = Field(default=60.0, gt=0)
    cors_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        """Accept mixed-case log level names."""
        return value.upper()

    @model_validator(mode="after")
    def validate_crypto_settings(self) -> Settings:
        """Reject incomplete key rings and obvious placeholders in deployments."""
        if not self.encryption_keys:
            msg = "ENCRYPTION_KEYS must contain at least one key version."
            raise ValueError(msg)
        if self.encryption_active_key_version not in self.encryption_keys:
            msg = "ENCRYPTION_ACTIVE_KEY_VERSION is missing from ENCRYPTION_KEYS."
            raise ValueError(msg)
        if self.blind_index_key in self.encryption_keys.values():
            msg = "BLIND_INDEX_KEY must be distinct from every PII encryption key."
            raise ValueError(msg)
        if self.audit_hmac_key in {*self.encryption_keys.values(), self.blind_index_key}:
            msg = "AUDIT_HMAC_KEY must be distinct from the PII and blind-index keys."
            raise ValueError(msg)
        if self.environment in {"staging", "production"}:
            secrets = [
                *self.encryption_keys.values(),
                self.blind_index_key,
                self.audit_hmac_key,
                self.jwt_secret_key,
            ]
            if any(secret.startswith(_PLACEHOLDER_PREFIXES) for secret in secrets):
                msg = "Replace all placeholder secrets before deploying to staging/production."
                raise ValueError(msg)
            if "*" in self.cors_allowed_origins:
                msg = "Wildcard CORS origins are forbidden outside development."
                raise ValueError(msg)
        if any(
            not origin.startswith(("http://", "https://")) and origin != "*"
            for origin in self.cors_allowed_origins
        ):
            msg = "CORS origins must be absolute http(s) URLs (or '*' in development)."
            raise ValueError(msg)
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
