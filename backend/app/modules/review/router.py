"""Reviewer queue and case inspection endpoints (all routes are tenant scoped)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import blind_index
from app.core.deps import get_redis
from app.core.enums import DocumentKind, UserRole
from app.core.errors import AppError, ErrorCode
from app.core.time import as_utc
from app.db.session import get_db_session
from app.db.tenancy import tenant_scope
from app.modules.audit.service import record
from app.modules.auth.deps import AuthContext, require_roles
from app.modules.cases.models import Document, StageResult, VerificationCase
from app.modules.client.validation import normalize_name
from app.modules.decisions.models import Decision
from app.modules.documents.service import (
    DocumentAccess,
    DocumentActor,
    DocumentActorKind,
    DocumentService,
)
from app.modules.review.actions import perform_review_action
from app.modules.review.models import (
    ReviewAction,
    ReviewNotification,
    ReviewNotificationReceipt,
    ReviewOrigin,
    ReviewTask,
    ReviewTaskStatus,
)
from app.modules.scoring.models import ScoreEvaluation
from app.modules.sessions.models import VerificationSession
from app.storage.deps import get_document_store
from app.storage.service import EncryptedFileStore

router = APIRouter(prefix="/review", tags=["review"])
_REVIEWER = require_roles(UserRole.BANK_REVIEWER)
_REASON_TEXT: dict[str, dict[str, str]] = {
    "AI_PROCESSING_FAILURE": {
        "en": "Automated processing needs review",
        "ar": "تتطلب المعالجة الآلية مراجعة",
    },
    "DATA_MISMATCH": {
        "en": "Submitted details differ from the document",
        "ar": "تختلف البيانات المقدمة عن المستند",
    },
    "DATA_MISMATCH_PERSISTENT": {
        "en": "Submitted details still differ from the document",
        "ar": "ما زالت البيانات المقدمة تختلف عن المستند",
    },
    "FORGERY_SUSPECTED": {
        "en": "Document authenticity needs review",
        "ar": "تتطلب أصالة المستند مراجعة",
    },
    "LIVENESS_BORDERLINE": {
        "en": "Biometric result needs review",
        "ar": "تتطلب نتيجة التحقق الحيوي مراجعة",
    },
    "FACE_MATCH_AMBIGUOUS": {
        "en": "Face comparison needs review",
        "ar": "تتطلب مطابقة الوجه مراجعة",
    },
    "BLACKLIST_UNAVAILABLE": {
        "en": "Screening service was unavailable",
        "ar": "لم تتوفر خدمة الفحص",
    },
    "GOVERNMENT_UNAVAILABLE": {
        "en": "Registry service was unavailable",
        "ar": "لم تتوفر خدمة السجل",
    },
    "SCORE_BORDERLINE": {"en": "Decision score needs review", "ar": "تتطلب درجة القرار مراجعة"},
}
_FIELDS = ("full_name", "date_of_birth", "gender", "address", "national_id")


class ReviewActionRequest(BaseModel):
    justification: str = Field(min_length=10, max_length=1000)


class ResubmissionRequest(ReviewActionRequest):
    group: str = Field(pattern="^(id|biometric)$")


class RateLimit:
    """Shared per-reviewer request budget."""

    async def __call__(
        self,
        auth: AuthContext = Depends(_REVIEWER),
        redis: Redis = Depends(get_redis),
    ) -> None:
        key = f"review:rate:{auth.user.id}"
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, 60)
        if count > 120:
            raise AppError(ErrorCode.RATE_LIMITED, "Too many review requests.", status_code=429)


_RATE_LIMIT = RateLimit()


def _case_not_found() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, "Review case not found.", status_code=404)


def _mask_national_id(value: str) -> str:
    return f"{'*' * max(0, len(value) - 4)}{value[-4:]}"


def _compare(field: str, submitted: Any, ocr: Any) -> dict[str, Any]:
    left = "" if submitted is None else str(submitted)
    right = "" if ocr is None else str(ocr)
    if field == "full_name":
        left_norm, right_norm = normalize_name(left), normalize_name(right)
    else:
        left_norm, right_norm = left.strip().casefold(), right.strip().casefold()
    similarity = SequenceMatcher(None, left_norm, right_norm).ratio()
    return {
        "submitted": left,
        "ocr": right,
        "match": left_norm == right_norm,
        "similarity": round(similarity, 4),
        "mismatch": left_norm != right_norm,
    }


@router.get("/cases")
async def list_review_cases(
    request: Request,
    status: str = Query(default="OPEN", pattern="^(OPEN|RESOLVED)$"),
    reason_code: str | None = None,
    origin: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    search: str | None = None,
    sort: str = Query(default="created_at", pattern="^(created_at|age)$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """List a bank's review tasks without exposing unmasked identity data."""
    bank_id = auth.bank_id
    if bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    with tenant_scope(bank_id):
        query = (
            select(ReviewTask, VerificationCase, VerificationSession)
            .join(VerificationCase, VerificationCase.id == ReviewTask.case_id)
            .join(VerificationSession, VerificationSession.id == VerificationCase.session_id)
            .where(ReviewTask.status == ReviewTaskStatus(status))
        )
        if reason_code:
            query = query.where(ReviewTask.reason_codes.contains([reason_code]))
        if origin:
            query = query.where(ReviewTask.origin == origin)
        if created_from:
            query = query.where(ReviewTask.created_at >= created_from)
        if created_to:
            query = query.where(ReviewTask.created_at <= created_to)
        if search:
            if search.isdigit() and len(search) == 14:
                query = query.where(VerificationCase.national_id_blind_index == blind_index(search))
            else:
                try:
                    case_uuid = uuid.UUID(search)
                except ValueError:
                    query = query.where(VerificationSession.client_reference == search)
                else:
                    query = query.where(VerificationCase.id == case_uuid)
        ordering = desc(ReviewTask.created_at) if sort == "created_at" else ReviewTask.created_at
        rows = (await session.execute(query.order_by(ordering).offset(offset).limit(limit))).all()
        language = (
            "ar" if request.headers.get("accept-language", "").lower().startswith("ar") else "en"
        )
        items = []
        for task, case, verification_session in rows:
            codes = list(task.reason_codes)
            items.append(
                {
                    "case_id": str(case.id),
                    "client_reference": verification_session.client_reference,
                    "national_id": _mask_national_id(case.national_id),
                    "origin": task.origin.value,
                    "reason_codes": [
                        {"code": code, "text": _REASON_TEXT.get(code, {}).get(language, code)}
                        for code in codes
                    ],
                    "age_seconds": max(
                        0,
                        int((datetime.now(UTC) - as_utc(task.created_at)).total_seconds()),
                    ),
                    "created_at": task.created_at,
                }
            )
        await record(
            session,
            action="review_case_listed",
            target_type="review_queue",
            target_id=auth.user.id,
            bank_id=bank_id,
            actor_id=auth.user.id,
            metadata={"count": len(items)},
        )
        await session.commit()
    return {"items": items, "offset": offset, "limit": limit}


