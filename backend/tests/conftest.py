"""Shared fixtures.

Test crypto keys are installed *before* importing application modules because
``Settings`` is cached at import time. Repository tests use an in-memory
SQLite database (with the append-only audit triggers installed); API tests
override the DB and Redis dependencies so neither suite needs a live
PostgreSQL/Redis instance.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

# Tests must not inherit deployment/Compose secrets: ``Settings`` is cached at
# import time, so an externally supplied single-version key ring would silently
# replace the rotation fixtures. Install the complete synthetic set before
# importing any application module.
_TEST_ENVIRONMENT: dict[str, str] = {
    "ENVIRONMENT": "testing",
    "ENCRYPTION_KEYS": json.dumps({"v1": "test-encryption-key-v1", "v2": "test-encryption-key-v2"}),
    "ENCRYPTION_ACTIVE_KEY_VERSION": "v1",
    "BLIND_INDEX_KEY": "test-blind-index-key",
    "AUDIT_HMAC_KEY": "test-audit-hmac-key",
    "STORAGE_MASTER_KEYS": json.dumps(
        {"v1": "test-storage-master-key-v1", "v2": "test-storage-master-key-v2"}
    ),
    "STORAGE_ACTIVE_KEY_VERSION": "v1",
    "JWT_SECRET_KEY": "test-jwt-secret-for-hermetic-suite",
    # Deterministic Ed25519 ring: two kids prove active-key signing and that a
    # retired key remains verifiable. No production key is present in the repo.
    "SIGNING_KEYS": json.dumps(
        {
            "sk-6e12d8d8db07b7e5": "tOpDaJxQWmVTefOgxBzcjNjWgI6LPIHhzimSlr1ED_U",
            "sk-38102aa0a94add5a": "6mO_Ll54Ih22ULaLtNfdM_bAPnqWsR8S5x40Cz-s6LI",
        }
    ),
    "SIGNING_ACTIVE_KID": "sk-6e12d8d8db07b7e5",
    # Tests intentionally exercise mock providers outside "development"; they
    # must opt in explicitly, exactly as a demo deployment would.
    "ALLOW_MOCK_AI_IN_PROD": "true",
    # Compose sets this to true for the receiver network; the hermetic suite
    # runs under ENVIRONMENT=testing, where the flag is forbidden.
    "CALLBACK_ALLOW_PRIVATE_HOSTS": "false",
}
os.environ.update(_TEST_ENVIRONMENT)

import pytest
from fastapi.testclient import TestClient
from scripts.test_secrets import Secret
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import app.db.models as _all_models  # noqa: F401  # register every table with Base.metadata
from app.core.deps import get_redis
from app.core.enums import UserRole
from app.core.health import ComponentHealth, ComponentStatus, database_health, redis_health
from app.db.base import Base, PlatformManaged
from app.db.session import get_db_session
from app.db.tenancy import TenantScoped, platform_scope
from app.main import app
from app.modules.audit.schema import SQLITE_AUDIT_TRIGGERS
from app.modules.auth.models import User
from app.modules.auth.security import hash_password
from app.modules.banks.service import create_api_key, create_bank
from app.modules.decisions.schema import SQLITE_SIGNED_DECISION_TRIGGERS
from app.storage.deps import get_document_store
from app.storage.local import LocalFileSystemStorage
from app.storage.service import EncryptedFileStore

TEST_PASSWORD = Secret("test-only-password")
_TEST_PASSWORD_HASH = hash_password(TEST_PASSWORD)


def assert_platform_managed_model(model: type[object]) -> None:
    """Assert shared reference data is platform-level, never tenant-owned.

    Future ``government_mock`` and ``blacklist_mock`` models must pass this
    check (see ``docs/data-ownership.md``): all banks query the same records,
    so they must be ``PlatformManaged`` and never ``TenantScoped``.
    """
    assert issubclass(model, PlatformManaged)
    assert not issubclass(model, TenantScoped)


class FakeRedis:
    """Minimal in-memory Redis double for the login rate limiter."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.expiries: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        value = int(self.values.get(key, "0")) + 1
        self.values[key] = str(value)
        return value

    async def expire(self, key: str, seconds: int) -> bool:
        self.expiries[key] = seconds
        return True

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.values[key] = value
        if ex is not None:
            self.expiries[key] = ex
        return True

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if self.values.pop(key, None) is not None:
                removed += 1
            self.expiries.pop(key, None)
        return removed


@pytest.fixture
def fake_redis() -> FakeRedis:
    """A fresh rate-limiter Redis double for one test."""
    return FakeRedis()


@pytest.fixture(autouse=True)
def _no_real_delivery_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep pipeline after-commit dispatch out of hermetic SQLite tests.

    These tests run worker stages directly, so they must not publish the
    resulting after-commit handoffs to the deployment Redis URL. Hook contract
    tests call ``app.workers.hooks`` directly and remain unaffected.
    """
    from app.workers import automated_stages, hooks, pipeline

    monkeypatch.setattr(pipeline, "enqueue_automated_verification", lambda *_args: None)
    monkeypatch.setattr(automated_stages, "enqueue_decision", lambda *_args: None)
    monkeypatch.setattr(hooks, "enqueue_decision_delivery", lambda _delivery_id: None)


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
def dispatched_id_verifications(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Capture after-commit dispatch instead of contacting a real Redis broker."""
    calls: list[tuple[uuid.UUID, uuid.UUID]] = []

    def fake_dispatch(
        bank_id: uuid.UUID, case_id: uuid.UUID, start_stage: str | None = None
    ) -> None:
        # Existing assertions keep the original two-field shape; correction
        # tests override this fixture hook to inspect ``start_stage``.
        del start_stage
        calls.append((bank_id, case_id))

    from app.modules.client import document_upload

    monkeypatch.setattr(document_upload, "dispatch_id_verification", fake_dispatch)
    return calls


