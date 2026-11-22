"""Read-only audit endpoints (admin/auditor only)."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import UserRole
from app.db.session import get_db_session
from app.modules.audit.models import AuditLog
from app.modules.audit.service import ChainVerification, verify_chain
from app.modules.auth.deps import require_roles

router = APIRouter(prefix="/audit", tags=["audit"])

admin_or_auditor = require_roles(UserRole.PLATFORM_ADMIN, UserRole.AUDITOR)


class AuditLogResponse(BaseModel):
    """Sanitised audit entry (IDs and codes only)."""

    model_config = ConfigDict(populate_by_name=True)

    id: uuid.UUID
    sequence_number: int
    actor_type: str
    actor_id: uuid.UUID | None
    bank_id: uuid.UUID | None
    action: str
    target_type: str
    target_id: str | None
    event_metadata: dict[str, object] = Field(alias="metadata")
    ip: str | None
    user_agent: str | None
    created_at: datetime


@router.get("/logs", response_model=list[AuditLogResponse], summary="List audit entries")
async def list_logs(
    action: str | None = None,
    actor: uuid.UUID | None = None,
    target: str | None = None,
    bank_id: uuid.UUID | None = None,
    date_from: datetime | None = Query(None, alias="from"),
    date_to: datetime | None = Query(None, alias="to"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _: object = Depends(admin_or_auditor),
    session: AsyncSession = Depends(get_db_session),
) -> list[AuditLogResponse]:
    """Filter and paginate the append-only log in sequence order."""
    stmt = select(AuditLog)
    if action is not None:
        stmt = stmt.where(AuditLog.action == action)
    if actor is not None:
        stmt = stmt.where(AuditLog.actor_id == actor)
    if target is not None:
        stmt = stmt.where(AuditLog.target_id == target)
    if bank_id is not None:
        stmt = stmt.where(AuditLog.bank_id == bank_id)
    if date_from is not None:
        stmt = stmt.where(AuditLog.created_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(AuditLog.created_at <= date_to)
    stmt = stmt.order_by(AuditLog.sequence_number).limit(limit).offset(offset)

    rows = (await session.execute(stmt)).scalars().all()
    return [
        AuditLogResponse(
            id=row.id,
            sequence_number=row.sequence_number,
            actor_type=row.actor_type.value,
            actor_id=row.actor_id,
            bank_id=row.bank_id,
            action=row.action,
            target_type=row.target_type,
            target_id=row.target_id,
            event_metadata=row.event_metadata,
            ip=row.ip,
            user_agent=row.user_agent,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.get("/verify", response_model=ChainVerification, summary="Verify the audit hash chain")
async def verify(
    _: object = Depends(admin_or_auditor),
    session: AsyncSession = Depends(get_db_session),
) -> ChainVerification:
    """Report the first broken sequence number, if the chain was tampered with."""
    return await verify_chain(session)
