"""PII-free, aggregate-only operational statistics."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from statistics import median
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import UserRole
from app.db.session import get_db_session
from app.db.tenancy import platform_scope
from app.modules.audit.service import pending_outbox
from app.modules.auth.deps import AuthContext, require_roles
from app.modules.cases.models import VerificationCase
from app.modules.decisions.models import Decision
from app.modules.delivery.models import DecisionDelivery
from app.modules.review.models import ReviewTask, ReviewTaskStatus

router = APIRouter(prefix="/stats", tags=["admin-stats"])
read_roles = require_roles(UserRole.PLATFORM_ADMIN, UserRole.AUDITOR)


def filtered(
    stmt: Any, model: Any, bank_id: uuid.UUID | None, start: datetime | None, end: datetime | None
) -> Any:
    if bank_id is not None:
        stmt = stmt.where(model.bank_id == bank_id)
    if start is not None:
        stmt = stmt.where(model.created_at >= start)
    if end is not None:
        stmt = stmt.where(model.created_at <= end)
    return stmt


async def grouped(
    session: AsyncSession,
    model: Any,
    column: Any,
    bank_id: uuid.UUID | None,
    start: datetime | None,
    end: datetime | None,
) -> dict[str, int]:
    stmt = filtered(
        select(column, func.count()).select_from(model), model, bank_id, start, end
    ).group_by(column)
    rows = (await session.execute(stmt)).all()
    return {str(k.value if hasattr(k, "value") else k): int(n) for k, n in rows}


@router.get("")
async def stats(
    bank_id: uuid.UUID | None = None,
    date_from: datetime | None = Query(None, alias="from"),
    date_to: datetime | None = Query(None, alias="to"),
    auth: AuthContext = Depends(read_roles),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    with platform_scope():
        case_counts = await grouped(
            session, VerificationCase, VerificationCase.status, bank_id, date_from, date_to
        )
        decision_counts = await grouped(
            session, Decision, Decision.decision, bank_id, date_from, date_to
        )
        delivery_counts = await grouped(
            session, DecisionDelivery, DecisionDelivery.status, bank_id, date_from, date_to
        )
        review_stmt = select(ReviewTask.created_at).where(
            ReviewTask.status == ReviewTaskStatus.OPEN
        )
        if bank_id is not None:
            review_stmt = review_stmt.where(ReviewTask.bank_id == bank_id)
        if date_from is not None:
            review_stmt = review_stmt.where(ReviewTask.created_at >= date_from)
        if date_to is not None:
            review_stmt = review_stmt.where(ReviewTask.created_at <= date_to)
        opened = list((await session.scalars(review_stmt)).all())
        now = datetime.now(UTC)
        ages = [
            (now - (x.replace(tzinfo=UTC) if x.tzinfo is None else x)).total_seconds()
            for x in opened
        ]
        resolutions = await grouped(
            session, ReviewTask, ReviewTask.resolution, bank_id, date_from, date_to
        )
        duration_stmt = select(VerificationCase.created_at, Decision.created_at).join(
            Decision, Decision.case_id == VerificationCase.id
        )
        if bank_id is not None:
            duration_stmt = duration_stmt.where(VerificationCase.bank_id == bank_id)
        if date_from is not None:
            duration_stmt = duration_stmt.where(Decision.created_at >= date_from)
        if date_to is not None:
            duration_stmt = duration_stmt.where(Decision.created_at <= date_to)
        pairs = (await session.execute(duration_stmt)).all()
        seconds = []
        for created, decided in pairs:
            start = created.replace(tzinfo=UTC) if created.tzinfo is None else created
            end = decided.replace(tzinfo=UTC) if decided.tzinfo is None else decided
            seconds.append((end - start).total_seconds())
        resolution_names = {
            "APPROVED": "approved",
            "REJECTED": "rejected",
            "RESUBMISSION_REQUESTED": "resubmission_requested",
        }
        resolution_counts = {resolution_names.get(k, k.lower()): v for k, v in resolutions.items()}
        result = {
            "bank_id": str(bank_id) if bank_id else None,
            "cases_by_status": case_counts,
            "decisions_by_outcome": decision_counts,
            "manual_review_queue_size": len(opened),
            "manual_review_median_age_seconds": median(ages) if ages else None,
            "review_resolutions": resolution_counts,
            "deliveries_by_status": delivery_counts,
            "average_case_to_decision_seconds": sum(seconds) / len(seconds) if seconds else None,
        }
        outbox_pending, outbox_oldest_age = await pending_outbox(session)
        result["audit_outbox_pending"] = outbox_pending
        result["audit_outbox_oldest_age_seconds"] = round(outbox_oldest_age, 3)
        return result
