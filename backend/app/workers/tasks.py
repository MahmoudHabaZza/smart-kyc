"""Smoke-test tasks and the tenant-safe AI pipeline task.

Every task that touches a tenant-owned table MUST accept ``bank_id`` and
``case_id`` explicitly and enter :func:`case_tenant_scope`; there is no implicit
"all banks" mode. ``run_id_verification`` carries only ID strings, retries only
infrastructure failures, and fails safe to manual review after the last retry.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from app.core.config import get_settings
from app.db.session import SessionFactory
from app.db.tenancy import tenant_scope
from app.modules.cases.service import case_tenant_scope
from app.modules.sessions.service import expire_stale_sessions
from app.storage.cleanup import delete_orphaned_files
from app.storage.deps import get_document_store
from app.workers.celery import celery_app
from app.workers.pipeline import (
    ID_VERIFICATION_STAGES,
    InfrastructureError,
    PipelineRunner,
    apply_infrastructure_fail_safe,
)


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
    return asyncio.run(_process_case(uuid.UUID(bank_id), uuid.UUID(case_id)))


async def _run_id_verification(bank_id: uuid.UUID, case_id: uuid.UUID) -> str:
    """Execute the registered ID stages inside one database transaction."""
    async with SessionFactory() as session:
        runner = PipelineRunner(ID_VERIFICATION_STAGES)
        summary = await runner.run(session, bank_id=bank_id, case_id=case_id)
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
def run_id_verification(self: Any, bank_id: str, case_id: str) -> str:  # Celery bind parameter
    """Run the AI pipeline for one case.

    Only ``bank_id`` and ``case_id`` cross the queue boundary. The tenant is
    resolved from the persisted case row, not trusted from the payload. AI
    ERROR/REVIEW results are final verdicts for this task and are never
    retried; only infrastructure failures use Celery backoff, and the last one
    produces ``PENDING_MANUAL_REVIEW`` with ``AI_PROCESSING_FAILURE``.
    """
    parsed_bank = uuid.UUID(bank_id)
    parsed_case = uuid.UUID(case_id)
    try:
        return asyncio.run(_run_id_verification(parsed_bank, parsed_case))
    except InfrastructureError as exc:
        max_retries = int(self.max_retries or 0)
        if int(self.request.retries) < max_retries:
            countdown = min(2 ** int(self.request.retries), 30)
            raise self.retry(exc=exc, countdown=countdown) from exc
        return asyncio.run(_finalize_infrastructure_failure(parsed_bank, parsed_case, exc))


async def _expire_sessions() -> int:
    """Mark stale sessions expired (platform-wide maintenance, no tenant)."""
    async with SessionFactory() as session:
        expired = await expire_stale_sessions(session)
        await session.commit()
        return len(expired)


@celery_app.task(name="app.workers.tasks.expire_stale_sessions")
def expire_stale_sessions_task() -> int:
    """Periodic beat task backing lazy, per-request session expiry."""
    return asyncio.run(_expire_sessions())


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
    return asyncio.run(_cleanup_orphan_documents())
