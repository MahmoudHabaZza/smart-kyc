"""Shared fixtures.

Infrastructure probes are replaced with deterministic fakes so the API tests
never need a live PostgreSQL/Redis instance.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.health import (
    ComponentHealth,
    ComponentStatus,
    database_health,
    redis_health,
)
from app.main import app


@pytest.fixture
def healthy_database() -> ComponentHealth:
    """A passing database probe result."""
    return ComponentHealth(status=ComponentStatus.OK, latency_ms=1.0)


@pytest.fixture
def healthy_redis() -> ComponentHealth:
    """A passing Redis probe result."""
    return ComponentHealth(status=ComponentStatus.OK, latency_ms=0.5)


@pytest.fixture
def client(
    healthy_database: ComponentHealth, healthy_redis: ComponentHealth
) -> Iterator[TestClient]:
    """In-process API client with both health probes stubbed as healthy."""
    app.dependency_overrides[database_health] = lambda: healthy_database
    app.dependency_overrides[redis_health] = lambda: healthy_redis
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
