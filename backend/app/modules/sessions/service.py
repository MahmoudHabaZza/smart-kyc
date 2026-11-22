"""Single-use verification session token helpers."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tenancy import platform_scope
from app.modules.sessions.models import SessionStatus, VerificationSession


def hash_session_token(raw_token: str) -> str:
    """Return the SHA-256 digest stored instead of a raw session token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


async def consume_session_token(
    session: AsyncSession, token_hash: str
) -> VerificationSession | None:
    """Atomically redeem a token, or return ``None`` if used/expired/unknown.

    The single ``UPDATE`` carries both single-use and expiry predicates, so two
    concurrent redemptions cannot both succeed. Token lookup is platform-level:
    the bank id is only known *after* the token has been resolved.
    """
    now = datetime.now(UTC)
    with platform_scope():
        result = await session.execute(
            update(VerificationSession)
            .where(
                VerificationSession.token_hash == token_hash,
                VerificationSession.used_at.is_(None),
                VerificationSession.expires_at > now,
            )
            .values(used_at=now, status=SessionStatus.CONSUMED)
            .returning(VerificationSession)
        )
        consumed = result.scalar_one_or_none()
        if consumed is not None:
            await session.flush()
        return consumed
