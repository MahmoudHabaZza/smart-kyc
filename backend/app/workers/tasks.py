"""Smoke-test tasks and the tenant-safe AI pipeline task.

Every task that touches a tenant-owned table MUST accept ``bank_id`` and
``case_id`` explicitly and enter :func:`case_tenant_scope`; there is no implicit
"all banks" mode. ``run_id_verification`` carries only ID strings, retries only
infrastructure failures, and fails safe to manual review after the last retry.
"""

from __future__ import annotations

import asyncio
import uuid
from asyncio import AbstractEventLoop
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar
from weakref import WeakKeyDictionary

from sqlalchemy import select

from app.core.config import get_settings
from app.core.enums import AuditAction, AuditActorType, StageType
from app.core.time import as_utc
from app.db.session import SessionFactory
from app.db.tenancy import platform_scope, tenant_scope
from app.db.transaction import queue_after_commit
from app.modules.audit.service import record
from app.modules.cases.models import CaseStatus, VerificationCase
from app.modules.cases.service import case_tenant_scope, transition_case_status
from app.modules.sessions.service import expire_stale_sessions
from app.storage.cleanup import delete_orphaned_files
from app.storage.deps import get_document_store
from app.workers.automated_stages import AUTOMATED_VERIFICATION_STAGES
from app.workers.biometric_stages import BIOMETRIC_VERIFICATION_STAGES
from app.workers.celery import celery_app
from app.workers.id_stages import ID_VERIFICATION_STAGES
from app.workers.pipeline import (
    AI_PROCESSING_FAILURE,
    InfrastructureError,
    PipelineRunner,
    apply_infrastructure_fail_safe,
)

# The async engine owns a loop-bound asyncpg pool. Reusing one loop for every
# Celery task in a worker process keeps later tasks from inheriting connections
# created on a loop that ``asyncio.run`` has already closed (notably Windows).
_worker_loop: AbstractEventLoop | None = None
_T = TypeVar("_T")


def _run_async(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run a task coroutine on the worker's reusable event loop."""
    global _worker_loop
    if _worker_loop is None or _worker_loop.is_closed():
        _worker_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_worker_loop)
    return _worker_loop.run_until_complete(coro)


@celery_app.task(name="app.workers.tasks.add")
def add(x: int, y: int) -> int:
    """Return the sum of two integers (proves the broker/worker wiring)."""
    return x + y


@celery_app.task(name="app.workers.tasks.ping")
def ping() -> str:
    """Return a constant string to prove a task round-trip."""
    return "pong"


