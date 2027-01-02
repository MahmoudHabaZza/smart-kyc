"""Creation, canonical signing and retry of terminal decisions.

A terminal decision is never persisted as a "signed-looking" row without its
canonical payload: the signature, payload and outbox row are written in one
transaction. Manual-review and resubmission decisions remain unsigned.
"""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import (
    AuditAction,
    AuditActorType,
    DecisionOutcome,
    DecisionSource,
    StageType,
)
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.core.time import as_utc
from app.db.session import SessionFactory
from app.db.tenancy import platform_scope
from app.db.transaction import queue_after_commit
from app.modules.audit.service import record
from app.modules.banks.models import Bank
from app.modules.cases.models import StageResult, VerificationCase
from app.modules.decisions.models import Decision
from app.modules.delivery.models import (
    DecisionDelivery,
    DeliveryStatus,
    stable_delivery_id,
)
from app.modules.delivery.ssrf import validate_callback_url_for_storage
from app.modules.sessions.models import VerificationSession
from app.modules.signing.keys import get_key_ring
from app.modules.signing.payload import build_payload, canonical_json
from app.modules.signing.signer import SIGNATURE_ALGORITHM, sign_canonical_payload

log = get_logger(__name__)

SIGNED_OUTCOMES = frozenset(
    {DecisionOutcome.VERIFIED, DecisionOutcome.REJECTED, DecisionOutcome.CANCELLED}
)
_ID_STAGES = frozenset(
    {
        StageType.IMAGE_QUALITY,
        StageType.OCR,
        StageType.OCR_EXTRACTION,
        StageType.DATA_MATCH,
        StageType.DATA_COMPARISON,
        StageType.FORGERY,
        StageType.FORGERY_DETECTION,
        StageType.PORTRAIT_EXTRACTION,
        StageType.ID_RESULT,
    }
)
_BIOMETRIC_STAGES = frozenset(
    {
        StageType.SELFIE_UPLOAD,
        StageType.SELFIE_QUALITY,
        StageType.LIVENESS,
        StageType.FACE_MATCH,
        StageType.BIOMETRIC_RESULT,
    }
)
_AUTOMATED_STAGES = frozenset(
    {
        StageType.GOVERNMENT,
        StageType.BLACKLIST,
        StageType.COMPLETENESS_CHECK,
        StageType.BLACKLIST_SCREENING,
        StageType.GOVERNMENT_CHECK,
        StageType.AUTOMATED_CHECKS_RESULT,
    }
)
_RETRY_BATCH_SIZE = 50


async def _summary(session: AsyncSession, case_id: uuid.UUID | None) -> dict[str, bool]:
    """Derive non-sensitive evidence flags from clean (PASS) stage results."""
    if case_id is None:
        return {"id_document": False, "biometric": False, "automated_checks": False}
    from app.core.enums import AIStatus

    rows = (
        await session.execute(
            select(StageResult.stage, StageResult.status)
            .where(StageResult.case_id == case_id)
            .order_by(desc(StageResult.created_at))
        )
    ).all()
    results: dict[StageType, AIStatus] = {}
    for stage, status in rows:
        results.setdefault(stage, status)
    # A flag is true only when the group's terminal result stage completed and
    # passed. Earlier passing sub-stages cannot hide a later failure.
    return {
        "id_document": results.get(StageType.ID_RESULT) is AIStatus.PASS,
        "biometric": results.get(StageType.BIOMETRIC_RESULT) is AIStatus.PASS,
        "automated_checks": results.get(StageType.AUTOMATED_CHECKS_RESULT) is AIStatus.PASS,
    }


