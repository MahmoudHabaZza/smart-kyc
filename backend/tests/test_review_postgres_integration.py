"""Compose PostgreSQL integration coverage for real reviewer row locks."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.enums import UserRole
from app.core.errors import AppError
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.auth.models import User
from app.modules.banks.service import create_bank
from app.modules.cases.models import CaseStatus
from app.modules.decisions.models import Decision
from app.modules.delivery.models import DecisionDelivery
from app.modules.review.models import (
    ReviewNotification,
    ReviewOrigin,
    ReviewTask,
)
from tests.test_step6_pipeline import _seed_case

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
        reason="set RUN_POSTGRES_INTEGRATION=1 inside Compose",
    ),
]


@pytest_asyncio.fixture
async def postgres_review_case() -> AsyncIterator[dict[str, Any]]:
    database_url = os.environ["DATABASE_URL"]
    engine = create_async_engine(database_url, pool_size=5, max_overflow=5)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    suffix = uuid.uuid4().hex
    bank = None
    try:
        async with factory() as session:
            with platform_scope():
                bank = await create_bank(
                    session,
                    name=f"Concurrency {suffix}",
                    code=f"C{suffix[:12]}",
                )
                reviewers = [
                    User(
                        bank_id=bank.id,
                        email=f"reviewer-{suffix}-{n}@example.test",
                        full_name=f"Reviewer {n}",
                        password_hash="integration-test-only",
                        role=UserRole.BANK_REVIEWER,
                    )
                    for n in (1, 2)
                ]
                session.add_all(reviewers)
                await session.commit()

        case = await _seed_case(factory, bank.id, national_id="12345678901234")
        async with factory() as session:
            with tenant_scope(bank.id):
                stored = await session.get(type(case), case.id)
                assert stored is not None
                stored.status = CaseStatus.PENDING_MANUAL_REVIEW
                stored.review_origin = ReviewOrigin.DECISION.value
                stored.automated_current_stage = None
                stored.blacklist_status = "clear"
                task = ReviewTask(
                    bank_id=bank.id,
                    case_id=case.id,
                    origin=ReviewOrigin.DECISION,
                    reason_codes=["INTEGRATION_TEST"],
                )
                session.add(task)
                await session.flush()
                session.add(
                    ReviewNotification(
                        bank_id=bank.id,
                        type="review_task_created",
                        task_id=task.id,
                        case_id=case.id,
                        origin=ReviewOrigin.DECISION,
                        reason_codes=["INTEGRATION_TEST"],
                    )
                )
                await session.commit()

        yield {
            "bank_id": bank.id,
            "case_id": case.id,
            "reviewer_ids": [reviewer.id for reviewer in reviewers],
            "factory": factory,
        }
    finally:
        if bank is not None:
            async with factory() as session:
                with platform_scope():
                    existing = await session.get(type(bank), bank.id)
                    if existing is not None:
                        await session.delete(existing)
                        await session.commit()
        await engine.dispose()


async def _approve(
    factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
    reviewer_id: uuid.UUID,
) -> str:
    from app.modules.review.actions import perform_review_action

    async with factory() as session:
        try:
            await perform_review_action(
                session,
                bank_id=bank_id,
                case_id=case_id,
                reviewer_id=reviewer_id,
                action="approve",
                justification="Integration reviewer approval is authorized.",
            )
            await session.commit()
            return "approved"
        except AppError as exc:
            await session.rollback()
            if exc.status_code == 409:
                return "conflict"
            raise


async def _counts(
    factory: async_sessionmaker[AsyncSession], bank_id: uuid.UUID, case_id: uuid.UUID
) -> tuple[int, int]:
    async with factory() as session:
        with tenant_scope(bank_id):
            decisions = await session.scalar(
                select(func.count()).select_from(Decision).where(Decision.case_id == case_id)
            )
            deliveries = await session.scalar(
                select(func.count())
                .select_from(DecisionDelivery)
                .join(Decision, Decision.id == DecisionDelivery.decision_id)
                .where(Decision.case_id == case_id)
            )
    return int(decisions or 0), int(deliveries or 0)


@pytest.mark.asyncio
async def test_postgres_concurrent_reviewers_create_one_decision_and_delivery(
    postgres_review_case: dict[str, Any],
) -> None:
    bank_id = postgres_review_case["bank_id"]
    case_id = postgres_review_case["case_id"]
    reviewer_a, reviewer_b = postgres_review_case["reviewer_ids"]
    outcomes = await asyncio.gather(
        _approve(postgres_review_case["factory"], bank_id, case_id, reviewer_a),
        _approve(postgres_review_case["factory"], bank_id, case_id, reviewer_b),
    )
    assert sorted(outcomes) == ["approved", "conflict"]
    assert await _counts(postgres_review_case["factory"], bank_id, case_id) == (1, 1)


@pytest.mark.asyncio
async def test_postgres_same_reviewer_double_submit_is_idempotent(
    postgres_review_case: dict[str, Any],
) -> None:
    bank_id = postgres_review_case["bank_id"]
    case_id = postgres_review_case["case_id"]
    reviewer_id = postgres_review_case["reviewer_ids"][0]
    outcomes = await asyncio.gather(
        _approve(postgres_review_case["factory"], bank_id, case_id, reviewer_id),
        _approve(postgres_review_case["factory"], bank_id, case_id, reviewer_id),
    )
    assert outcomes == ["approved", "approved"]
    assert await _counts(postgres_review_case["factory"], bank_id, case_id) == (1, 1)
