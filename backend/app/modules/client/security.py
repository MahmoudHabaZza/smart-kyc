"""Short-lived JWTs for the applicant's client app.

Client tokens carry a distinct audience and ``typ`` claim from platform-user
tokens, so neither token type can be used on the other's endpoints. The tenant
bank is never read from the token: it is loaded from the session row instead.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from jwt.exceptions import InvalidTokenError

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.modules.auth.security import (
    CLIENT_AUDIENCE,
    CLIENT_TOKEN_TYPE,
    JWT_ISSUER,
)


@dataclass(frozen=True)
class ClientTokenPayload:
    """Verified claims of a client token."""

    session_id: uuid.UUID
    expires_at: datetime


def create_client_token(session_id: uuid.UUID) -> str:
    """Issue a short-lived token bound to one verification session."""
    settings = get_settings()
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.client_token_ttl_seconds)
    payload = {
        "sub": str(session_id),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": JWT_ISSUER,
        "aud": CLIENT_AUDIENCE,
        "typ": CLIENT_TOKEN_TYPE,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_client_token(token: str) -> ClientTokenPayload:
    """Decode a client token; platform tokens are rejected by audience/type."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=JWT_ISSUER,
            audience=CLIENT_AUDIENCE,
            options={"require": ["exp", "iat", "sub", "aud"]},
        )
        if payload.get("typ") != CLIENT_TOKEN_TYPE:
            raise InvalidTokenError("not a client token")
        session_id = uuid.UUID(str(payload["sub"]))
    except (InvalidTokenError, KeyError, ValueError, TypeError) as exc:
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "Client credentials are invalid or expired.",
            status_code=401,
        ) from exc
    return ClientTokenPayload(
        session_id=session_id,
        expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
    )
