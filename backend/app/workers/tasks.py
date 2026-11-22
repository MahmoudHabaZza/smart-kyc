"""Smoke-test tasks; real pipeline tasks are added in later steps."""

from __future__ import annotations

from app.workers.celery import celery_app


@celery_app.task(name="app.workers.tasks.add")
def add(x: int, y: int) -> int:
    """Return the sum of two integers (proves the broker/worker wiring)."""
    return x + y


@celery_app.task(name="app.workers.tasks.ping")
def ping() -> str:
    """Return a constant string to prove a task round-trip."""
    return "pong"
