"""API-key authentication for bank apps.

The key prefix selects the row, the hash is compared in constant time, and the
tenant bank is taken from that row — never from client input. Keys are rate
limited per key id; failures are audited with a stable error code.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import NoReturn

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_redis
from app.core.enums import AuditAction, AuditActorType
from app.core.errors import AppError, ErrorCode
from app.core.rate_limit import FixedWindowLimiter
from app.db.session import get_db_session
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.service import record_request
from app.modules.banks.models import Bank
from app.modules.banks.service import (
    api_key_prefix,
    find_api_key_by_prefix,
    key_hash_matches,
    key_is_expired,
)


@dataclass(frozen=True)
class BankAppContext:
    """Authenticated bank and the key used for this request."""

    bank: Bank
    api_key_id: uuid.UUID


def get_api_key_limiter(redis: Redis = Depends(get_redis)) -> FixedWindowLimiter:
    """Build the per-key rate limiter from settings."""
    settings = get_settings()
    return FixedWindowLimiter(
        redis,
        namespace="bank-api-key",
        max_hits=settings.api_key_max_requests,
        window_seconds=settings.api_key_rate_window_seconds,
    )


async def _fail(
    session: AsyncSession,
    request: Request,
    *,
    code: ErrorCode,
    message: str,
    status_code: int,
    bank_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
) -> NoReturn:
    """Audit a failed key use, commit the audit and raise the stable error."""
    await record_request(
        session,
        request,
        action=AuditAction.API_KEY_USED_FAILED,
        target_type="bank_api_key",
        target_id=api_key_id,
        bank_id=bank_id,
        actor_type=AuditActorType.BANK_APP,
        actor_id=api_key_id,
        metadata={"reason_code": code.value},
    )
    await session.commit()
    raise AppError(code, message, status_code=status_code)


async def get_bank_app_context(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    limiter: FixedWindowLimiter = Depends(get_api_key_limiter),
) -> AsyncIterator[BankAppContext]:
    """Authenticate ``X-API-Key`` and bind tenant context to the key's bank."""
    raw_key = request.headers.get("X-API-Key")
    if not raw_key:
        raise AppError(
            ErrorCode.BANK_API_KEY_INVALID,
            "A bank API key is required.",
            status_code=401,
        )

    api_key = await find_api_key_by_prefix(session, api_key_prefix(raw_key))
    if api_key is None or not key_hash_matches(api_key, raw_key):
        await _fail(
            session,
            request,
            code=ErrorCode.BANK_API_KEY_INVALID,
            message="The bank API key is invalid.",
            status_code=401,
            bank_id=api_key.bank_id if api_key is not None else None,
            api_key_id=api_key.id if api_key is not None else None,
        )
    if not api_key.is_active or key_is_expired(api_key):
        await _fail(
            session,
            request,
            code=ErrorCode.BANK_API_KEY_REVOKED,
            message="The bank API key is revoked or expired.",
            status_code=401,
            bank_id=api_key.bank_id,
            api_key_id=api_key.id,
        )

    with platform_scope():
        bank = await session.get(Bank, api_key.bank_id)
    if bank is None or not bank.is_active:
        await _fail(
            session,
            request,
            code=ErrorCode.BANK_INACTIVE,
            message="This bank is not active.",
            status_code=403,
            bank_id=api_key.bank_id,
            api_key_id=api_key.id,
        )

    if not await limiter.allow(str(api_key.id)):
        await _fail(
            session,
            request,
            code=ErrorCode.RATE_LIMITED,
            message="Too many requests for this API key.",
            status_code=429,
            bank_id=api_key.bank_id,
            api_key_id=api_key.id,
        )

    api_key.last_used_at = datetime.now(UTC)
    await session.flush()
    with tenant_scope(bank.id):
        yield BankAppContext(bank=bank, api_key_id=api_key.id)