async def _process_case(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
    """Load a case inside its bank's tenant scope (pipeline placeholder)."""
    async with SessionFactory() as session, case_tenant_scope(session, bank_id, case_id) as case:
        await session.refresh(case)
        return str(case.id)


@celery_app.task(name="app.workers.tasks.process_case")
def process_case(bank_id: str, case_id: str) -> str:
    """Tenant-safe template: identifiers travel with the task payload."""
    return _run_async(_process_case(uuid.UUID(bank_id), uuid.UUID(case_id)))


async def _run_id_verification(
    bank_id: uuid.UUID, case_id: uuid.UUID, start_stage: str | None = None
) -> str:
    """Execute the registered ID stages inside one database transaction."""
    parsed_start = StageType(start_stage) if start_stage is not None else None
    async with SessionFactory() as session:
        runner = PipelineRunner(ID_VERIFICATION_STAGES, store=get_document_store())
        if parsed_start is None:
            summary = await runner.run(session, bank_id=bank_id, case_id=case_id)
        else:
            summary = await runner.run(
                session, bank_id=bank_id, case_id=case_id, start_from=parsed_start
            )
        # The tenant context must still be active when the ORM flushes pending
        # tenant-owned rows at commit time.
        with tenant_scope(bank_id):
            await session.commit()
        return summary.final_status.value


async def _finalize_infrastructure_failure(
    bank_id: uuid.UUID, case_id: uuid.UUID, failure: InfrastructureError
) -> str:
    """Apply the fail-safe in a fresh session after the final retry."""
    async with SessionFactory() as session:
        status = await apply_infrastructure_fail_safe(
            session, bank_id=bank_id, case_id=case_id, failure=failure
        )
        with tenant_scope(bank_id):
            await session.commit()
        return status.value


@celery_app.task(
    name="app.workers.tasks.run_id_verification",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=2,
)
def run_id_verification(  # Celery bind parameter
    self: Any, bank_id: str, case_id: str, start_stage: str | None = None
) -> str:
    """Run the AI pipeline for one case.

    Only identifiers and an optional registered start stage cross the queue
    boundary. The tenant is resolved from the persisted case row, not trusted
    from the payload. AI ERROR/REVIEW results are final verdicts for this task
    and are never retried; only infrastructure failures use Celery backoff, and
    the last one produces ``PENDING_MANUAL_REVIEW`` with ``AI_PROCESSING_FAILURE``.
    """
    parsed_bank = uuid.UUID(bank_id)
    parsed_case = uuid.UUID(case_id)
    try:
        return _run_async(_run_id_verification(parsed_bank, parsed_case, start_stage))
    except InfrastructureError as exc:
        max_retries = int(self.max_retries or 0)
        if int(self.request.retries) < max_retries:
            countdown = min(2 ** int(self.request.retries), 30)
            raise self.retry(exc=exc, countdown=countdown) from exc
        return _run_async(_finalize_infrastructure_failure(parsed_bank, parsed_case, exc))


_case_run_locks: WeakKeyDictionary[
    AbstractEventLoop, dict[tuple[uuid.UUID, uuid.UUID], asyncio.Lock]
] = WeakKeyDictionary()


def _case_run_lock(bank_id: uuid.UUID, case_id: uuid.UUID) -> asyncio.Lock:
    """Serialise duplicate in-process deliveries for the same case.

    PostgreSQL row locks serialise workers sharing a database. This loop-scoped
    lock additionally makes concurrent local deliveries deterministic and keeps
    SQLite-backed tests faithful to that single-writer behaviour.
    """
    loop = asyncio.get_running_loop()
    locks = _case_run_locks.get(loop)
    if locks is None:
        locks = {}
        _case_run_locks[loop] = locks
    key = (bank_id, case_id)
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    return lock


async def _run_biometric_verification(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
    """Execute the registered biometric stages inside one transaction."""
    async with _case_run_lock(bank_id, case_id), SessionFactory() as session:
        runner = PipelineRunner(BIOMETRIC_VERIFICATION_STAGES, store=get_document_store())
        summary = await runner.run(session, bank_id=bank_id, case_id=case_id)
        # Commit while the tenant context is still active so new
        # tenant-owned rows (stage results, decisions) flush safely.
        with tenant_scope(bank_id):
            await session.commit()
        return summary.final_status.value


@celery_app.task(
    name="app.workers.tasks.run_biometric_verification",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=2,
)
def run_biometric_verification(  # Celery bind parameter
    self: Any, bank_id: str, case_id: str
) -> str:
    """Run the ordered selfie pipeline with the same fail-safe as ID checks."""
    parsed_bank = uuid.UUID(bank_id)
    parsed_case = uuid.UUID(case_id)
    try:
        return _run_async(_run_biometric_verification(parsed_bank, parsed_case))
    except InfrastructureError as exc:
        max_retries = int(self.max_retries or 0)
        if int(self.request.retries) < max_retries:
            countdown = min(2 ** int(self.request.retries), 30)
            raise self.retry(exc=exc, countdown=countdown) from exc
        return _run_async(_finalize_infrastructure_failure(parsed_bank, parsed_case, exc))


async def _run_automated_verification(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
    """Execute completeness, blacklist and government checks in one transaction."""
    async with _case_run_lock(bank_id, case_id), SessionFactory() as session:
        async with case_tenant_scope(session, bank_id, case_id) as case:
            if case.status is CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS:
                await record(
                    session,
                    action=AuditAction.AUTOMATED_VERIFICATION_STARTED.value,
                    target_type="verification_case",
                    target_id=case.id,
                    bank_id=bank_id,
                    actor_type=AuditActorType.SYSTEM,
                    metadata={"stage": StageType.COMPLETENESS_CHECK.value},
                )
        runner = PipelineRunner(AUTOMATED_VERIFICATION_STAGES)
        summary = await runner.run(session, bank_id=bank_id, case_id=case_id)
        with tenant_scope(bank_id):
            await session.commit()
        return summary.final_status.value


@celery_app.task(
    name="app.workers.tasks.run_automated_verification",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=2,
)
def run_automated_verification(  # Celery bind parameter
    self: Any, bank_id: str, case_id: str
) -> str:
    """Run Step 9 checks on the I/O ``default`` queue with the shared fail-safe."""
    parsed_bank = uuid.UUID(bank_id)
    parsed_case = uuid.UUID(case_id)
    try:
        return _run_async(_run_automated_verification(parsed_bank, parsed_case))
    except InfrastructureError as exc:
        max_retries = int(self.max_retries or 0)
        if int(self.request.retries) < max_retries:
            countdown = min(2 ** int(self.request.retries), 30)
            raise self.retry(exc=exc, countdown=countdown) from exc
        return _run_async(_finalize_infrastructure_failure(parsed_bank, parsed_case, exc))


def dispatch_automated_verification(bank_id: uuid.UUID, case_id: uuid.UUID) -> None:
    """Watchdog recovery path for a lost automated-check dispatch."""
    from app.workers.hooks import enqueue_automated_verification

    enqueue_automated_verification(case_id, bank_id)


_REDISPATCHABLE_STATUSES = frozenset(
    {
        CaseStatus.ID_VERIFICATION_IN_PROGRESS,
        CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS,
        CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS,
    }
)


async def _stuck_case_candidates(
    session: Any, cutoff: datetime
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Find stale in-progress cases without trusting a caller-supplied tenant."""
    with platform_scope():
        rows = (
            await session.execute(
                select(VerificationCase.bank_id, VerificationCase.id).where(
                    VerificationCase.status.in_(_REDISPATCHABLE_STATUSES),
                    VerificationCase.updated_at < cutoff,
                )
            )
        ).all()
    return [(row.bank_id, row.id) for row in rows]


async def _redispatch_stuck_cases() -> int:
    """Re-queue lost pipeline runs; fail safe after the configured limit."""
    from app.modules.client import biometric_upload
    from app.modules.client.document_upload import dispatch_id_verification

    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.stuck_case_after_seconds)
    handled = 0

    async with SessionFactory() as session:
        for bank_id, case_id in await _stuck_case_candidates(session, cutoff):
            with tenant_scope(bank_id):
                case = await session.get(VerificationCase, case_id)
                if case is None or case.status not in _REDISPATCHABLE_STATUSES:
                    continue
                if as_utc(case.updated_at) >= cutoff:
                    continue

                if case.redispatch_count >= settings.max_case_redispatches:
                    await transition_case_status(session, case_id, CaseStatus.PENDING_MANUAL_REVIEW)
                    await record(
                        session,
                        action=AuditAction.CASE_REDISPATCH_LIMIT_EXCEEDED.value,
                        target_type="verification_case",
                        target_id=case_id,
                        bank_id=bank_id,
                        actor_type=AuditActorType.SYSTEM,
                        metadata={
                            "reason_code": AI_PROCESSING_FAILURE,
                            "redispatch_count": case.redispatch_count,
                        },
                    )
                else:
                    case.redispatch_count += 1
                    await session.flush()
                    await record(
                        session,
                        action=AuditAction.CASE_REDISPATCHED.value,
                        target_type="verification_case",
                        target_id=case_id,
                        bank_id=bank_id,
                        actor_type=AuditActorType.SYSTEM,
                        metadata={"redispatch_count": case.redispatch_count},
                    )

                    is_biometric = case.status is CaseStatus.BIOMETRIC_VERIFICATION_IN_PROGRESS
                    is_automated = case.status is CaseStatus.AUTOMATED_VERIFICATION_IN_PROGRESS

                    def dispatch_now(
                        q_bank: uuid.UUID = bank_id,
                        q_case: uuid.UUID = case_id,
                        q_biometric: bool = is_biometric,
                        q_automated: bool = is_automated,
                    ) -> None:
                        if q_automated:
                            dispatch_automated_verification(q_bank, q_case)
                        elif q_biometric:
                            biometric_upload.dispatch_biometric_verification(q_bank, q_case)
                        else:
                            dispatch_id_verification(q_bank, q_case)

                    queue_after_commit(session, dispatch_now)
                await session.commit()
            handled += 1

    return handled


@celery_app.task(name="app.workers.tasks.redispatch_stuck_cases")
def redispatch_stuck_cases() -> int:
    """Periodic beat task backing recovery of lost pipeline dispatches."""
    return _run_async(_redispatch_stuck_cases())


async def _expire_sessions() -> int:
    """Mark stale sessions expired (platform-wide maintenance, no tenant)."""
    async with SessionFactory() as session:
        expired = await expire_stale_sessions(session)
        await session.commit()
        return len(expired)


@celery_app.task(name="app.workers.tasks.expire_stale_sessions")
def expire_stale_sessions_task() -> int:
    """Periodic beat task backing lazy, per-request session expiry."""
    return _run_async(_expire_sessions())


async def _cleanup_orphan_documents() -> int:
    """Remove encrypted files that never acquired a metadata row."""
    settings = get_settings()
    store = get_document_store()
    async with SessionFactory() as session:
        deleted = await delete_orphaned_files(
            session,
            store.backend,
            older_than_seconds=settings.document_orphan_cleanup_seconds,
        )
        await session.commit()
        return len(deleted)


@celery_app.task(name="app.workers.tasks.cleanup_orphan_documents")
def cleanup_orphan_documents_task() -> int:
    """Periodic beat task for orphaned encrypted files."""
    return _run_async(_cleanup_orphan_documents())
