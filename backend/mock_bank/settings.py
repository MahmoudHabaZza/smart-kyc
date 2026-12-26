"""Environment-driven settings for the dev-only mock bank service."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

_ALLOWED_ENVIRONMENTS = frozenset({"development", "testing", "staging", "production"})


@dataclass(frozen=True)
class MockBankSettings:
    """Settings for the independent receiver, with no platform secrets."""

    environment: str = "development"
    db_path: Path = Path("mock_bank.sqlite3")
    jwks_url: str = "http://api:8000/.well-known/ekyc-keys"
    jwks_cache_seconds: float = 300.0
    timestamp_tolerance_seconds: int = 300
    vector_path: Path = Path("tests/vectors/signing_vectors.json")
    client_web_url: str = "http://localhost:3000"
    platform_api_url: str = "http://api:8000"
    platform_api_key: str = ""
    return_url: str = "https://bank.example.test/return"

    @classmethod
    def from_env(cls) -> MockBankSettings:
        """Read optional overrides; defaults are safe for the Compose dev stack."""
        return cls(
            environment=os.getenv("ENVIRONMENT", "development").lower(),
            db_path=Path(os.getenv("MOCK_BANK_DB_PATH", "mock_bank.sqlite3")),
            jwks_url=os.getenv("MOCK_BANK_JWKS_URL", "http://api:8000/.well-known/ekyc-keys"),
            jwks_cache_seconds=float(os.getenv("MOCK_BANK_JWKS_CACHE_SECONDS", "300")),
            timestamp_tolerance_seconds=int(os.getenv("MOCK_BANK_TIMESTAMP_TOLERANCE", "300")),
            vector_path=Path(
                os.getenv("MOCK_BANK_VECTOR_PATH", "tests/vectors/signing_vectors.json")
            ),
            client_web_url=os.getenv("MOCK_BANK_CLIENT_WEB_URL", "http://localhost:3000"),
            platform_api_url=os.getenv("MOCK_BANK_PLATFORM_API_URL", "http://api:8000"),
            platform_api_key=os.getenv("MOCK_BANK_PLATFORM_API_KEY", ""),
            return_url=os.getenv("MOCK_BANK_RETURN_URL", "https://bank.example.test/return"),
        )

    def validate(self) -> None:
        """Reject nonsensical limits; failure injection is checked separately."""
        if self.environment not in _ALLOWED_ENVIRONMENTS:
            msg = f"Unknown ENVIRONMENT for mock bank: {self.environment!r}."
            raise ValueError(msg)
        if self.jwks_cache_seconds <= 0:
            msg = "MOCK_BANK_JWKS_CACHE_SECONDS must be positive."
            raise ValueError(msg)
        if self.timestamp_tolerance_seconds <= 0:
            msg = "MOCK_BANK_TIMESTAMP_TOLERANCE must be positive."
            raise ValueError(msg)
        client_web = urlsplit(self.client_web_url)
        if client_web.scheme not in {"http", "https"} or not client_web.netloc:
            msg = "MOCK_BANK_CLIENT_WEB_URL must be an absolute HTTP URL."
            raise ValueError(msg)
        if client_web.query or client_web.fragment:
            msg = "MOCK_BANK_CLIENT_WEB_URL cannot contain a query or fragment."
            raise ValueError(msg)
        if self.environment != "development" and client_web.scheme != "https":
            msg = "MOCK_BANK_CLIENT_WEB_URL must use HTTPS outside development."
            raise ValueError(msg)

    @property
    def failure_injection_allowed(self) -> bool:
        """Webhook failure injection must never be enabled outside development."""
        return self.environment == "development"
