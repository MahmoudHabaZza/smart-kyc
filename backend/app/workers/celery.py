"""Celery application shared by all background workers."""

from __future__ import annotations

from celery import Celery
from celery.signals import worker_ready

from app.ai.registry import warm_up_providers
from app.core.config import get_settings
from app.db import models as _models  # noqa: F401  # registers every ORM table for workers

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
    },
)


@worker_ready.connect
def _warm_up_ai_providers(**_kwargs: object) -> None:
    """Load and cache provider state once when each worker process starts."""
    warm_up_providers()
