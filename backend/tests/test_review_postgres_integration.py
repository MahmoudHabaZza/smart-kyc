"""Compose PostgreSQL integration coverage for real reviewer row locks."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.enums import UserRole
from app.core.errors import AppError
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit import service as audit_service
from app.modules.audit.models import AuditLog, AuditOutbox
from app.modules.audit.service import drain_outbox, record, verify_chain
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
    base_url = make_url(os.environ["DATABASE_URL"])
    admin_url = base_url.set(database="postgres")
    database_name = f"review_race_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(
        host=admin_url.host,
        port=admin_url.port or 5432,
        user=admin_url.username,
        password=admin_url.password,
        database=admin_url.database,
    )
    await admin.execute(f'CREATE DATABASE "{database_name}"')
    test_url = base_url.set(database=database_name)
    child_env = os.environ.copy()
    child_env["DATABASE_URL"] = test_url.render_as_string(hide_password=False)
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            env=child_env,
            check=True,
        )
    except BaseException:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database_name}"')
        await admin.close()
        raise

    engine = create_async_engine(test_url, pool_size=5, max_overflow=5)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    suffix = uuid.uuid4().hex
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
        await engine.dispose()
        await admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = $1 AND pid <> pg_backend_pid()",
            database_name,
        )
        await admin.execute(f'DROP DATABASE IF EXISTS "{database_name}"')
        await admin.close()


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


@pytest.mark.asyncio
async def test_postgres_twenty_concurrent_audit_appends_with_small_pool(
    postgres_review_case: dict[str, Any],
) -> None:
    base_factory = postgres_review_case["factory"]
    base_engine = base_factory.kw["bind"]
    engine = create_async_engine(
        base_engine.url,
        pool_size=2,
        max_overflow=0,
        pool_timeout=5,
        hide_parameters=True,
    )
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    bank_id = postgres_review_case["bank_id"]

    async def append_one() -> None:
        async with factory() as session:
            await record(
                session,
                action="integration_concurrent_audit_append",
                target_type="integration_probe",
                bank_id=bank_id,
                target_id=uuid.uuid4(),
            )
            await session.commit()

    try:
        await asyncio.wait_for(asyncio.gather(*(append_one() for _ in range(20))), timeout=30)
        assert await drain_outbox(factory) == 20
        async with factory() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "integration_concurrent_audit_append")
            )
            result = await verify_chain(session)
        assert count == 20
        assert result.valid
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_audit_outbox_rolls_back_and_chainer_crash_is_atomic(
    postgres_review_case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = next(
        value for value in postgres_review_case.values() if isinstance(value, async_sessionmaker)
    )
    async with factory() as session:
        await record(session, action="integration_outbox_rollback", target_type="test")
        await session.rollback()
    async with factory() as session:
        rolled_back = await session.scalar(
            select(func.count())
            .select_from(AuditOutbox)
            .where(AuditOutbox.action == "integration_outbox_rollback")
        )
    assert rolled_back == 0

    async with factory() as session:
        for _ in range(3):
            await record(session, action="integration_outbox_crash", target_type="test")
        await session.commit()

    original = audit_service.hash_of_entry_with_prev
    calls = 0

    def fail_second(entry: AuditLog, prev_hash: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("simulated chainer crash")
        return original(entry, prev_hash)

    monkeypatch.setattr(audit_service, "hash_of_entry_with_prev", fail_second)
    with pytest.raises(RuntimeError, match="simulated chainer crash"):
        await drain_outbox(factory)
    monkeypatch.setattr(audit_service, "hash_of_entry_with_prev", original)

    async with factory() as session:
        remaining = await session.scalar(
            select(func.count())
            .select_from(AuditOutbox)
            .where(AuditOutbox.action == "integration_outbox_crash")
        )
        chained_before = await session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "integration_outbox_crash")
        )
    assert remaining == 3
    assert chained_before == 0
    assert await drain_outbox(factory) == 3
    assert await drain_outbox(factory) == 0
    async with factory() as session:
        result = await verify_chain(session)
    assert result.valid


@pytest.mark.asyncio
async def test_postgres_idle_transaction_timeout_releases_orphan_backend(
    postgres_review_case: dict[str, Any],
) -> None:
    base_factory = postgres_review_case["factory"]
    base_engine = base_factory.kw["bind"]
    engine = create_async_engine(
        base_engine.url,
        pool_size=1,
        max_overflow=0,
        pool_timeout=5,
        hide_parameters=True,
        connect_args={"server_settings": {"idle_in_transaction_session_timeout": "1000"}},
    )
    connection = await engine.connect()
    backend_pid = int((await connection.scalar(text("SELECT pg_backend_pid()"))) or 0)
    await connection.execute(text("SELECT 1"))
    await asyncio.sleep(1.5)
    try:
        with pytest.raises(DBAPIError):
            await connection.execute(text("SELECT 1"))
    finally:
        await connection.close()

    admin_url = make_url(os.environ["DATABASE_URL"])
    admin = await asyncpg.connect(
        host=admin_url.host,
        port=admin_url.port or 5432,
        user=admin_url.username,
        password=admin_url.password,
        database=postgres_review_case["factory"].kw["bind"].url.database,
    )
    try:
        exists = await admin.fetchval(
            "SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE pid = $1)", backend_pid
        )
        assert not exists
    finally:
        await admin.close()
        await engine.dispose()
