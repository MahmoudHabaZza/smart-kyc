"""Tests for the Celery wiring smoke-test tasks."""

from __future__ import annotations

from app.workers.tasks import add, ping


def test_add_task_runs_synchronously() -> None:
    assert add.run(2, 3) == 5


def test_ping_task_runs_synchronously() -> None:
    assert ping.run() == "pong"
