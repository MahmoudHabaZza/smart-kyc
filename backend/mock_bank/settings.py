"""Environment-driven settings for the dev-only mock bank service."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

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

    @property
    def failure_injection_allowed(self) -> bool:
        """Webhook failure injection must never be enabled outside development."""
        return self.environment == "development"
