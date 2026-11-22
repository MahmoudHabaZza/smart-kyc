"""Smoke-test tasks and the tenant-safe pipeline task template.

Real pipeline tasks are added in later steps. Every task that touches a
tenant-owned table MUST accept ``bank_id`` and ``case_id`` explicitly and enter
:func:`case_tenant_scope`; there is no implicit "all banks" mode.
"""

from __future__ import annotations

import asyncio
import uuid

from app.db.session import SessionFactory
from app.modules.cases.service import case_tenant_scope
from app.workers.celery import celery_app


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
    """Tenant-safe template: identifiers travel with the task payload.

    ``case_tenant_scope`` verifies that the case really belongs to the supplied
    bank before installing the context, and all tenant-scoped ORM access fails
    closed when no context is active.
    """
    return asyncio.run(_process_case(uuid.UUID(bank_id), uuid.UUID(case_id)))
