"""Bank provisioning and API-key lifecycle (platform-level operations)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditAction
from app.core.errors import AppError, ErrorCode
from app.core.time import as_utc
from app.modules.audit.service import record
from app.modules.banks.models import Bank, BankApiKey
from app.modules.delivery.ssrf import validate_callback_url_for_storage
from app.modules.scoring.defaults import (
    DEFAULT_APPROVAL_THRESHOLD,
    DEFAULT_BIOMETRIC_THRESHOLDS,
    DEFAULT_DECISION_THRESHOLDS,
    DEFAULT_EXTERNAL_THRESHOLDS,
    DEFAULT_HARD_RULES,
    DEFAULT_ID_VERIFICATION_THRESHOLDS,
    DEFAULT_RISK_INDICATOR_ACTIONS,
    DEFAULT_SCORING_WEIGHTS,
)
from app.modules.scoring.models import BiometricThreshold, ScoringConfig

_API_KEY_PREFIX_LENGTH = 16
_API_KEY_ENTROPY_BYTES = 32


def hash_api_key(raw_key: str) -> str:
    """Return the SHA-256 digest stored instead of a raw bank API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def api_key_prefix(raw_key: str) -> str:
    """Return the short, non-secret lookup prefix of a raw API key."""
    return raw_key[:_API_KEY_PREFIX_LENGTH]


def generate_api_key() -> str:
    """Generate a high-entropy key shown to the operator exactly once."""
    return f"bk_live_{secrets.token_urlsafe(_API_KEY_ENTROPY_BYTES)}"


def validate_https_url(value: str, field: str) -> str:
    """Require an absolute http(s) URL so the allow-list cannot be bypassed."""
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"{field} must be an absolute http(s) URL.",
            details={"errors": [{"field": field, "code": "URL_FORMAT"}]},
        )
    return value


async def create_bank(
    session: AsyncSession,
    *,
    name: str,
    code: str,
    is_active: bool = True,
    allowed_redirect_urls: list[str] | None = None,
    callback_url: str | None = None,
    default_language: str = "ar",
) -> Bank:
    """Create a bank and its default per-bank scoring configuration.

    Platform-level code must call this inside ``platform_scope()``.
    """
    if default_language not in {"ar", "en"}:
        raise AppError(ErrorCode.INVALID_LANGUAGE, "Language must be 'ar' or 'en'.")
    urls = [validate_https_url(url, "allowed_redirect_urls") for url in allowed_redirect_urls or []]
    if callback_url is not None:
        validate_callback_url_for_storage(validate_https_url(callback_url, "callback_url"))

    bank = Bank(
        name=name,
        code=code,
        is_active=is_active,
        allowed_redirect_urls=urls,
        callback_url=callback_url,
        default_language=default_language,
    )
    session.add(bank)
    await session.flush()

    session.add(
        ScoringConfig(
            bank_id=bank.id,
            weights=dict(DEFAULT_SCORING_WEIGHTS),
            approval_threshold=DEFAULT_APPROVAL_THRESHOLD,
            hard_rules=dict(DEFAULT_HARD_RULES),
            id_thresholds=dict(DEFAULT_ID_VERIFICATION_THRESHOLDS),
            external_thresholds=dict(DEFAULT_EXTERNAL_THRESHOLDS),
            decision_thresholds={
                "component_floors": dict(DEFAULT_DECISION_THRESHOLDS["component_floors"]),
                "risk_indicator_actions": dict(DEFAULT_RISK_INDICATOR_ACTIONS),
            },
            version=1,
        )
    )
    session.add(
        BiometricThreshold(
            bank_id=bank.id,
            thresholds=dict(DEFAULT_BIOMETRIC_THRESHOLDS),
        )
    )
    await session.flush()
    return bank


async def create_api_key(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    label: str = "bank-app",
    actor_id: uuid.UUID | None = None,
) -> tuple[BankApiKey, str]:
    """Persist a hashed key and return ``(row, raw_key)``; raw is shown once."""
    raw_key = generate_api_key()
    api_key = BankApiKey(
        bank_id=bank_id,
        key_prefix=api_key_prefix(raw_key),
        key_hash=hash_api_key(raw_key),
        label=label,
        is_active=True,
    )
    session.add(api_key)
    await session.flush()
    await record(
        session,
        action=AuditAction.API_KEY_CREATED,
        target_type="bank_api_key",
        target_id=api_key.id,
        bank_id=bank_id,
        actor_id=actor_id,
        metadata={"label": label},
    )
    return api_key, raw_key


async def revoke_api_key(
    session: AsyncSession, api_key_id: uuid.UUID, actor_id: uuid.UUID | None = None
) -> BankApiKey:
    """Revoke a key immediately (rotation = create new key, then revoke old)."""
    api_key = await session.get(BankApiKey, api_key_id)
    if api_key is None:
        raise AppError(ErrorCode.NOT_FOUND, "API key not found.", status_code=404)
    api_key.is_active = False
    await session.flush()
    await record(
        session,
        action=AuditAction.API_KEY_REVOKED,
        target_type="bank_api_key",
        target_id=api_key.id,
        bank_id=api_key.bank_id,
        actor_id=actor_id,
    )
    return api_key


async def rotate_api_key(
    session: AsyncSession, api_key_id: uuid.UUID, actor_id: uuid.UUID | None = None
) -> tuple[BankApiKey, str]:
    """Issue a replacement key for the same bank and revoke the old one."""
    old_key = await session.get(BankApiKey, api_key_id)
    if old_key is None:
        raise AppError(ErrorCode.NOT_FOUND, "API key not found.", status_code=404)
    new_key, raw_key = await create_api_key(
        session, bank_id=old_key.bank_id, label=old_key.label, actor_id=actor_id
    )
    await revoke_api_key(session, api_key_id, actor_id=actor_id)
    return new_key, raw_key


async def find_api_key_by_prefix(session: AsyncSession, prefix: str) -> BankApiKey | None:
    """Look up a key by its non-secret prefix (hash still must be compared)."""
    result = await session.execute(select(BankApiKey).where(BankApiKey.key_prefix == prefix))
    return result.scalar_one_or_none()


def key_hash_matches(api_key: BankApiKey, raw_key: str) -> bool:
    """Constant-time comparison of the stored digest with the presented key."""
    return hmac.compare_digest(api_key.key_hash, hash_api_key(raw_key))


def key_is_expired(api_key: BankApiKey, *, now: datetime | None = None) -> bool:
    """Whether a key has passed its optional expiry time."""
    if api_key.expires_at is None:
        return False
    return as_utc(api_key.expires_at) <= as_utc(now or datetime.now(UTC))