@pytest.fixture
def dispatched_biometric_verifications(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Capture after-commit biometric dispatch instead of contacting Redis."""
    calls: list[tuple[uuid.UUID, uuid.UUID]] = []

    def fake_dispatch(bank_id: uuid.UUID, case_id: uuid.UUID) -> None:
        calls.append((bank_id, case_id))

    from app.modules.client import biometric_upload

    monkeypatch.setattr(biometric_upload, "dispatch_biometric_verification", fake_dispatch)
    return calls


@pytest.fixture
def document_store(tmp_path: Path) -> EncryptedFileStore:
    """Per-test encrypted store rooted in a temporary directory."""
    return EncryptedFileStore(LocalFileSystemStorage(tmp_path / "documents"))


@pytest.fixture
def api_client(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    fake_redis: FakeRedis,
    document_store: EncryptedFileStore,
    dispatched_id_verifications: list[tuple[uuid.UUID, uuid.UUID]],
    dispatched_biometric_verifications: list[tuple[uuid.UUID, uuid.UUID]],
) -> Iterator[TestClient]:
    """API client wired to the test database and the in-memory Redis double."""

    async def override_db_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db_session
    app.dependency_overrides[get_redis] = lambda: fake_redis
    app.dependency_overrides[get_document_store] = lambda: document_store
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(get_redis, None)
        app.dependency_overrides.pop(get_document_store, None)


@pytest.fixture
async def db_engine() -> AsyncIterator[AsyncEngine]:
    """Fresh in-memory database with the full schema and audit triggers."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        for statement in (*SQLITE_AUDIT_TRIGGERS, *SQLITE_SIGNED_DECISION_TRIGGERS):
            await connection.exec_driver_sql(statement)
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
    """Two banks, platform staff and bank reviewers with real password hashes."""
    async with session_factory() as session:
        with platform_scope():
            bank_a = await create_bank(
                session,
                name="Bank A",
                code="BKA",
                allowed_redirect_urls=["https://bank-a.example/return"],
                callback_url="https://bank-a.example/callback",
            )
            bank_b = await create_bank(
                session,
                name="Bank B",
                code="BKB",
                allowed_redirect_urls=["https://bank-b.example/return"],
                callback_url="https://bank-b.example/callback",
            )

            admin = User(
                bank_id=None,
                email="admin@example.com",
                full_name="Platform Admin",
                password_hash=_TEST_PASSWORD_HASH,
                role=UserRole.PLATFORM_ADMIN,
                is_active=True,
            )
            auditor = User(
                bank_id=None,
                email="auditor@example.com",
                full_name="Platform Auditor",
                password_hash=_TEST_PASSWORD_HASH,
                role=UserRole.AUDITOR,
                is_active=True,
            )
            reviewer_a = User(
                bank_id=bank_a.id,
                email="reviewer.a@example.com",
                full_name="Reviewer A",
                password_hash=_TEST_PASSWORD_HASH,
                role=UserRole.BANK_REVIEWER,
                is_active=True,
            )
            reviewer_b = User(
                bank_id=bank_b.id,
                email="reviewer.b@example.com",
                full_name="Reviewer B",
                password_hash=_TEST_PASSWORD_HASH,
                role=UserRole.BANK_REVIEWER,
                is_active=True,
            )
            suspended_user = User(
                bank_id=bank_a.id,
                email="suspended@example.com",
                full_name="Suspended User",
                password_hash=_TEST_PASSWORD_HASH,
                role=UserRole.BANK_REVIEWER,
                is_active=False,
            )
            session.add_all([admin, auditor, reviewer_a, reviewer_b, suspended_user])
            await session.commit()

    return {
        "password": TEST_PASSWORD,
        "bank_a": bank_a.id,
        "bank_b": bank_b.id,
        "admin": admin.id,
        "admin_email": admin.email,
        "auditor": auditor.id,
        "auditor_email": auditor.email,
        "reviewer_a": reviewer_a.id,
        "reviewer_a_email": reviewer_a.email,
        "reviewer_b": reviewer_b.id,
        "suspended_user": suspended_user.id,
        "suspended_user_email": suspended_user.email,
    }


@pytest.fixture
async def bank_api_keys(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> dict[str, str]:
    """One raw API key per seeded bank for bank-app authentication tests."""
    async with session_factory() as session:
        with platform_scope():
            _, key_a = await create_api_key(session, bank_id=seeded["bank_a"], label="bank-a")
            _, key_b = await create_api_key(session, bank_id=seeded["bank_b"], label="bank-b")
            await session.commit()
    return {"a": Secret(key_a), "b": Secret(key_b)}


@pytest.fixture
async def suspended_bank_context(
    session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, Any]:
    """A suspended bank and one reviewer, isolated from the general fixture."""
    async with session_factory() as session:
        with platform_scope():
            bank = await create_bank(session, name="Suspended Bank", code="SUS", is_active=False)
            user = User(
                bank_id=bank.id,
                email="suspended.bank@example.com",
                full_name="Suspended Bank User",
                password_hash=_TEST_PASSWORD_HASH,
                role=UserRole.BANK_REVIEWER,
            )
            session.add(user)
            await session.commit()
    return {"bank": bank.id, "user": user.id, "email": user.email}
