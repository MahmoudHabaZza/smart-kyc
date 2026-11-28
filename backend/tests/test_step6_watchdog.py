"""Step 6.1 watchdog tests for bounded recovery of lost pipeline dispatches."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.enums import AuditAction, AuditActorType
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.client import biometric_upload, document_upload
from app.workers import tasks
from app.workers.celery import celery_app
from tests.test_step6_pipeline import _seed_case


async def _make_stale(
    session_factory: async_sessionmaker[AsyncSession],
    bank_id: uuid.UUID,
    case_id: uuid.UUID,
) -> None:
    """Age a case beyond the default watchdog cutoff."""
    async with session_factory() as session:
        with tenant_scope(bank_id):
            case = await session.get(VerificationCase, case_id)
            assert case is not None
            case.updated_at = datetime.now(UTC) - timedelta(hours=1)
            await session.commit()


async def _audits(
    session_factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> list[AuditLog]:
    async with session_factory() as session:
        result = await session.execute(
            select(AuditLog)
            .where(AuditLog.target_id == str(case_id))
            .order_by(AuditLog.sequence_number)
        )
        return list(result.scalars().all())


def test_watchdog_settings_have_safe_defaults() -> None:
    settings = get_settings()
    assert settings.stuck_case_after_seconds == 300
    assert settings.stuck_case_scan_seconds == 60.0
    assert settings.max_case_redispatches == 2


def test_watchdog_is_registered_on_beat() -> None:
    entry = celery_app.conf.beat_schedule["redispatch-stuck-cases"]
    assert entry["task"] == "app.workers.tasks.redispatch_stuck_cases"
    assert entry["schedule"] == get_settings().stuck_case_scan_seconds
    assert tasks.redispatch_stuck_cases.name == "app.workers.tasks.redispatch_stuck_cases"
    assert (
        celery_app.conf.task_routes["app.workers.tasks.run_biometric_verification"]["queue"] == "ai"
    )
    assert (
        celery_app.conf.task_routes["app.workers.tasks.run_automated_verification"]["queue"]
        == "default"
    )


async def test_stale_biometric_case_is_redispatched_to_biometric_task(
    monkeypatch: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    id_calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    biometric_calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        document_upload,
        "dispatch_id_verification",
        lambda bank_id, case_id: id_calls.append((bank_id, case_id)),
    )
    monkeypatch.setattr(
        biometric_upload,
        "dispatch_biometric_verification",
        lambda bank_id, case_id: biometric_calls.append((bank_id, case_id)),
    )
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    case = await _seed_case(
        session_factory,
        seeded["bank_a"],
        status=CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
        national_id="10000000000009",
    )
    await _make_stale(session_factory, seeded["bank_a"], case.id)

    assert await tasks._redispatch_stuck_cases() == 1
    assert id_calls == []
    assert biometric_calls == [(seeded["bank_a"], case.id)]
    assert (await _audits(session_factory, case.id))[
        0
    ].action == AuditAction.CASE_REDISPATCHED.value


async def test_stale_case_is_redispatched_with_its_persisted_bank(
    monkeypatch: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        document_upload,
        "dispatch_id_verification",
        lambda bank_id, case_id: calls.append((bank_id, case_id)),
    )
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    case = await _seed_case(session_factory, seeded["bank_a"])
    await _make_stale(session_factory, seeded["bank_a"], case.id)

    handled = await tasks._redispatch_stuck_cases()

    assert handled == 1
    assert calls == [(seeded["bank_a"], case.id)]
    audits = await _audits(session_factory, case.id)
    assert len(audits) == 1
    assert audits[0].action == AuditAction.CASE_REDISPATCHED.value
    assert audits[0].bank_id == seeded["bank_a"]
    assert audits[0].actor_type is AuditActorType.SYSTEM
    assert audits[0].event_metadata == {"redispatch_count": 1}
    async with session_factory() as session:
        with platform_scope():
            updated = await session.get(VerificationCase, case.id)
    assert updated is not None
    assert updated.redispatch_count == 1
    assert updated.status is CaseStatus.ID_VERIFICATION_IN_PROGRESS


async def test_redispatches_are_scoped_per_case_bank(
    monkeypatch: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        document_upload,
        "dispatch_id_verification",
        lambda bank_id, case_id: calls.append((bank_id, case_id)),
    )
    monkeypatch.setattr(
        tasks,
        "dispatch_automated_verification",
        lambda bank_id, case_id: calls.append((bank_id, case_id)),
    )
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    case_a = await _seed_case(session_factory, seeded["bank_a"])
    case_b = await _seed_case(
        session_factory,
        seeded["bank_b"],
        status=CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
        national_id="10000000000001",
    )
    await _make_stale(session_factory, seeded["bank_a"], case_a.id)
    await _make_stale(session_factory, seeded["bank_b"], case_b.id)

    assert await tasks._redispatch_stuck_cases() == 2
    assert set(calls) == {
        (seeded["bank_a"], case_a.id),
        (seeded["bank_b"], case_b.id),
    }
    assert (await _audits(session_factory, case_a.id))[0].bank_id == seeded["bank_a"]
    assert (await _audits(session_factory, case_b.id))[0].bank_id == seeded["bank_b"]


async def test_limit_exceeded_fails_safe_and_does_not_redispatch(
    monkeypatch: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        document_upload,
        "dispatch_id_verification",
        lambda bank_id, case_id: calls.append((bank_id, case_id)),
    )
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    case = await _seed_case(session_factory, seeded["bank_a"])
    async with session_factory() as session:
        with tenant_scope(seeded["bank_a"]):
            case = await session.get(VerificationCase, case.id)
            assert case is not None
            case.redispatch_count = get_settings().max_case_redispatches
            await session.commit()
    await _make_stale(session_factory, seeded["bank_a"], case.id)

    assert await tasks._redispatch_stuck_cases() == 1
    assert calls == []
    audits = await _audits(session_factory, case.id)
    assert len(audits) == 1
    assert audits[0].action == AuditAction.CASE_REDISPATCH_LIMIT_EXCEEDED.value
    assert audits[0].event_metadata["reason_code"] == tasks.AI_PROCESSING_FAILURE
    async with session_factory() as session:
        with platform_scope():
            updated = await session.get(VerificationCase, case.id)
    assert updated is not None
    assert updated.status is CaseStatus.PENDING_MANUAL_REVIEW
    assert updated.redispatch_count == get_settings().max_case_redispatches


async def test_fresh_and_non_in_progress_cases_are_ignored(
    monkeypatch: Any,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        document_upload,
        "dispatch_id_verification",
        lambda bank_id, case_id: calls.append((bank_id, case_id)),
    )
    monkeypatch.setattr(tasks, "SessionFactory", session_factory)
    fresh = await _seed_case(session_factory, seeded["bank_a"])
    settled = await _seed_case(
        session_factory,
        seeded["bank_b"],
        status=CaseStatus.RESUBMISSION_REQUIRED,
        national_id="10000000000002",
    )
    await _make_stale(session_factory, seeded["bank_b"], settled.id)

    assert await tasks._redispatch_stuck_cases() == 0
    assert calls == []
    assert await _audits(session_factory, fresh.id) == []
    assert await _audits(session_factory, settled.id) == []
