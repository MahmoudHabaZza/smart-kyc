"""Celery application shared by all background workers."""

from __future__ import annotations

from celery import Celery
from celery.signals import worker_ready

from app.ai.registry import warm_up_providers
from app.core.config import get_settings
from app.db import models as _models  # noqa: F401  # registers every ORM table for workers
from app.modules.signing.keys import warm_up_signing_keys

settings = get_settings()

celery_app = Celery(
    "smart_ekyc",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_default_queue="default",
    task_track_started=True,
    task_serializer="json",
    result_serializer="json",
    result_expires=3600,
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    worker_prefetch_multiplier=1,
    # Heavy AI work is isolated on its own queue so it scales independently.
    task_routes={
        "app.workers.tasks.run_id_verification": {"queue": "ai"},
        "app.workers.tasks.run_biometric_verification": {"queue": "ai"},
        # Step 9 external calls are I/O-bound, not model inference: they stay
        # on the default worker queue and scale independently of the AI queue.
        "app.workers.tasks.run_automated_verification": {"queue": "default"},
        # Step 10 scoring is fast, pure and I/O-bound only for persistence; it
        # shares the default queue with the other non-model tasks.
        "app.workers.tasks.run_decision": {"queue": "default"},
    },
    task_soft_time_limit=settings.ai_task_soft_time_limit_seconds,
    task_time_limit=settings.ai_task_time_limit_seconds,
    beat_schedule={
        "expire-stale-sessions": {
            "task": "app.workers.tasks.expire_stale_sessions",
            "schedule": settings.session_expiry_scan_seconds,
        },
        "cleanup-orphan-documents": {
            "task": "app.workers.tasks.cleanup_orphan_documents",
            "schedule": settings.document_orphan_cleanup_seconds,
        },
        "redispatch-stuck-cases": {
            "task": "app.workers.tasks.redispatch_stuck_cases",
            "schedule": settings.stuck_case_scan_seconds,
        },
        "retry-pending-signatures": {
            "task": "app.workers.tasks.retry_pending_signatures",
            "schedule": settings.delivery_scan_seconds,
        },
        "deliver-due-decisions": {
            "task": "app.workers.tasks.deliver_due_decisions",
            "schedule": settings.delivery_scan_seconds,
        },
        "privacy-retention-daily": {
            "task": "app.workers.tasks.run_retention",
            "schedule": 86400.0,
        },
    },
)

celery_app.conf.beat_schedule["audit-outbox-drain"] = {
    "task": "app.modules.audit.tasks.drain_audit_outbox",
    "schedule": settings.audit_beat_interval_seconds,
}

from app.modules.audit import tasks as _audit_tasks  # noqa: E402,F401


@worker_ready.connect
def _warm_up_worker_state(**_kwargs: object) -> None:
    """Load cached provider and signing state once per worker process."""
    warm_up_providers()
    warm_up_signing_keys()