async def _audit(
    session: AsyncSession,
    *,
    action: AuditAction,
    decision: Decision,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append a PII-free decision audit event in the caller's transaction."""
    await record(
        session,
        action=action.value,
        target_type="decision",
        target_id=decision.id,
        bank_id=decision.bank_id,
        actor_type=AuditActorType.SYSTEM,
        metadata=metadata or {},
    )


async def _find_decision(
    session: AsyncSession, *, case_id: uuid.UUID | None, session_id: uuid.UUID | None
) -> Decision | None:
    """Find an existing decision without relying on the ambient tenant scope."""
    with platform_scope():
        query = select(Decision)
        if case_id is not None:
            query = query.where(Decision.case_id == case_id)
        elif session_id is not None:
            query = query.where(Decision.session_id == session_id)
        else:
            return None
        return (await session.execute(query)).scalar_one_or_none()


def _backoff_seconds(attempts: int, settings: Any) -> float:
    """Exponential backoff with bounded deterministic-range jitter."""
    delay: float = min(
        float(settings.delivery_backoff_base_seconds) * (2 ** max(0, attempts - 1)),
        float(settings.delivery_backoff_max_seconds),
    )
    jitter: float = float(random.uniform(1.0, 1.2))
    return min(delay * jitter, float(settings.delivery_backoff_max_seconds))


async def _create_delivery(session: AsyncSession, decision: Decision) -> DecisionDelivery | None:
    """Create the tenant-scoped outbox row for a newly signed decision."""
    with platform_scope():
        bank = await session.get(Bank, decision.bank_id)
    callback_url = bank.callback_url if bank is not None else None
    error_code: str | None = None
    status = DeliveryStatus.PENDING
    if not callback_url:
        error_code = ErrorCode.CALLBACK_URL_MISSING.value
        status = DeliveryStatus.PERMANENT_FAILURE
    else:
        try:
            validate_callback_url_for_storage(callback_url)
        except AppError:
            error_code = ErrorCode.CALLBACK_UNSAFE.value
            status = DeliveryStatus.PERMANENT_FAILURE
    delivery_id = stable_delivery_id(decision.id)
    existing = await session.get(DecisionDelivery, delivery_id)
    if existing is not None:
        return existing
    delivery = DecisionDelivery(
        id=delivery_id,
        bank_id=decision.bank_id,
        decision_id=decision.id,
        target_url=callback_url or "",
        status=status,
        attempts=0,
        next_attempt_at=datetime.now(UTC) if status is DeliveryStatus.PENDING else None,
        error_code=error_code,
    )
    session.add(delivery)
    await session.flush()
    if error_code is not None:
        await _audit(
            session,
            action=AuditAction.CALLBACK_URL_REJECTED,
            decision=decision,
            metadata={"error_code": error_code, "transport": "http_outbox"},
        )
    await _audit(
        session,
        action=AuditAction.DECISION_DELIVERY_QUEUED,
        decision=decision,
        metadata={
            "delivery_id": str(delivery.id),
            "transport": "http_outbox" if callback_url else "unavailable",
        },
    )
    if status is DeliveryStatus.PENDING:
        delivery_id = delivery.id

        def dispatch() -> None:
            from app.workers.hooks import enqueue_decision_delivery

            enqueue_decision_delivery(delivery_id)

        queue_after_commit(session, dispatch)
    return delivery


async def _attempt_signature(session: AsyncSession, decision: Decision) -> Decision:
    """Sign one decision and queue its delivery in the same transaction."""
    if decision.signature is not None:
        return decision
    settings = get_settings()
    now = datetime.now(UTC)
    try:
        with platform_scope():
            if decision.session_id is None and decision.case_id is not None:
                case = await session.get(VerificationCase, decision.case_id)
                if case is not None:
                    decision.session_id = case.session_id
            verification_session = await session.get(VerificationSession, decision.session_id)
        if verification_session is None:
            msg = "A terminal decision must have a verification session."
            raise RuntimeError(msg)
        nonce = decision.nonce or str(uuid.uuid4())
        decision.nonce = nonce
        decided_at = as_utc(decision.created_at) if decision.created_at else now
        kid = get_key_ring().active.kid
        payload = build_payload(
            decision_id=str(decision.id),
            session_id=str(decision.session_id),
            client_reference=verification_session.client_reference,
            bank_id=str(decision.bank_id),
            outcome=decision.decision,
            decided_at=decided_at,
            issued_at=now,
            nonce=nonce,
            kid=kid,
            reason_codes=list(decision.reason_codes),
            summary=await _summary(session, decision.case_id),
            ttl_seconds=settings.decision_ttl_seconds,
            decision_source=(
                "manual" if decision.source is DecisionSource.REVIEWER else "automated"
            ),
        )
        canonical = canonical_json(payload)
        _signed_kid, signature = sign_canonical_payload(canonical)
    except Exception as exc:
        await _handle_signature_failure(session, decision, now, exc, settings)
        return decision

    decision.payload = canonical.decode("utf-8")
    decision.signature = signature
    decision.signature_algorithm = SIGNATURE_ALGORITHM
    decision.signing_kid = kid
    decision.signed_at = now
    decision.signature_attempts += 1
    decision.signature_error_code = None
    decision.signature_next_attempt_at = None
    await _audit(
        session,
        action=AuditAction.DECISION_SIGNED,
        decision=decision,
        metadata={"kid": kid, "algorithm": SIGNATURE_ALGORITHM},
    )
    await _create_delivery(session, decision)
    return decision


async def _handle_signature_failure(
    session: AsyncSession,
    decision: Decision,
    now: datetime,
    exc: Exception,
    settings: Any,
) -> None:
    """Route signing failures without ever auto-approving a case."""
    decision.signature_attempts += 1
    decision.signature_error_code = ErrorCode.SIGNATURE_FAILURE.value
    log.warning(
        "decision.signature_failed",
        decision_id=str(decision.id),
        error_type=type(exc).__name__,
        attempts=decision.signature_attempts,
    )
    if decision.decision is DecisionOutcome.VERIFIED:
        # A verified decision cannot be delivered unsigned: downgrade to the
        # safe manual-review outcome and stop signing attempts for this row.
        decision.decision = DecisionOutcome.PENDING_MANUAL_REVIEW
        decision.reason_codes = [ErrorCode.SIGNATURE_FAILURE.value]
        decision.signature_next_attempt_at = None
        await _audit(
            session,
            action=AuditAction.SIGNATURE_FAILED,
            decision=decision,
            metadata={
                "reason_code": ErrorCode.SIGNATURE_FAILURE.value,
                "routed_to": DecisionOutcome.PENDING_MANUAL_REVIEW.value,
            },
        )
        return
    if decision.signature_attempts >= settings.signature_max_retries:
        decision.signature_error_code = ErrorCode.SIGNATURE_FAILED_PERSISTENT.value
        decision.signature_next_attempt_at = None
        await _audit(
            session,
            action=AuditAction.SIGNATURE_FAILED_PERSISTENT,
            decision=decision,
            metadata={"reason_code": ErrorCode.SIGNATURE_FAILED_PERSISTENT.value},
        )
        return
    decision.signature_next_attempt_at = now + timedelta(
        seconds=_backoff_seconds(decision.signature_attempts, settings)
    )
    await _audit(
        session,
        action=AuditAction.SIGNATURE_FAILED,
        decision=decision,
        metadata={
            "reason_code": ErrorCode.SIGNATURE_FAILURE.value,
            "attempts": decision.signature_attempts,
        },
    )


async def create_decision(
    session: AsyncSession,
    *,
    bank_id: uuid.UUID,
    outcome: DecisionOutcome,
    reason_codes: list[str] | None = None,
    breakdown: dict[str, Any] | None = None,
    case_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    source: DecisionSource = DecisionSource.AUTOMATED,
    reviewer_user_id: uuid.UUID | None = None,
) -> Decision:
    """Create one decision, signing and queueing delivery when terminal."""
    if case_id is None and session_id is None:
        msg = "A decision must reference a case or a session."
        raise ValueError(msg)
    existing = await _find_decision(session, case_id=case_id, session_id=session_id)
    if existing is not None:
        if existing.signature is None and existing.decision in SIGNED_OUTCOMES:
            # A repeated caller must not defeat backoff or the retry ceiling:
            # only the dedicated beat job may retry an already-failed row.
            eligible = (
                existing.signature_error_code != ErrorCode.SIGNATURE_FAILED_PERSISTENT.value
                and existing.signature_attempts < get_settings().signature_max_retries
                and existing.signature_next_attempt_at is not None
                and as_utc(existing.signature_next_attempt_at) <= datetime.now(UTC)
            )
            if eligible:
                await _attempt_signature(session, existing)
        return existing

    terminal = outcome in SIGNED_OUTCOMES
    decision = Decision(
        bank_id=bank_id,
        case_id=case_id,
        session_id=session_id,
        decision=outcome,
        reason_codes=list(reason_codes or []),
        breakdown=dict(breakdown or {}),
        source=source,
        reviewer_user_id=reviewer_user_id,
        nonce=str(uuid.uuid4()) if terminal else None,
        signature_attempts=0,
        signature_next_attempt_at=datetime.now(UTC) if terminal else None,
    )
    session.add(decision)
    await session.flush()
    if terminal:
        await _attempt_signature(session, decision)
    return decision


async def finalize_decision(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    bank_id: uuid.UUID,
    outcome: DecisionOutcome,
    reason_codes: list[str] | None = None,
    reviewer_user_id: uuid.UUID | None = None,
    breakdown: dict[str, Any] | None = None,
) -> Decision:
    """Create or finish one terminal decision, signing and queueing delivery."""
    if outcome not in SIGNED_OUTCOMES:
        raise ValueError("finalize_decision requires a signed terminal outcome")
    existing = await _find_decision(session, case_id=case_id, session_id=None)
    if existing is None:
        return await create_decision(
            session,
            bank_id=bank_id,
            case_id=case_id,
            outcome=outcome,
            reason_codes=reason_codes,
            breakdown=breakdown,
            source=DecisionSource.REVIEWER,
            reviewer_user_id=reviewer_user_id,
        )
    if existing.signature is not None:
        return existing
    existing.decision = outcome
    existing.reason_codes = list(reason_codes or [])
    existing.breakdown = dict(breakdown or {})
    existing.source = DecisionSource.REVIEWER
    existing.reviewer_user_id = reviewer_user_id
    existing.signature_attempts = 0
    existing.signature_next_attempt_at = datetime.now(UTC)
    existing.signature_error_code = None
    existing.nonce = str(uuid.uuid4())
    await _attempt_signature(session, existing)
    return existing


async def retry_pending_signatures() -> int:
    """Beat task: sign eligible legacy/failed terminal decisions."""
    settings = get_settings()
    handled = 0
    async with SessionFactory() as session:
        # This is a platform job: every read, signing update and commit stays in
        # one scope because the worker has no ambient bank context.
        with platform_scope():
            query = (
                select(Decision)
                .where(
                    Decision.signature.is_(None),
                    Decision.decision.in_(tuple(SIGNED_OUTCOMES)),
                    Decision.signature_next_attempt_at.is_not(None),
                    Decision.signature_next_attempt_at <= datetime.now(UTC),
                    Decision.signature_attempts < settings.signature_max_retries,
                )
                .limit(_RETRY_BATCH_SIZE)
                .with_for_update(skip_locked=True)
            )
            decisions = list((await session.scalars(query)).all())
            for decision in decisions:
                await _attempt_signature(session, decision)
                handled += 1
            await session.commit()
    return handled
