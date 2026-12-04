"""Case-scoped retry tracking and stage-result helpers."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import AIStatus, RetryStage, StageType
from app.core.errors import TenantAccessDeniedError
from app.db.repository import TenantRepository
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.cases.models import (
    CaseStageAttempt,
    CaseStatus,
    ResubmissionGroup,
    StageResult,
    VerificationCase,
)
from app.modules.cases.state_machine import assert_valid_case_transition


@asynccontextmanager
async def case_tenant_scope(
    session: AsyncSession,
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> AsyncIterator[VerificationCase]:
    """Bind a background job to the bank that owns ``case_id``.

    Celery tasks pass both identifiers explicitly. The case is loaded under
    ``platform_scope`` (its bank is not known yet), checked against the
    caller-supplied bank id, and only then used to install the tenant context.
    A mismatch fails closed with ``TenantAccessDeniedError``. ``for_update``
    serialises competing finalisation attempts on PostgreSQL.
    """
    with platform_scope():
        if for_update:
            case = (
                await session.execute(
                    select(VerificationCase).where(VerificationCase.id == case_id).with_for_update()
                )
            ).scalar_one_or_none()
        else:
            case = await session.get(VerificationCase, case_id)
    if case is None or case.bank_id != bank_id:
        raise TenantAccessDeniedError()
    with tenant_scope(case.bank_id):
        yield case


@asynccontextmanager
async def case_scope_from_case(
    session: AsyncSession,
    case_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> AsyncIterator[VerificationCase]:
    """Bind a job that only received an opaque case id to the owning tenant.

    The decision hook deliberately publishes ``case_id`` alone so no caller can
    choose a bank. The case row is loaded under the platform scope only long
    enough to discover ``bank_id``; every later read/write happens inside the
    tenant scope installed here.
    """
    with platform_scope():
        statement = select(VerificationCase).where(VerificationCase.id == case_id)
        if for_update:
            statement = statement.with_for_update()
        case = (await session.execute(statement)).scalar_one_or_none()
    if case is None:
        raise TenantAccessDeniedError()
    with tenant_scope(case.bank_id):
        yield case


async def transition_case_status(
    session: AsyncSession,
    case_id: uuid.UUID,
    target: CaseStatus,
    *,
    resubmission_group: ResubmissionGroup | None = None,
    reviewer_override: bool = False,
) -> VerificationCase:
    """Lock a case row, validate the state change and persist it.

    ``SELECT ... FOR UPDATE`` serialises competing transitions on PostgreSQL;
    the ORM version column additionally detects stale writers on any backend.
    """
    case = await TenantRepository(session, VerificationCase).get(case_id, for_update=True)
    if case is None:
        raise TenantAccessDeniedError()
    assert_valid_case_transition(case.status, target, reviewer_override=reviewer_override)
    case.status = target
    if target is CaseStatus.RESUBMISSION_REQUIRED:
        case.resubmission_group = (
            resubmission_group.value
            if resubmission_group is not None
            else ResubmissionGroup.ID.value
        )
    await session.flush()
    if target is CaseStatus.PENDING_MANUAL_REVIEW:
        from app.modules.review.service import create_review_task

        await create_review_task(session, case)
    return case


async def _attempt_row(
    session: AsyncSession, case_id: uuid.UUID, stage: RetryStage
) -> CaseStageAttempt | None:
    result = await session.execute(
        select(CaseStageAttempt).where(
            CaseStageAttempt.case_id == case_id, CaseStageAttempt.stage == stage
        )
    )
    return result.scalar_one_or_none()


async def register_failure(
    session: AsyncSession, case: VerificationCase, stage: RetryStage
) -> bool:
    """Record a recoverable failure and return ``True`` when retries are exhausted.

    With the default limit of 3, the third failure returns ``True``: the caller
    must transition the case to ``REJECTED`` with reason ``retry limit exceeded``.
    Counters are per case and per stage, so one failing stage never consumes
    another stage's allowance.
    """
    row = await _attempt_row(session, case.id, stage)
    if row is None:
        row = CaseStageAttempt(case_id=case.id, stage=stage, attempts=0)
        session.add(row)
    row.attempts += 1
    row.last_failure_at = datetime.now(UTC)
    await session.flush()
    return row.attempts >= get_settings().max_stage_attempts


async def attempts_for(session: AsyncSession, case: VerificationCase, stage: RetryStage) -> int:
    """Return the number of recorded failures for ``stage`` (0 when untouched)."""
    row = await _attempt_row(session, case.id, stage)
    return row.attempts if row is not None else 0


async def record_stage_result(
    session: AsyncSession,
    case: VerificationCase,
    stage: StageType,
    *,
    score: float,
    status: AIStatus,
    indicators: dict[str, Any],
    provider_name: str = "unknown",
    provider_version: str = "unknown",
    duration_ms: float = 0.0,
    error_code: str | None = None,
    attempt_number: int | None = None,
) -> StageResult:
    """Append a scored stage result tagged with the current attempt number."""
    retry_stage = _map_stage_to_retry(stage)
    if attempt_number is None:
        attempt_number = max(await attempts_for(session, case, retry_stage), 1)
    result = StageResult(
        case_id=case.id,
        stage=stage,
        score=score,
        status=status,
        indicators=indicators,
        attempt_number=attempt_number,
        provider_name=provider_name,
        provider_version=provider_version,
        duration_ms=duration_ms,
        error_code=error_code,
    )
    session.add(result)
    await session.flush()
    return result


def _map_stage_to_retry(stage: StageType) -> RetryStage:
    """Map a scored stage to the retry counter it consumes (if any)."""
    mapping = {
        StageType.FILE_UPLOAD: RetryStage.FILE_UPLOAD,
        StageType.IMAGE_QUALITY: RetryStage.IMAGE_QUALITY,
        StageType.OCR: RetryStage.OCR,
        StageType.OCR_EXTRACTION: RetryStage.OCR,
        StageType.DATA_MATCH: RetryStage.DATA_CORRECTION,
        StageType.DATA_COMPARISON: RetryStage.DATA_CORRECTION,
        StageType.FORGERY_DETECTION: RetryStage.IMAGE_QUALITY,
        StageType.PORTRAIT_EXTRACTION: RetryStage.IMAGE_QUALITY,
        StageType.ID_RESULT: RetryStage.FILE_UPLOAD,
        StageType.SELFIE_UPLOAD: RetryStage.SELFIE_UPLOAD,
        StageType.SELFIE_QUALITY: RetryStage.SELFIE_QUALITY,
        StageType.LIVENESS: RetryStage.LIVENESS_FACE_MATCH,
        StageType.FACE_MATCH: RetryStage.LIVENESS_FACE_MATCH,
    }
    return mapping.get(stage, RetryStage.FILE_UPLOAD)
