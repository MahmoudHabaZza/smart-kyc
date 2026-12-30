"""HTTP delivery state machine for the signed-decision outbox.

Never log the payload, headers or response body. Only stable ids, statuses,
counts and status codes are recorded.
"""

from __future__ import annotations

import json
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import AuditAction, AuditActorType
from app.core.errors import ErrorCode
from app.core.logging import get_logger
from app.core.time import as_utc
from app.db.session import SessionFactory
from app.db.tenancy import platform_scope
from app.modules.audit.service import record
from app.modules.decisions.models import Decision
from app.modules.delivery.models import DecisionDelivery, DeliveryStatus
from app.modules.delivery.ssrf import UnsafeCallbackError, resolve_callback_target
from app.modules.signing.payload import iso_utc, parse_expires_at
from app.modules.signing.signer import encode_signature

log = get_logger(__name__)
_CLAIM_BATCH_SIZE = 50
_TERMINAL_STATUSES = frozenset(
    {DeliveryStatus.SENT, DeliveryStatus.PERMANENT_FAILURE, DeliveryStatus.EXPIRED}
)
_RETRYABLE_4XX = frozenset({408, 429})


def _backoff_seconds(attempts: int, settings: Any) -> float:
    """Exponential backoff with jitter after attempt ``attempts``."""
    delay: float = min(
        float(settings.delivery_backoff_base_seconds) * (2 ** max(0, attempts - 1)),
        float(settings.delivery_backoff_max_seconds),
    )
    jitter: float = float(random.uniform(1.0, 1.2))
    return min(delay * jitter, float(settings.delivery_backoff_max_seconds))


def _is_permanent(status_code: int) -> bool:
    """3xx (redirects are never followed) and most 4xx are permanent."""
    return status_code not in _RETRYABLE_4XX and 300 <= status_code < 500


