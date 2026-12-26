from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.enums import DecisionOutcome, DecisionSource, DocumentKind, DocumentStatus
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.audit.models import AuditLog
from app.modules.cases.models import CaseStatus, Document, VerificationCase
from app.modules.client.correction import PersonalInfoCorrection
from app.modules.decisions.models import Decision
from app.modules.decisions.service import create_decision
from app.modules.retention import cli as retention_cli
from app.modules.retention import service as retention
from app.modules.review.models import (
    ReviewAction,
    ReviewOrigin,
    ReviewResolution,
    ReviewTask,
    ReviewTaskStatus,
)
from app.storage.service import EncryptedFileStore
from tests.test_step6_pipeline import _seed_case


@pytest.mark.asyncio
async def test_retention_cli_disposes_engine_on_run_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    loops: list[asyncio.AbstractEventLoop] = []

    async def fake_run_retention(*, dry_run: bool) -> dict[str, int]:
        assert dry_run is True
        loops.append(asyncio.get_running_loop())
        return {"cases_erased": 0, "blind_indexes_dropped": 0, "documents_deleted": 0}

    async def fake_dispose() -> None:
        loops.append(asyncio.get_running_loop())

    monkeypatch.setattr(retention_cli, "run_retention", fake_run_retention)
    monkeypatch.setattr(retention_cli, "engine", SimpleNamespace(dispose=fake_dispose))

    result = await retention_cli._run(dry_run=True)

    assert result["cases_erased"] == 0
    assert len(loops) == 2
    assert loops[0] is loops[1]


