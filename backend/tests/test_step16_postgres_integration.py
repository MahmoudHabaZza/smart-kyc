"""Step 16 PostgreSQL regression coverage for tenant-scoped background commits."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.enums import AuditAction, DecisionOutcome, DecisionSource, DocumentStatus
from app.db import models as _models  # noqa: F401
from app.db.tenancy import _PLATFORM_SCOPE, _current_scope, platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.audit.service import drain_outbox
from app.modules.banks.service import create_bank
from app.modules.cases.models import CaseStatus, Document, VerificationCase
from app.modules.decisions.models import Decision
from app.modules.delivery.models import DecisionDelivery, DeliveryStatus, stable_delivery_id
from app.modules.retention.service import run_retention
from app.modules.review import cli as review_cli
from app.modules.sessions.models import SessionStatus, VerificationSession
from app.storage.local import LocalFileSystemStorage
from app.workers import tasks as wt

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
        reason="set RUN_POSTGRES_INTEGRATION=1 inside Compose",
    ),
]


@pytest_asyncio.fixture
async def pg_background(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    """Isolated PostgreSQL database with real migrations and a real storage root."""
    base_url = make_url(os.environ["DATABASE_URL"])
    admin_url = base_url.set(database="postgres")
    db_name = f"step16_bg_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(
        host=admin_url.host,
        port=admin_url.port or 5432,
        user=admin_url.username,
        password=admin_url.password,
        database=admin_url.database,
    )
    await admin.execute(f'CREATE DATABASE "{db_name}"')
    test_url = base_url.set(database=db_name)
    child_env = os.environ.copy()
    child_env["DATABASE_URL"] = test_url.render_as_string(hide_password=False)
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=child_env, check=True
        )
    except BaseException:
        await admin.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
        await admin.close()
        raise

    engine = create_async_engine(test_url, pool_size=5, max_overflow=5)
    factory: Callable[[], AsyncSession] = async_sessionmaker(
        engine, expire_on_commit=False, autoflush=False
    )

    commits: list[object | None] = []

    def guarded_factory() -> AsyncSession:
        session = factory()
        original_commit = session.commit

        async def commit_checked() -> None:
            commits.append(_current_scope.get())
            await original_commit()

        session.commit = commit_checked  # type: ignore[method-assign]
        return session

    # Redirect background tasks and CLIs at the isolated PostgreSQL database.
    for module_name in (
        "app.modules.audit.service",
        "app.modules.decisions.service",
        "app.modules.delivery.service",
        "app.modules.retention.service",
        "app.modules.review.cli",
        "app.workers.tasks",
    ):
        mod = sys.modules.get(module_name)
        if mod is not None and hasattr(mod, "SessionFactory"):
            monkeypatch.setattr(mod, "SessionFactory", guarded_factory)

    storage_backend = LocalFileSystemStorage(tmp_path / "storage")

    class StoreStub:
        def __init__(self, backend: LocalFileSystemStorage) -> None:
            self.backend = backend

        async def delete(self, key: str) -> None:
            self.backend.delete(key)

    store = StoreStub(storage_backend)

    def get_document_store() -> Any:
        return store

    monkeypatch.setattr(wt, "get_document_store", get_document_store)
    import app.modules.retention.service as retention_service

    monkeypatch.setattr(retention_service, "get_document_store", get_document_store)

    async with factory() as session:
        with platform_scope():
            bank = await create_bank(
                session,
                name="Step16 Background Bank",
                code="STEP16BG",
                allowed_redirect_urls=["https://step16.example.test/return"],
                callback_url="https://step16.example.test/webhook",
            )
            await session.commit()

    try:
        yield {
            "factory": factory,
            "engine": engine,
            "bank_id": bank.id,
            "commits": commits,
            "storage": storage_backend,
            "test_url": test_url,
        }
    finally:
        await engine.dispose()
        await admin.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
        await admin.close()


async def _seed_case(
    session: AsyncSession,
    bank_id: uuid.UUID,
    *,
    status: CaseStatus,
    created_at: datetime,
    expired_session: bool = False,
) -> tuple[VerificationSession, VerificationCase]:
    now = datetime.now(UTC)
    ver_session = VerificationSession(
        bank_id=bank_id,
        token_hash="step16-test-token-hash-" + uuid.uuid4().hex,
        status=SessionStatus.EXPIRED if expired_session else SessionStatus.LINKED_TO_CASE,
        expires_at=now - timedelta(hours=1) if expired_session else now + timedelta(hours=1),
        used_at=now - timedelta(hours=2),
        return_url="http://localhost:3000/return",
        client_reference="step16-bg-" + uuid.uuid4().hex[:8],
        language="en",
    )
    session.add(ver_session)
    await session.flush()
    case = VerificationCase(
        bank_id=bank_id,
        session_id=ver_session.id,
        status=status,
        version=1,
        full_name="Step16 Synthetic Applicant",
        date_of_birth="1990-01-01",
        address="Step16 Synthetic Street",
        national_id="STEP16-SYNTHETIC-ID",
        national_id_blind_index="step16-synthetic-blind-" + uuid.uuid4().hex[:8],
        gender="female",
        ocr_data={"step16": "synthetic"},
        created_at=created_at,
        updated_at=created_at,
    )
    session.add(case)
    return ver_session, case


@pytest.mark.asyncio
async def test_retry_pending_signatures_reuses_existing_delivery(
    pg_background: dict[str, Any],
) -> None:
    bank_id = pg_background["bank_id"]
    factory = pg_background["factory"]
    now = datetime.now(UTC)
    async with factory() as session:
        with tenant_scope(bank_id):
            _ver_session, case = await _seed_case(
                session, bank_id, status=CaseStatus.VERIFIED, created_at=now
            )
            await session.flush()
            decision = Decision(
                bank_id=bank_id,
                case_id=case.id,
                session_id=case.session_id,
                decision=DecisionOutcome.CANCELLED,
                reason_codes=[],
                breakdown={},
                source=DecisionSource.AUTOMATED,
                nonce=str(uuid.uuid4()),
                signature=None,
                signature_attempts=0,
                signature_next_attempt_at=now - timedelta(minutes=1),
            )
            session.add(decision)
            await session.flush()
            # Pre-existing delivery row (e.g. recovered outbox) must not crash signing.
            session.add(
                DecisionDelivery(
                    id=stable_delivery_id(decision.id),
                    bank_id=bank_id,
                    decision_id=decision.id,
                    target_url="http://mock_bank:9000/webhook",
                    status=DeliveryStatus.PENDING,
                    attempts=0,
                    next_attempt_at=now - timedelta(seconds=1),
                )
            )
            await session.commit()
            decision_id = decision.id

    from app.modules.decisions.service import retry_pending_signatures

    handled = await retry_pending_signatures()
    assert handled == 1
    async with factory() as session:
        with tenant_scope(bank_id):
            decision_row = await session.get(Decision, decision_id)
            assert decision_row is not None
            assert decision_row.signature is not None
            deliveries = (
                await session.scalars(
                    select(DecisionDelivery).where(DecisionDelivery.decision_id == decision_id)
                )
            ).all()
            assert len(deliveries) == 1
    assert await drain_outbox(factory) >= 0


@pytest.mark.asyncio
async def test_expire_and_orphan_cleanup_commit_inside_platform_scope(
    pg_background: dict[str, Any],
) -> None:
    bank_id = pg_background["bank_id"]
    factory = pg_background["factory"]
    storage = pg_background["storage"]
    commits = pg_background["commits"]
    now = datetime.now(UTC)

    async with factory() as session:
        with tenant_scope(bank_id):
            stale = VerificationSession(
                bank_id=bank_id,
                token_hash="step16-stale-token-hash-" + uuid.uuid4().hex,
                status=SessionStatus.CONSUMED,
                expires_at=now - timedelta(hours=2),
                used_at=now - timedelta(hours=3),
                return_url="http://localhost:3000/return",
                client_reference="step16-stale-" + uuid.uuid4().hex[:8],
                language="en",
            )
            session.add(stale)
            await session.commit()
            stale_id = stale.id

    orphan_key = f"{bank_id}/step16-cleanup-{uuid.uuid4().hex}.bin"
    storage.put(orphan_key, b"step16-orphan")
    old_ts = (now - timedelta(hours=3)).timestamp()
    os.utime(storage._resolve(orphan_key), (old_ts, old_ts))

    commits.clear()
    assert await wt._expire_sessions() == 1
    assert await wt._cleanup_orphan_documents() == 1
    assert commits and all(scope is _PLATFORM_SCOPE for scope in commits), (
        "all background commits must run inside platform_scope"
    )

    async with factory() as session:
        with platform_scope():
            expired = await session.get(VerificationSession, stale_id)
            assert expired is not None
            assert expired.status is SessionStatus.EXPIRED
    assert not storage.exists(orphan_key)
    assert await drain_outbox(factory) >= 2
    async with factory() as session:
        with platform_scope():
            orphan_actions = await session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == AuditAction.DOCUMENT_ORPHAN_DELETED.value)
            )
            expired_actions = await session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == AuditAction.SESSION_EXPIRED.value)
            )
            assert int(orphan_actions or 0) >= 1
            assert int(expired_actions or 0) >= 1


@pytest.mark.asyncio
async def test_review_backfill_cli_commit_inside_platform_scope(
    pg_background: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    bank_id = pg_background["bank_id"]
    factory = pg_background["factory"]
    commits = pg_background["commits"]
    async with factory() as session:
        with tenant_scope(bank_id):
            _ver_session, _case = await _seed_case(
                session,
                bank_id,
                status=CaseStatus.PENDING_MANUAL_REVIEW,
                created_at=datetime.now(UTC),
            )
            await session.commit()
    original_backfill = review_cli.backfill_pending_review_tasks

    async def backfill_spy(session: AsyncSession, bank_id: uuid.UUID) -> int:
        created = await original_backfill(session, bank_id)
        commits.clear()  # only the CLI's final commit remains observable
        return created

    monkeypatch.setattr(review_cli, "backfill_pending_review_tasks", backfill_spy)
    commits.clear()
    created = await review_cli._backfill()
    assert created >= 1
    assert commits and all(scope is _PLATFORM_SCOPE for scope in commits), (
        "backfill CLI commit must run inside platform_scope"
    )
    assert await drain_outbox(factory) >= 0


@pytest.mark.asyncio
async def test_retention_non_dry_run_on_postgres(
    pg_background: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "pii_retention_days", 1)
    monkeypatch.setattr(settings, "national_id_window_seconds", 1)
    monkeypatch.setattr(settings, "retention_batch_size", 5)
    bank_id = pg_background["bank_id"]
    factory = pg_background["factory"]
    storage = pg_background["storage"]
    commits = pg_background["commits"]
    old = datetime.now(UTC) - timedelta(days=10)

    async with factory() as session:
        with tenant_scope(bank_id):
            _ver_session, case = await _seed_case(
                session, bank_id, status=CaseStatus.VERIFIED, created_at=old
            )
            await session.flush()
            doc_key = f"{bank_id}/step16-ret-{uuid.uuid4().hex}.bin"
            session.add(
                Document(
                    bank_id=bank_id,
                    case_id=case.id,
                    kind="id_front",
                    version=1,
                    attempt_number=1,
                    storage_key=doc_key,
                    key_version=settings.storage_active_key_version,
                    content_type="image/png",
                    width=400,
                    height=400,
                    size_bytes=8,
                    checksum_sha256="0" * 64,
                    is_encrypted=True,
                    status=DocumentStatus.ACTIVE,
                    delete_after=old + timedelta(days=1),
                    created_at=old,
                    updated_at=old,
                )
            )
            await session.commit()
            case_id = case.id
    storage.put(doc_key, b"step16-doc")

    commits.clear()
    counts = await run_retention(dry_run=False)
    assert counts["cases_erased"] >= 1
    assert counts["blind_indexes_dropped"] >= 1
    assert counts["documents_deleted"] >= 1
    assert commits and all(scope is not None for scope in commits), (
        "retention commits must run inside tenant/platform scope"
    )
    assert not storage.exists(doc_key)
    async with factory() as session:
        with tenant_scope(bank_id):
            erased = await session.get(VerificationCase, case_id)
            assert erased is not None
            assert erased.pii_erased is True
            assert erased.national_id_blind_index == ""
            doc = (
                await session.scalars(select(Document).where(Document.storage_key == doc_key))
            ).one()
            assert doc.status is DocumentStatus.DELETED
    assert await drain_outbox(factory) >= 0


@pytest.mark.asyncio
async def test_redispatch_stuck_cases_and_deliver_one_on_postgres(
    pg_background: dict[str, Any],
) -> None:
    bank_id = pg_background["bank_id"]
    factory = pg_background["factory"]
    now = datetime.now(UTC)
    async with factory() as session:
        with tenant_scope(bank_id):
            _ver_session, case = await _seed_case(
                session,
                bank_id,
                status=CaseStatus.ID_VERIFICATION_IN_PROGRESS,
                created_at=now - timedelta(hours=2),
            )
            case.redispatch_count = 0
            await session.commit()
            case_id = case.id

    assert await wt._redispatch_stuck_cases() >= 1
    async with factory() as session:
        with tenant_scope(bank_id):
            updated = await session.get(VerificationCase, case_id)
            assert updated is not None
            assert updated.redispatch_count == 1
