"""Password hashing and JWT helpers for platform users."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jwt.exceptions import InvalidTokenError

from app.core.config import get_settings
from app.core.enums import UserRole
from app.core.errors import AppError, ErrorCode

JWT_ISSUER = "smart-ekyc-backend"
PLATFORM_AUDIENCE = "ekyc-platform"
CLIENT_AUDIENCE = "ekyc-client"
PLATFORM_TOKEN_TYPE = "platform"
CLIENT_TOKEN_TYPE = "client"
_password_hasher = PasswordHasher()
# Used only to spend comparable time when an email does not exist, so login
# failures never reveal whether the account is registered.
_DUMMY_HASH = _password_hasher.hash("unused-placeholder-password")


@dataclass(frozen=True)
class TokenPayload:
    """Verified claims. ``role`` is informational; RBAC reads the DB record."""

    user_id: uuid.UUID
    role: str
    expires_at: datetime


def hash_password(password: str) -> str:
    """Return an Argon2id password hash suitable for storage."""
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a password against an Argon2 hash without leaking exceptions."""
    try:
        return bool(_password_hasher.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_dummy_password(password: str) -> None:
    """Burn a password hash comparison for unknown-email requests."""
    verify_password(_DUMMY_HASH, password)


def create_access_token(user_id: uuid.UUID, role: UserRole | str) -> str:
    """Create a short-lived signed access token."""
    settings = get_settings()
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.jwt_access_token_ttl_seconds)
    payload = {
        "sub": str(user_id),
        "role": getattr(role, "value", role),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": JWT_ISSUER,
        "aud": PLATFORM_AUDIENCE,
        "typ": PLATFORM_TOKEN_TYPE,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> TokenPayload:
    """Decode and validate a bearer token, raising the stable auth error."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=JWT_ISSUER,
            audience=PLATFORM_AUDIENCE,
            options={"require": ["exp", "iat", "sub", "aud"]},
        )
        if payload.get("typ") != PLATFORM_TOKEN_TYPE:
            raise InvalidTokenError("not a platform token")
        user_id = uuid.UUID(str(payload["sub"]))
    except (InvalidTokenError, KeyError, ValueError, TypeError) as exc:
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "Authentication credentials are invalid or expired.",
            status_code=401,
        ) from exc
    return TokenPayload(
        user_id=user_id,
        role=str(payload.get("role", "")),
        expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
    )