@pytest.mark.asyncio
async def test_retention_dry_run_real_idempotency_storage_and_decision_preservation(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, object],
    document_store: EncryptedFileStore,
    api_client: TestClient,
    bank_api_keys: dict[str, str],
) -> None:
    bank_id = seeded["bank_a"]
    assert isinstance(bank_id, uuid.UUID)
    case = await _seed_case(session_factory, bank_id, status=CaseStatus.VERIFIED)
    now = datetime.now(UTC)
    old = now - timedelta(days=400)
    async with session_factory() as session:
        with tenant_scope(bank_id):
            entity = await session.get(VerificationCase, case.id)
            assert entity is not None
            entity.created_at = old
            entity.national_id_blind_index = "blind-index-test"
            entity.ocr_data = {"full_name": "Sensitive OCR"}
            stored = await document_store.write(bank_id, case.id, b"encrypted fake document")
            document = Document(
                bank_id=bank_id,
                case_id=case.id,
                kind=DocumentKind.ID_FRONT,
                version=1,
                attempt_number=1,
                storage_key=stored.storage_key,
                key_version=stored.key_version,
                content_type="image/jpeg",
                width=320,
                height=320,
                size_bytes=20,
                checksum_sha256="a" * 64,
                status=DocumentStatus.ACTIVE,
                delete_after=now - timedelta(days=1),
            )
            session.add(document)
            session.add(
                PersonalInfoCorrection(
                    bank_id=bank_id,
                    case_id=case.id,
                    version=1,
                    changed_fields=["full_name"],
                    previous_values={"full_name": "old"},
                    corrected_values={"full_name": "new"},
                )
            )
            task = ReviewTask(
                bank_id=bank_id,
                case_id=case.id,
                origin=ReviewOrigin.ID,
                status=ReviewTaskStatus.RESOLVED,
                resolution=ReviewResolution.APPROVED,
                resolved_at=now,
            )
            session.add(task)
            await session.flush()
            session.add(
                ReviewAction(
                    bank_id=bank_id,
                    task_id=task.id,
                    case_id=case.id,
                    reviewer_user_id=seeded["reviewer_a"],
                    action="approve",
                    outcome="approved",
                    reason_code="",
                    justification="Sensitive reviewer explanation",
                )
            )
            decision = await create_decision(
                session,
                bank_id=bank_id,
                case_id=case.id,
                outcome=DecisionOutcome.VERIFIED,
                source=DecisionSource.AUTOMATED,
                reason_codes=[],
            )
            await session.commit()
            decision_id = decision.id
            original_payload = decision.payload
            original_signature = decision.signature
            original_audit_hashes = list(
                (
                    await session.scalars(
                        select(AuditLog.hash)
                        .where(AuditLog.bank_id == bank_id)
                        .order_by(AuditLog.sequence_number)
                    )
                ).all()
            )

    settings = retention.get_settings()
    monkeypatch.setattr(
        retention,
        "get_settings",
        lambda: settings.model_copy(
            update={
                "pii_retention_days": 365,
                "national_id_window_seconds": 86400,
                "retention_batch_size": 100,
            }
        ),
    )
    monkeypatch.setattr(retention, "SessionFactory", session_factory)
    monkeypatch.setattr(retention, "get_document_store", lambda: document_store)
    preview = await retention.run_retention(dry_run=True, now=now)
    assert preview == {"cases_erased": 1, "blind_indexes_dropped": 1, "documents_deleted": 1}
    assert await document_store.exists(stored.storage_key)
    async with session_factory() as session:
        with tenant_scope(bank_id):
            unchanged = await session.get(VerificationCase, case.id)
            assert unchanged is not None and unchanged.full_name != retention.TOMBSTONE

    applied = await retention.run_retention(now=now)
    assert applied == preview
    assert not await document_store.exists(stored.storage_key)
    again = await retention.run_retention(now=now)
    assert again == {"cases_erased": 0, "blind_indexes_dropped": 0, "documents_deleted": 0}

    async with session_factory() as session:
        with platform_scope():
            redacted = await session.get(VerificationCase, case.id)
            decision_after = await session.get(Decision, decision_id)
            correction = await session.scalar(
                select(PersonalInfoCorrection).where(PersonalInfoCorrection.case_id == case.id)
            )
            action = await session.scalar(
                select(ReviewAction).where(ReviewAction.case_id == case.id)
            )
            events = list(
                (
                    await session.scalars(
                        select(AuditLog).where(
                            AuditLog.action.in_(("retention_run", "retention_erased")),
                            AuditLog.target_id.in_((str(case.id),)),
                        )
                    )
                ).all()
            )
            run_event = await session.scalar(
                select(AuditLog).where(AuditLog.action == "retention_run")
            )
            all_audit_hashes = list(
                (
                    await session.scalars(
                        select(AuditLog.hash)
                        .where(AuditLog.bank_id == bank_id)
                        .order_by(AuditLog.sequence_number)
                    )
                ).all()
            )
            assert redacted is not None and redacted.full_name == retention.TOMBSTONE
            assert redacted.national_id == retention.TOMBSTONE
            assert redacted.ocr_data == retention.JSON_TOMBSTONE
            assert redacted.national_id_blind_index == ""
            assert correction is not None and correction.previous_values == retention.JSON_TOMBSTONE
            assert action is not None and action.justification == retention.TOMBSTONE
            assert decision_after is not None
            assert decision_after.payload == original_payload
            assert decision_after.signature == original_signature
            assert [event.action for event in events] == ["retention_erased"]
            assert events[0].event_metadata == {}
            assert run_event is not None
            assert set(run_event.event_metadata) == {
                "cases_erased",
                "blind_indexes_dropped",
                "documents_deleted",
            }
            assert all_audit_hashes[: len(original_audit_hashes)] == original_audit_hashes
            for value in ("Sensitive OCR", "old", "new", "Sensitive reviewer explanation"):
                assert value not in str(events[0].event_metadata)

    pull = api_client.get(
        f"/bank/sessions/{case.session_id}/decision",
        headers={"X-API-Key": bank_api_keys["a"].reveal()},
    )
    assert pull.status_code == 200
    assert pull.json()["state"] == "FINAL"
    assert pull.json()["payload"] is not None


@pytest.mark.asyncio
async def test_retention_never_changes_nonterminal_case(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, object],
) -> None:
    bank_id = seeded["bank_a"]
    assert isinstance(bank_id, uuid.UUID)
    case = await _seed_case(session_factory, bank_id, status=CaseStatus.ID_VERIFICATION_IN_PROGRESS)
    async with session_factory() as session:
        with tenant_scope(bank_id):
            entity = await session.get(VerificationCase, case.id)
            assert entity is not None
            entity.created_at = datetime.now(UTC) - timedelta(days=900)
            await session.commit()
    settings = retention.get_settings()
    monkeypatch.setattr(
        retention, "get_settings", lambda: settings.model_copy(update={"pii_retention_days": 1})
    )
    monkeypatch.setattr(retention, "SessionFactory", session_factory)
    result = await retention.run_retention(dry_run=False)
    assert result["cases_erased"] == 0
    async with session_factory() as session:
        with tenant_scope(bank_id):
            entity = await session.get(VerificationCase, case.id)
            assert entity is not None and entity.full_name != retention.TOMBSTONE
