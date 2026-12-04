"""Review routing, task creation and historical queue repair."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import DecisionOutcome, StageType
from app.db.tenancy import tenant_scope
from app.modules.audit.service import record
from app.modules.cases.models import StageResult, VerificationCase
from app.modules.decisions.models import Decision
from app.modules.review.models import (
    ReviewNotification,
    ReviewOrigin,
    ReviewTask,
    ReviewTaskStatus,
)

_ORIGIN_BY_STAGE = {
    **dict.fromkeys(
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
        },
        ReviewOrigin.ID,
    ),
    **dict.fromkeys(
        {
            StageType.SELFIE_UPLOAD,
            StageType.SELFIE_QUALITY,
            StageType.LIVENESS,
            StageType.FACE_MATCH,
            StageType.BIOMETRIC_RESULT,
        },
        ReviewOrigin.BIOMETRIC,
    ),
    **dict.fromkeys(
        {
            StageType.COMPLETENESS_CHECK,
            StageType.BLACKLIST_SCREENING,
            StageType.GOVERNMENT_CHECK,
            StageType.AUTOMATED_CHECKS_RESULT,
            StageType.GOVERNMENT,
            StageType.BLACKLIST,
        },
        ReviewOrigin.AUTOMATED,
    ),
}


async def derive_review_context(
    session: AsyncSession, case: VerificationCase
) -> tuple[ReviewOrigin, list[str]]:
    """Map the latest persisted stage result to a stable review origin."""
    latest = await session.scalar(
        select(StageResult)
        .where(StageResult.case_id == case.id)
        .order_by(desc(StageResult.created_at), desc(StageResult.id))
        .limit(1)
    )
    indicators: Mapping[str, Any] = latest.indicators if latest else {}
    origin = _ORIGIN_BY_STAGE.get(latest.stage, ReviewOrigin.DECISION) if latest else None
    decision = await session.scalar(select(Decision).where(Decision.case_id == case.id))
    if (
        origin is ReviewOrigin.AUTOMATED
        and latest is not None
        and latest.stage is StageType.AUTOMATED_CHECKS_RESULT
        and decision is not None
    ):
        if decision.signature_error_code is not None or (
            decision.signature is None and decision.signature_attempts > 0
        ):
            origin = ReviewOrigin.SIGNING
        elif decision.decision is DecisionOutcome.PENDING_MANUAL_REVIEW:
            origin = ReviewOrigin.DECISION
    if origin is None:
        if case.automated_current_stage:
            origin = ReviewOrigin.AUTOMATED
        elif case.biometric_current_stage:
            origin = ReviewOrigin.BIOMETRIC
        else:
            origin = ReviewOrigin.ID
    raw_codes: list[str] = []
    codes = indicators.get("outcome.error_codes")
    if isinstance(codes, list):
        raw_codes.extend(code for code in codes if isinstance(code, str))
    reason = indicators.get("outcome.reason_code")
    if isinstance(reason, str):
        raw_codes.append(reason)
    if origin is ReviewOrigin.ID and case.id_failure_codes:
        raw_codes.extend(case.id_failure_codes)
    if origin is ReviewOrigin.BIOMETRIC and case.biometric_failure_codes:
        raw_codes.extend(case.biometric_failure_codes)
    if origin in {ReviewOrigin.DECISION, ReviewOrigin.SIGNING} and decision is not None:
        raw_codes.extend(decision.reason_codes)
    reason_codes = list(dict.fromkeys(raw_codes))
    return origin, reason_codes


async def create_review_task(session: AsyncSession, case: VerificationCase) -> ReviewTask:
    """Idempotently create task and notification in the caller's transaction."""
    with tenant_scope(case.bank_id):
        task = await session.scalar(
            select(ReviewTask).where(
                ReviewTask.case_id == case.id,
                ReviewTask.status == ReviewTaskStatus.OPEN,
            )
        )
        if task is not None:
            return task
        origin, reason_codes = await derive_review_context(session, case)
        case.review_origin = origin.value
        case.review_reason_codes = reason_codes
        task = ReviewTask(
            bank_id=case.bank_id,
            case_id=case.id,
            origin=origin,
            reason_codes=reason_codes,
        )
        session.add(task)
        await session.flush()
        session.add(
            ReviewNotification(
                bank_id=case.bank_id,
                type="review_task_created",
                task_id=task.id,
                case_id=case.id,
                origin=origin,
                reason_codes=reason_codes,
            )
        )
        await record(
            session,
            action="review_task_created",
            target_type="review_task",
            target_id=task.id,
            bank_id=case.bank_id,
            metadata={"origin": origin.value, "reason_codes": reason_codes},
        )
        await session.flush()
        return task


async def backfill_pending_review_tasks(session: AsyncSession, bank_id: uuid.UUID) -> int:
    """Create any missing task for tenant cases already awaiting review."""
    with tenant_scope(bank_id):
        cases = list(
            (
                await session.scalars(
                    select(VerificationCase).where(
                        VerificationCase.status == "pending_manual_review"
                    )
                )
            ).all()
        )
        created = 0
        for case in cases:
            before = await session.scalar(
                select(ReviewTask.id).where(
                    ReviewTask.case_id == case.id,
                    ReviewTask.status == ReviewTaskStatus.OPEN,
                )
            )
            await create_review_task(session, case)
            created += before is None
        await record(
            session,
            action="review_backfill_run",
            target_type="bank",
            target_id=bank_id,
            bank_id=bank_id,
            metadata={"created_count": created, "run_at": datetime.now(UTC).isoformat()},
        )
        return created
