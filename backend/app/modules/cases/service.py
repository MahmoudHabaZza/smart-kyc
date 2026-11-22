"""Case-scoped retry tracking and stage-result helpers."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import AIStatus, RetryStage, StageType
from app.modules.cases.models import CaseStageAttempt, StageResult, VerificationCase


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
) -> StageResult:
    """Append a scored stage result tagged with the current attempt number."""
    retry_stage = _map_stage_to_retry(stage)
    attempt_number = max(await attempts_for(session, case, retry_stage), 1)
    result = StageResult(
        case_id=case.id,
        stage=stage,
        score=score,
        status=status,
        indicators=indicators,
        attempt_number=attempt_number,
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
        StageType.DATA_MATCH: RetryStage.DATA_CORRECTION,
        StageType.SELFIE_QUALITY: RetryStage.SELFIE_QUALITY,
        StageType.LIVENESS: RetryStage.LIVENESS_FACE_MATCH,
        StageType.FACE_MATCH: RetryStage.LIVENESS_FACE_MATCH,
    }
    return mapping.get(stage, RetryStage.FILE_UPLOAD)
