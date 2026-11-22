"""Session creation, single-use launch tokens and expiry helpers."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditAction, AuditActorType
from app.db.tenancy import platform_scope
from app.modules.audit.service import record
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.state_machine import transition_session

_LAUNCH_TOKEN_ENTROPY_BYTES = 32
_ACTIVE_STATUSES = frozenset(
    {
        SessionStatus.INITIATED,
        SessionStatus.CONSUMED,
        SessionStatus.CONSENT_PENDING,
        SessionStatus.CONSENTED,
        SessionStatus.PERSONAL_INFO_SUBMITTED,
        SessionStatus.LINKED_TO_CASE,
    }
)


def generate_launch_token() -> str:
    """Return a high-entropy, single-use launch token shown to the client once."""
    return f"lch_{secrets.token_urlsafe(_LAUNCH_TOKEN_ENTROPY_BYTES)}"


def hash_session_token(raw_token: str) -> str:
    """Return the SHA-256 digest stored instead of a raw session token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_launch_token(
    entity: VerificationSession, *, ttl_seconds: int, now: datetime | None = None
) -> str:
    """Issue a fresh token, invalidating the previous one by replacing its hash."""
    raw_token = generate_launch_token()
    now = now or datetime.now(UTC)
    entity.token_hash = hash_session_token(raw_token)
    entity.used_at = None
    entity.expires_at = now + timedelta(seconds=ttl_seconds)
    return raw_token


async def find_session_by_token_hash(
    session: AsyncSession, token_hash: str
) -> VerificationSession | None:
    """Resolve a token hash for diagnostics (platform-level; bank not known yet)."""
    with platform_scope():
        result = await session.execute(
            select(VerificationSession).where(VerificationSession.token_hash == token_hash)
        )
        return result.scalar_one_or_none()


async def consume_session_token(
    session: AsyncSession, token_hash: str
) -> VerificationSession | None:
    """Atomically redeem a token, or return ``None`` if used/expired/unknown.

    The single ``UPDATE`` carries both single-use and expiry predicates, so two
    concurrent redemptions cannot both succeed. Token lookup is platform-level:
    the bank id is only known *after* the token has been resolved. A reissued
    token on a session already past ``INITIATED`` does not regress its status.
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
            .values(
                used_at=now,
                status=case(
                    (
                        VerificationSession.status == SessionStatus.INITIATED,
                        SessionStatus.CONSUMED,
                    ),
                    else_=VerificationSession.status,
                ),
            )
            .returning(VerificationSession)
        )
        consumed = result.scalar_one_or_none()
        if consumed is not None:
            await session.flush()
        return consumed


async def expire_stale_sessions(
    session: AsyncSession, *, now: datetime | None = None
) -> list[uuid.UUID]:
    """Mark every expired, non-terminal session ``EXPIRED`` and audit each one."""
    now = now or datetime.now(UTC)
    expired_ids: list[uuid.UUID] = []
    with platform_scope():
        stale = (
            (
                await session.execute(
                    select(VerificationSession).where(
                        VerificationSession.expires_at <= now,
                        VerificationSession.status.in_(tuple(_ACTIVE_STATUSES)),
                    )
                )
            )
            .scalars()
            .all()
        )
        for entity in stale:
            transition_session(entity, SessionStatus.EXPIRED)
            await record(
                session,
                action=AuditAction.SESSION_EXPIRED,
                target_type="verification_session",
                target_id=entity.id,
                bank_id=entity.bank_id,
                actor_type=AuditActorType.SYSTEM,
                metadata={"reason_code": "SESSION_EXPIRED"},
            )
            expired_ids.append(entity.id)
        if expired_ids:
            await session.flush()
    return expired_ids
