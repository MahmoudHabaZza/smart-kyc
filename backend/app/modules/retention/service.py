"""Tenant-scoped privacy retention for terminal verification cases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

import app.db.models  # noqa: F401  # Ensure all foreign-key metadata is registered in workers.
from app.core.config import get_settings
from app.core.enums import AuditActorType, DocumentStatus
from app.core.time import as_utc
from app.db.session import SessionFactory
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.service import record
from app.modules.cases.models import CaseStatus, Document, VerificationCase
from app.modules.client.correction import PersonalInfoCorrection
from app.modules.review.models import ReviewAction
from app.storage.deps import get_document_store

TOMBSTONE = "[REDACTED BY RETENTION]"
JSON_TOMBSTONE = {"redacted": True}
TERMINAL = (CaseStatus.VERIFIED, CaseStatus.REJECTED)


async def _candidate_ids(
    session: AsyncSession,
    cutoff: datetime,
    id_cutoff: datetime,
    now: datetime,
    batch_size: int,
) -> list[tuple[Any, Any]]:
    with platform_scope():
        rows = await session.execute(
            select(VerificationCase.bank_id, VerificationCase.id)
            .where(
                VerificationCase.status.in_(TERMINAL),
                or_(
                    (VerificationCase.created_at <= cutoff)
                    & (VerificationCase.pii_erased.is_(False)),
                    (VerificationCase.created_at <= id_cutoff)
                    & (VerificationCase.national_id_blind_index != ""),
                    VerificationCase.id.in_(
                        select(Document.case_id).where(
                            Document.status != DocumentStatus.DELETED,
                            Document.delete_after.is_not(None),
                            Document.delete_after <= now,
                        )
                    ),
                ),
            )
            .order_by(VerificationCase.created_at)
            .limit(batch_size)
        )
        return [(bank_id, case_id) for bank_id, case_id in rows]


async def run_retention(*, dry_run: bool = False, now: datetime | None = None) -> dict[str, int]:
    settings = get_settings()
    current = now or datetime.now(UTC)
    pii_cutoff = current - timedelta(days=settings.pii_retention_days)
    id_cutoff = current - timedelta(seconds=settings.national_id_window_seconds)
    store = get_document_store()
    counts = {"cases_erased": 0, "blind_indexes_dropped": 0, "documents_deleted": 0}

    async with SessionFactory() as session:
        candidates = await _candidate_ids(
            session, pii_cutoff, id_cutoff, current, settings.retention_batch_size
        )
    for bank_id, case_id in candidates:
        async with SessionFactory() as session:
            with tenant_scope(bank_id):
                case = await session.scalar(
                    select(VerificationCase).where(VerificationCase.id == case_id).with_for_update()
                )
                if case is None or case.status not in TERMINAL:
                    await session.rollback()
                    continue
                docs = list(
                    (
                        await session.scalars(
                            select(Document).where(
                                Document.case_id == case.id,
                                Document.status != DocumentStatus.DELETED,
                                Document.delete_after.is_not(None),
                                Document.delete_after <= current,
                            )
                        )
                    ).all()
                )
                created_at = as_utc(case.created_at)
                pii_due = created_at <= pii_cutoff and not case.pii_erased
                index_due = created_at <= id_cutoff
                if dry_run:
                    counts["documents_deleted"] += len(docs)
                    counts["cases_erased"] += int(pii_due and case.full_name != TOMBSTONE)
                    counts["blind_indexes_dropped"] += int(
                        index_due and bool(case.national_id_blind_index)
                    )
                    await session.rollback()
                    continue
                for document in docs:
                    await store.delete(document.storage_key)
                    document.status = DocumentStatus.DELETED
                if pii_due:
                    changed = case.full_name != TOMBSTONE
                    case.full_name = TOMBSTONE
                    case.date_of_birth = TOMBSTONE
                    case.address = TOMBSTONE
                    case.national_id = TOMBSTONE
                    case.ocr_data = dict(JSON_TOMBSTONE)
                    case.pii_erased = True
                    corrections = list(
                        (
                            await session.scalars(
                                select(PersonalInfoCorrection).where(
                                    PersonalInfoCorrection.case_id == case.id
                                )
                            )
                        ).all()
                    )
                    for correction in corrections:
                        correction.previous_values = dict(JSON_TOMBSTONE)
                        correction.corrected_values = dict(JSON_TOMBSTONE)
                    actions = list(
                        (
                            await session.scalars(
                                select(ReviewAction).where(ReviewAction.case_id == case.id)
                            )
                        ).all()
                    )
                    for action in actions:
                        action.justification = TOMBSTONE
                    if changed:
                        counts["cases_erased"] += 1
                        await record(
                            session,
                            action="retention_erased",
                            target_type="verification_case",
                            target_id=case.id,
                            bank_id=bank_id,
                            actor_type=AuditActorType.SYSTEM,
                            metadata={},
                        )
                if index_due and case.national_id_blind_index:
                    case.national_id_blind_index = ""
                    counts["blind_indexes_dropped"] += 1
                counts["documents_deleted"] += len(docs)
                await session.commit()

    if not dry_run:
        async with SessionFactory() as session:
            with platform_scope():
                await record(
                    session,
                    action="retention_run",
                    target_type="retention_job",
                    actor_type=AuditActorType.SYSTEM,
                    metadata=dict(counts),
                )
                await session.commit()
    return counts
