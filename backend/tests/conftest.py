"""Shared fixtures.

Test crypto keys are installed *before* importing application modules because
``Settings`` is cached at import time. Repository tests use an in-memory
SQLite database; the API tests stub the infrastructure probes, so neither
suite needs a live PostgreSQL/Redis instance.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Iterator
from typing import Any

os.environ.setdefault("ENVIRONMENT", "testing")
os.environ.setdefault(
    "ENCRYPTION_KEYS",
    json.dumps({"v1": "test-encryption-key-v1", "v2": "test-encryption-key-v2"}),
)
os.environ.setdefault("ENCRYPTION_ACTIVE_KEY_VERSION", "v1")
os.environ.setdefault("BLIND_INDEX_KEY", "test-blind-index-key")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import app.db.models as _all_models  # noqa: F401  # register every table with Base.metadata
from app.core.enums import UserRole
from app.core.health import ComponentHealth, ComponentStatus, database_health, redis_health
from app.db.base import Base
from app.db.tenancy import platform_scope
from app.main import app
from app.modules.auth.models import User
from app.modules.banks.service import create_bank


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


@pytest.fixture
async def db_engine() -> AsyncIterator[AsyncEngine]:
    """Fresh in-memory database with the full schema for one test."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Session factory bound to the test database."""
    return async_sessionmaker(bind=db_engine, expire_on_commit=False, autoflush=False)


@pytest.fixture
async def seeded(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    """Two banks, a reviewer in each, and their default scoring configs."""
    async with session_factory() as session:
        with platform_scope():
            bank_a = await create_bank(session, name="Bank A", code="BKA")
            bank_b = await create_bank(session, name="Bank B", code="BKB")
            reviewer_a = User(
                bank_id=bank_a.id,
                email="reviewer.a@example.com",
                full_name="Reviewer A",
                password_hash="hashed",
                role=UserRole.BANK_REVIEWER,
            )
            reviewer_b = User(
                bank_id=bank_b.id,
                email="reviewer.b@example.com",
                full_name="Reviewer B",
                password_hash="hashed",
                role=UserRole.BANK_REVIEWER,
            )
            session.add_all([reviewer_a, reviewer_b])
            await session.commit()
    return {
        "bank_a": bank_a.id,
        "bank_b": bank_b.id,
        "reviewer_a": reviewer_a.id,
        "reviewer_b": reviewer_b.id,
    }
