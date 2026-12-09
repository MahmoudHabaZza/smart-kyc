"""Read-only audit endpoints (admin/auditor only)."""
# mypy: disable-error-code=no-untyped-def

from __future__ import annotations

import csv
import io
import json
import uuid
from collections.abc import Iterator
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import UserRole
from app.db.session import get_db_session
from app.modules.audit.models import AuditLog
from app.modules.audit.service import ChainVerification, verify_chain
from app.modules.auth.deps import require_roles

router = APIRouter(prefix="/audit", tags=["audit"])
MAX_EXPORT_ROWS = 10_000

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


@router.get("/export", summary="Stream a bounded PII-free audit export")
async def export_logs(
    format: str = Query("json", pattern="^(json|csv)$"),
    limit: int = Query(1000, ge=1, le=MAX_EXPORT_ROWS),
    _: object = Depends(admin_or_auditor),
    session: AsyncSession = Depends(get_db_session),
) -> StreamingResponse:
    """Export identifiers and action names only; omit metadata, IP and user agent."""
    rows = (
        await session.scalars(select(AuditLog).order_by(AuditLog.sequence_number).limit(limit))
    ).all()
    records = [
        {
            "sequence_number": r.sequence_number,
            "actor_type": r.actor_type.value,
            "actor_id": str(r.actor_id) if r.actor_id else "",
            "bank_id": str(r.bank_id) if r.bank_id else "",
            "action": r.action,
            "target_type": r.target_type,
            "target_id": r.target_id or "",
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
    if format == "csv":

        def csv_rows() -> Iterator[str]:
            stream = io.StringIO()
            writer = csv.DictWriter(
                stream,
                fieldnames=list(records[0])
                if records
                else [
                    "sequence_number",
                    "actor_type",
                    "actor_id",
                    "bank_id",
                    "action",
                    "target_type",
                    "target_id",
                    "created_at",
                ],
            )
            writer.writeheader()
            yield stream.getvalue()
            stream.seek(0)
            stream.truncate(0)
            for item in records:
                writer.writerow(item)
                yield stream.getvalue()
                stream.seek(0)
                stream.truncate(0)

        return StreamingResponse(csv_rows(), media_type="text/csv")
    return StreamingResponse(
        (json.dumps(item) + "\n" for item in records), media_type="application/x-ndjson"
    )