async def _audit(
    session: AsyncSession,
    *,
    action: AuditAction,
    delivery: DecisionDelivery,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append a delivery event without request/response content."""
    await record(
        session,
        action=action.value,
        target_type="decision_delivery",
        target_id=delivery.id,
        bank_id=delivery.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata=metadata or {},
    )


async def send_one_delivery(session: AsyncSession, delivery_id: uuid.UUID) -> bool:
    """Send one claimed delivery and update its state; returns success.

    The delivery worker is a platform job: it owns both tenant rows for the
    lifetime of the transaction, so every read, update and audit append stays
    inside one explicit platform scope.
    """
    settings = get_settings()
    with platform_scope():
        now = datetime.now(UTC)
        delivery = await session.get(DecisionDelivery, delivery_id, with_for_update=True)
        if delivery is None or delivery.status in _TERMINAL_STATUSES:
            return False
        decision = await session.get(Decision, delivery.decision_id)
        if decision is None or decision.signature is None or not decision.payload:
            delivery.status = DeliveryStatus.PERMANENT_FAILURE
            delivery.error_code = ErrorCode.SIGNATURE_FAILURE.value
            delivery.next_attempt_at = None
            await _audit(
                session,
                action=AuditAction.DECISION_DELIVERY_PERMANENT_FAILURE,
                delivery=delivery,
                metadata={"reason_code": ErrorCode.SIGNATURE_FAILURE.value},
            )
            return False
        expiry = parse_expires_at(json.loads(decision.payload)) if decision.payload else None
        if expiry is not None and now > as_utc(expiry):
            delivery.status = DeliveryStatus.EXPIRED
            delivery.next_attempt_at = None
            delivery.error_code = ErrorCode.SESSION_EXPIRED.value
            await _audit(
                session,
                action=AuditAction.DECISION_DELIVERY_EXPIRED,
                delivery=delivery,
                metadata={"reason_code": ErrorCode.SESSION_EXPIRED.value},
            )
            return False

        delivery.attempts += 1
        try:
            target = resolve_callback_target(delivery.target_url)
        except UnsafeCallbackError as exc:
            delivery.status = DeliveryStatus.PERMANENT_FAILURE
            delivery.error_code = ErrorCode.CALLBACK_UNSAFE.value
            delivery.next_attempt_at = None
            await _audit(
                session,
                action=AuditAction.CALLBACK_URL_REJECTED,
                delivery=delivery,
                metadata={"reason_code": ErrorCode.CALLBACK_UNSAFE.value},
            )
            await _audit(
                session,
                action=AuditAction.DECISION_DELIVERY_PERMANENT_FAILURE,
                delivery=delivery,
                metadata={"reason_code": ErrorCode.CALLBACK_UNSAFE.value},
            )
            log.warning("delivery.unsafe_target", delivery_id=str(delivery.id), reason=str(exc))
            return False

        headers = {
            "Host": target.host_header,
            "Content-Type": "application/json",
            "X-EKYC-Decision-Id": str(decision.id),
            # Stable per decision: a replay of the same decision must not create
            # a second bank-side record, even when the outbox retries.
            "X-EKYC-Delivery-Id": str(delivery.id),
            "X-EKYC-Timestamp": iso_utc(now),
            "X-EKYC-Kid": decision.signing_kid or "",
            "X-EKYC-Signature": encode_signature(decision.signature),
            "X-EKYC-Nonce": decision.nonce or "",
        }
        extensions = {"sni_hostname": target.host} if target.scheme == "https" else None
        status_code: int | None = None
        success = False
        try:
            # The URL host is the validated IP; Host/SNI preserve the bank's name.
            async with httpx.AsyncClient(
                follow_redirects=False,
                trust_env=False,
                timeout=settings.delivery_timeout_seconds,
            ) as client:
                response = await client.post(
                    target.send_url,
                    content=decision.payload.encode("utf-8"),
                    headers=headers,
                    extensions=extensions,
                )
            status_code = response.status_code
            success = 200 <= status_code < 300
        except (httpx.HTTPError, OSError) as exc:
            log.warning(
                "delivery.transport_failed",
                delivery_id=str(delivery.id),
                error_type=type(exc).__name__,
            )

        await _audit(
            session,
            action=AuditAction.DECISION_DELIVERY_ATTEMPTED,
            delivery=delivery,
            metadata={"attempt": delivery.attempts, "status_code": status_code},
        )
        delivery.last_status_code = status_code
        if success:
            delivery.status = DeliveryStatus.SENT
            delivery.next_attempt_at = None
            delivery.error_code = None
            delivery.sent_at = datetime.now(UTC)
            decision.delivered_at = delivery.sent_at
            await _audit(
                session,
                action=AuditAction.DECISION_DELIVERED,
                delivery=delivery,
                metadata={"status_code": status_code, "attempts": delivery.attempts},
            )
            return True

        permanent = status_code is not None and _is_permanent(status_code)
        exhausted = delivery.attempts >= settings.delivery_max_attempts
        expired = delivery.created_at is not None and datetime.now(UTC) - as_utc(
            delivery.created_at
        ) >= timedelta(seconds=settings.delivery_max_age_seconds)
        if permanent or exhausted or expired:
            if expired and not permanent:
                delivery.status = DeliveryStatus.EXPIRED
                delivery.error_code = ErrorCode.SESSION_EXPIRED.value
            elif permanent:
                delivery.status = DeliveryStatus.PERMANENT_FAILURE
                delivery.error_code = ErrorCode.CALLBACK_FAILED.value
            else:
                # A transient response remains retryable until this attempt has
                # consumed the configured retry budget. At that point the
                # outbox row is terminal and must be eligible for requeue.
                delivery.status = DeliveryStatus.PERMANENT_FAILURE
                delivery.error_code = ErrorCode.CALLBACK_FAILED.value
            delivery.next_attempt_at = None
            await _audit(
                session,
                action=(
                    AuditAction.DECISION_DELIVERY_EXPIRED
                    if delivery.status is DeliveryStatus.EXPIRED
                    else AuditAction.DECISION_DELIVERY_PERMANENT_FAILURE
                    if delivery.status is DeliveryStatus.PERMANENT_FAILURE
                    else AuditAction.DECISION_DELIVERY_FAILED
                ),
                delivery=delivery,
                metadata={
                    "reason_code": delivery.error_code,
                    "status_code": status_code,
                    "attempts": delivery.attempts,
                },
            )
            return False

        delivery.status = DeliveryStatus.FAILED
        delivery.error_code = ErrorCode.CALLBACK_FAILED.value
        delivery.next_attempt_at = datetime.now(UTC) + timedelta(
            seconds=_backoff_seconds(delivery.attempts, settings)
        )
        await _audit(
            session,
            action=AuditAction.DECISION_DELIVERY_FAILED,
            delivery=delivery,
            metadata={
                "reason_code": delivery.error_code,
                "status_code": status_code,
                "attempts": delivery.attempts,
                "next_attempt": True,
            },
        )
        return False


async def deliver_one(delivery_id: uuid.UUID) -> bool:
    """Own transaction for one delivery, used by fast path and beat retries."""
    async with SessionFactory() as session:
        # The tenant-scoped delivery row stays dirty until commit. On
        # PostgreSQL the audit outbox defers its flush, so the commit itself
        # must run inside platform scope or the tenant write guard rejects it.
        with platform_scope():
            result = await send_one_delivery(session, delivery_id)
            await session.commit()
        return result


async def claim_and_deliver_due() -> int:
    """Beat task: claim due rows atomically, then send outside the claim lock.

    A worker that dies after claiming a row leaves it in ``processing``. Such
    rows become eligible again after a lease derived from the HTTP timeout, so
    a crash cannot strand a signed decision.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    lease_seconds = max(float(settings.delivery_timeout_seconds) * 4.0, 30.0)
    stale_before = now - timedelta(seconds=lease_seconds)
    claimed: list[uuid.UUID] = []
    async with SessionFactory() as session:
        with platform_scope():
            query = (
                select(DecisionDelivery)
                .where(
                    or_(
                        and_(
                            DecisionDelivery.status.in_(
                                (DeliveryStatus.PENDING, DeliveryStatus.FAILED)
                            ),
                            DecisionDelivery.next_attempt_at.is_not(None),
                            DecisionDelivery.next_attempt_at <= now,
                        ),
                        and_(
                            DecisionDelivery.status == DeliveryStatus.PROCESSING,
                            DecisionDelivery.updated_at <= stale_before,
                        ),
                    )
                )
                .limit(_CLAIM_BATCH_SIZE)
                .with_for_update(skip_locked=True)
            )
            rows = list((await session.scalars(query)).all())
            for row in rows:
                if row.status is DeliveryStatus.PROCESSING:
                    row.status = DeliveryStatus.FAILED
                    row.error_code = ErrorCode.CALLBACK_FAILED.value
                    row.next_attempt_at = now
                    await _audit(
                        session,
                        action=AuditAction.DECISION_DELIVERY_FAILED,
                        delivery=row,
                        metadata={
                            "reason_code": ErrorCode.CALLBACK_FAILED.value,
                            "recovered_from": "processing",
                        },
                    )
                row.status = DeliveryStatus.PROCESSING
                claimed.append(row.id)
            await session.commit()
    for delivery_id in claimed:
        await deliver_one(delivery_id)
    return len(claimed)