@router.get("/cases/{case_id}")
async def get_review_case(
    case_id: uuid.UUID,
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Return reviewer-only decrypted comparison, internal gates and telemetry."""
    bank_id = auth.bank_id
    if bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    with tenant_scope(bank_id):
        case = await session.get(VerificationCase, case_id)
        if case is None:
            raise _case_not_found()
        task = await session.scalar(select(ReviewTask).where(ReviewTask.case_id == case_id))
        if task is None:
            raise _case_not_found()
        session_row = await session.get(VerificationSession, case.session_id)
        stage_rows = list(
            (
                await session.scalars(
                    select(StageResult)
                    .where(StageResult.case_id == case_id)
                    .order_by(StageResult.created_at)
                )
            ).all()
        )
        submitted = {
            "full_name": case.full_name,
            "date_of_birth": case.date_of_birth,
            "gender": case.gender.value,
            "address": case.address,
            "national_id": case.national_id,
        }
        ocr = case.ocr_data or {}
        comparison = {field: _compare(field, submitted[field], ocr.get(field)) for field in _FIELDS}
        score = await session.scalar(
            select(ScoreEvaluation).where(ScoreEvaluation.case_id == case_id)
        )
        decision = await session.scalar(select(Decision).where(Decision.case_id == case_id))
        documents = list(
            (
                await session.scalars(
                    select(Document)
                    .where(Document.case_id == case_id)
                    .order_by(Document.created_at, Document.version)
                )
            ).all()
        )
        await record(
            session,
            action="review_case_viewed",
            target_type="verification_case",
            target_id=case.id,
            bank_id=bank_id,
            actor_id=auth.user.id,
            metadata={"reviewer_id": str(auth.user.id)},
        )
        await session.commit()
    return {
        "case_id": str(case.id),
        "client_reference": session_row.client_reference if session_row else None,
        "status": case.status.value,
        "comparison": comparison,
        "timeline": [
            {
                "stage": row.stage.value,
                "status": row.status.value,
                "score": row.score,
                "indicators": row.indicators,
                "attempt_number": row.attempt_number,
                "provider": row.provider_name,
                "started_at": row.created_at,
                "completed_at": row.created_at,
            }
            for row in stage_rows
        ],
        "score_evaluation": (
            {
                "outcome": score.outcome.value,
                "overall_score": score.overall_score,
                "component_scores": score.component_scores,
                "normalized_weights": score.normalized_weights,
                "thresholds": score.thresholds,
                "reason_codes": score.reason_codes,
            }
            if score
            else None
        ),
        "internal_gates": {
            "blacklist_status": case.blacklist_status,
            "government_status": case.government_status,
            "reason_codes": task.reason_codes,
            "decision_reason_codes": decision.reason_codes if decision else [],
        },
        "risk_indicators": score.risk_indicators if score else [],
        "documents": [
            {
                "id": str(document.id),
                "kind": document.kind.value,
                "version": document.version,
                "created_at": document.created_at,
            }
            for document in documents
        ],
        "task": {
            "id": str(task.id),
            "status": task.status.value,
            "origin": task.origin.value,
            "reason_codes": task.reason_codes,
            "resolution": task.resolution.value if task.resolution else None,
        },
        "allowed_actions": _allowed_actions(task, case),
    }


def _allowed_actions(task: Any, case: VerificationCase) -> list[str]:
    if task.status is not ReviewTaskStatus.OPEN or case.status.value != "pending_manual_review":
        return []
    actions = ["reject", "request_resubmission"]
    if (
        task.origin is ReviewOrigin.SIGNING
        or case.blacklist_status == "clear"
    ):
        actions.insert(0, "approve")
    return actions


@router.get("/cases/{case_id}/documents/{document_id}/content")
async def get_review_document_content(
    case_id: uuid.UUID,
    document_id: uuid.UUID,
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
    document_store: EncryptedFileStore = Depends(get_document_store),
) -> Response:
    """Decrypt an allowed image for review and audit access to its reviewer."""
    bank_id = auth.bank_id
    if bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    with tenant_scope(bank_id):
        case = await session.get(VerificationCase, case_id)
        document = await session.get(Document, document_id)
        if case is None or document is None or document.case_id != case.id:
            raise _case_not_found()
        if document.kind not in {
            DocumentKind.ID_FRONT,
            DocumentKind.ID_PORTRAIT,
            DocumentKind.SELFIE,
        }:
            raise _case_not_found()
        access: DocumentAccess = await DocumentService(document_store).read_content(
            session,
            document_id,
            DocumentActor(
                kind=DocumentActorKind.BANK_REVIEWER, bank_id=bank_id, actor_id=auth.user.id
            ),
        )
        await session.commit()
    return Response(
        content=access.content,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/notifications")
async def list_notifications(
    unread_only: bool = False,
    since: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Poll PII-free task notifications with reviewer-specific read state."""
    bank_id = auth.bank_id
    if bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    with tenant_scope(bank_id):
        query = (
            select(ReviewNotification, ReviewNotificationReceipt.id)
            .outerjoin(
                ReviewNotificationReceipt,
                (ReviewNotificationReceipt.notification_id == ReviewNotification.id)
                & (ReviewNotificationReceipt.user_id == auth.user.id),
            )
            .order_by(desc(ReviewNotification.created_at))
            .limit(limit)
        )
        if since:
            query = query.where(ReviewNotification.created_at >= since)
        if unread_only:
            query = query.where(ReviewNotificationReceipt.id.is_(None))
        rows = (await session.execute(query)).all()
        return {
            "items": [
                {
                    "id": str(notification.id),
                    "type": notification.type,
                    "task_id": str(notification.task_id),
                    "case_id": str(notification.case_id),
                    "origin": notification.origin.value,
                    "reason_codes": notification.reason_codes,
                    "created_at": notification.created_at,
                    "read": receipt_id is not None,
                }
                for notification, receipt_id in rows
            ]
        }


async def _mark_notification_read(
    session: AsyncSession, *, bank_id: uuid.UUID, user_id: uuid.UUID, notification_id: uuid.UUID
) -> None:
    with tenant_scope(bank_id):
        notification = await session.get(ReviewNotification, notification_id)
        if notification is None:
            raise AppError(ErrorCode.NOT_FOUND, "Notification not found.", status_code=404)
        receipt = await session.scalar(
            select(ReviewNotificationReceipt).where(
                ReviewNotificationReceipt.notification_id == notification_id,
                ReviewNotificationReceipt.user_id == user_id,
            )
        )
        if receipt is None:
            session.add(
                ReviewNotificationReceipt(
                    bank_id=bank_id,
                    notification_id=notification_id,
                    user_id=user_id,
                    read_at=datetime.now(UTC),
                )
            )
            await record(
                session,
                action="review_notification_read",
                target_type="review_notification",
                target_id=notification_id,
                bank_id=bank_id,
                actor_id=user_id,
                metadata={},
            )


@router.post("/notifications/{notification_id}/read", status_code=204)
async def mark_notification_read(
    notification_id: uuid.UUID,
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Mark one notification read for only the current reviewer."""
    if auth.bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    await _mark_notification_read(
        session, bank_id=auth.bank_id, user_id=auth.user.id, notification_id=notification_id
    )
    await session.commit()
    return Response(status_code=204)


@router.post("/notifications/read-all", status_code=204)
async def mark_all_notifications_read(
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Create read receipts for every unread notification in this bank."""
    if auth.bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    with tenant_scope(auth.bank_id):
        ids = list(
            (
                await session.scalars(
                    select(ReviewNotification.id).where(
                        ~ReviewNotification.id.in_(
                            select(ReviewNotificationReceipt.notification_id).where(
                                ReviewNotificationReceipt.user_id == auth.user.id
                            )
                        )
                    )
                )
            ).all()
        )
        for notification_id in ids:
            await _mark_notification_read(
                session,
                bank_id=auth.bank_id,
                user_id=auth.user.id,
                notification_id=notification_id,
            )
        await session.commit()
    return Response(status_code=204)


@router.get("/my-decisions")
async def reviewer_history(
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Return only this reviewer's own action records and justification."""
    if auth.bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    with tenant_scope(auth.bank_id):
        query = select(ReviewAction).where(ReviewAction.reviewer_user_id == auth.user.id)
        if created_from:
            query = query.where(ReviewAction.created_at >= created_from)
        if created_to:
            query = query.where(ReviewAction.created_at <= created_to)
        rows = list(
            (
                await session.scalars(
                    query.order_by(desc(ReviewAction.created_at)).offset(offset).limit(limit)
                )
            ).all()
        )
        return {
            "items": [
                {
                    "case_id": str(row.case_id),
                    "action": row.action,
                    "timestamp": row.created_at,
                    "outcome": row.outcome,
                    "reason_code": row.reason_code,
                    "justification": row.justification,
                }
                for row in rows
            ],
            "offset": offset,
            "limit": limit,
        }


@router.post("/cases/{case_id}/approve")
async def approve_review_case(
    case_id: uuid.UUID,
    body: ReviewActionRequest,
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Re-screen blacklist and resume the case from its persisted origin."""
    if auth.bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    result = await perform_review_action(
        session,
        bank_id=auth.bank_id,
        case_id=case_id,
        reviewer_id=auth.user.id,
        action="approve",
        justification=body.justification,
    )
    await session.commit()
    return result


@router.post("/cases/{case_id}/reject")
async def reject_review_case(
    case_id: uuid.UUID,
    body: ReviewActionRequest,
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Reject and sign a reviewer sourced decision."""
    if auth.bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    result = await perform_review_action(
        session,
        bank_id=auth.bank_id,
        case_id=case_id,
        reviewer_id=auth.user.id,
        action="reject",
        justification=body.justification,
    )
    await session.commit()
    return result


@router.post("/cases/{case_id}/request-resubmission")
async def request_case_resubmission(
    case_id: uuid.UUID,
    body: ResubmissionRequest,
    auth: AuthContext = Depends(_REVIEWER),
    _: None = Depends(_RATE_LIMIT),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Request one generic ID or biometric resubmission without retry use."""
    if auth.bank_id is None:
        raise AppError(ErrorCode.FORBIDDEN, "A bank reviewer account is required.", status_code=403)
    result = await perform_review_action(
        session,
        bank_id=auth.bank_id,
        case_id=case_id,
        reviewer_id=auth.user.id,
        action="request-resubmission",
        justification=body.justification,
        group=body.group,
    )
    await session.commit()
    return result
