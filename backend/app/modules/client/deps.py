"""Client-token dependency with lazy session-expiry enforcement."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditAction, AuditActorType
from app.core.errors import AppError, ErrorCode
from app.core.time import as_utc
from app.db.session import get_db_session
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.service import record
from app.modules.client.security import decode_client_token
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.modules.sessions.state_machine import transition_session

bearer_scheme = HTTPBearer(auto_error=False)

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


@dataclass(frozen=True)
class ClientContext:
    """The DB-loaded session; tenant scope is active while the dependency lives."""

    verification_session: VerificationSession


async def get_client_session_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_db_session),
) -> AsyncIterator[ClientContext]:
    """Resolve the client JWT, expire stale sessions lazily and set tenancy."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "Client credentials are required.",
            status_code=401,
        )
    payload = decode_client_token(credentials.credentials)
    with platform_scope():
        entity = await session.get(VerificationSession, payload.session_id)
    if entity is None:
        raise AppError(
            ErrorCode.SESSION_INVALID,
            "The verification session does not exist.",
            status_code=404,
        )

    if as_utc(entity.expires_at) <= datetime.now(UTC) and entity.status in _ACTIVE_STATUSES:
        with platform_scope():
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
            await session.commit()
        raise AppError(
            ErrorCode.SESSION_EXPIRED,
            "The verification session has expired.",
            status_code=409,
        )

    with tenant_scope(entity.bank_id):
        yield ClientContext(verification_session=entity)
