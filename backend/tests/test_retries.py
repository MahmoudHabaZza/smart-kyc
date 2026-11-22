"""Per-stage retry counters and immutable stage-result history."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.crypto import blind_index
from app.core.enums import AIStatus, Gender, RetryStage, StageType
from app.db.repository import TenantRepository
from app.db.tenancy import tenant_scope
from app.modules.cases.models import StageResult, VerificationCase
from app.modules.cases.service import attempts_for, record_stage_result, register_failure
from app.modules.sessions.models import VerificationSession


@pytest.fixture
async def case_in_bank_a(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> dict[str, Any]:
    bank_id = seeded["bank_a"]
    national_id = "10000000000001"
    session_entity = VerificationSession(
        id=uuid.uuid4(),
        bank_id=bank_id,
        token_hash=hashlib.sha256(b"retry-token").hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    case = VerificationCase(
        id=uuid.uuid4(),
        bank_id=bank_id,
        session_id=session_entity.id,
        full_name="Retry Tester",
        date_of_birth="1995-05-01",
        address="Cairo",
        national_id=national_id,
        national_id_blind_index=blind_index(national_id),
        gender=Gender.MALE,
    )
    async with session_factory() as session:
        with tenant_scope(bank_id):
            session.add_all([session_entity, case])
            await session.commit()
    return {"bank_id": bank_id, "case_id": case.id}


async def test_third_failure_exhausts_only_that_stages_allowance(
    session_factory: async_sessionmaker[AsyncSession], case_in_bank_a: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with tenant_scope(case_in_bank_a["bank_id"]):
            case = await TenantRepository(session, VerificationCase).get(case_in_bank_a["case_id"])
            assert case is not None

            outcomes = [
                await register_failure(session, case, RetryStage.FILE_UPLOAD) for _ in range(3)
            ]
            assert outcomes == [False, False, True]
            assert await attempts_for(session, case, RetryStage.FILE_UPLOAD) == 3
            assert await attempts_for(session, case, RetryStage.OCR) == 0

            assert await register_failure(session, case, RetryStage.OCR) is False
            assert await attempts_for(session, case, RetryStage.OCR) == 1
            await session.commit()


async def test_stage_results_keep_history_with_attempt_numbers(
    session_factory: async_sessionmaker[AsyncSession], case_in_bank_a: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with tenant_scope(case_in_bank_a["bank_id"]):
            case = await TenantRepository(session, VerificationCase).get(case_in_bank_a["case_id"])
            assert case is not None

            first = await record_stage_result(
                session,
                case,
                StageType.IMAGE_QUALITY,
                score=0.95,
                status=AIStatus.PASS,
                indicators={"sharpness": 0.9},
            )
            await register_failure(session, case, RetryStage.IMAGE_QUALITY)
            second = await record_stage_result(
                session,
                case,
                StageType.IMAGE_QUALITY,
                score=0.55,
                status=AIStatus.REVIEW,
                indicators={"sharpness": 0.5},
            )
            await session.commit()

    assert first.attempt_number == 1
    assert second.attempt_number == 1  # the failed attempt is recorded once
    assert first.score == 0.95 and second.score == 0.55
    assert first.indicators == {"sharpness": 0.9}

    async with session_factory() as session:
        with tenant_scope(case_in_bank_a["bank_id"]):
            count = await session.scalar(
                select(func.count()).select_from(StageResult).where(StageResult.case_id == case.id)
            )
    assert count == 2
