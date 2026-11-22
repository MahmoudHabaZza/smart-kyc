"""Celery application shared by all background workers."""

from __future__ import annotations

from celery import Celery

from app.core.config import get_settings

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
    beat_schedule={
        "expire-stale-sessions": {
            "task": "app.workers.tasks.expire_stale_sessions",
            "schedule": settings.session_expiry_scan_seconds,
        },
        "cleanup-orphan-documents": {
            "task": "app.workers.tasks.cleanup_orphan_documents",
            "schedule": settings.document_orphan_cleanup_seconds,
        },
    },
)
