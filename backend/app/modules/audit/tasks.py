from __future__ import annotations

# mypy: disable-error-code=untyped-decorator
from app.db import models as _models  # noqa: F401
from app.db.session import SessionFactory
from app.modules.audit.service import drain_outbox
from app.workers.celery import celery_app


@celery_app.task(name="app.modules.audit.tasks.drain_audit_outbox")
def drain_audit_outbox() -> int:
    from app.workers.tasks import _run_async

    return _run_async(drain_outbox(SessionFactory))
