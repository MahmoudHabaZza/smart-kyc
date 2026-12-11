"""Tests for audit sanitization, hash-chain integrity and audit endpoints."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.enums import AuditAction, AuditActorType, UserRole
from app.modules.audit import verify_chain as audit_cli
from app.modules.audit.models import AuditLog
from app.modules.audit.sanitizer import REDACTED, sanitize_metadata
from app.modules.audit.schema import SQLITE_AUDIT_TRIGGERS
from app.modules.audit.service import (
    ChainVerification,
    _is_lock_timeout,
    _lock_timeout_error,
    hash_of_entry,
    record,
    verify_chain,
)
from app.modules.auth.security import create_access_token
from app.modules.auth.service import create_user, suspend_user, update_user


def _headers(user_id: uuid.UUID, role: UserRole) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role)}"}


def test_audit_lock_timeout_has_stable_error_code() -> None:
    class LockTimeout:
        sqlstate = "55P03"

    from sqlalchemy.exc import DBAPIError

    original = LockTimeout()
    error = DBAPIError("statement", None, original)
    assert _is_lock_timeout(error)
    mapped = _lock_timeout_error()
    assert mapped.code.value == "AUDIT_LOCK_TIMEOUT"
    assert mapped.status_code == 503


def test_sanitizer_removes_pii_from_metadata() -> None:
    raw: dict[str, Any] = {
        "full_name": "Ahmed Mohamed",
        "national_id": "25010123456789",
        "email": "ahmed@example.com",
        "nested": {"address": "Cairo", "reason_code": "DOC_OK"},
        "notes": "Applicant 25010123456789 wrote to ahmed@example.com",
        "attempt_count": 2,
    }

    clean = sanitize_metadata(raw)

    assert clean["full_name"] == REDACTED
    assert clean["national_id"] == REDACTED
    assert clean["email"] == REDACTED
    assert clean["nested"]["address"] == REDACTED
    assert clean["nested"]["reason_code"] == "DOC_OK"
    assert clean["attempt_count"] == 2
    assert "Ahmed Mohamed" not in json.dumps(clean)
    assert "25010123456789" not in json.dumps(clean)
    assert "ahmed@example.com" not in json.dumps(clean)


async def test_record_audit_maintains_a_monotonic_hash_chain(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        first = await record(
            session,
            action="test.first",
            target_type="user",
            target_id=uuid.uuid4(),
            metadata={"reason_code": "OK"},
        )
        second = await record(
            session,
            action="test.second",
            target_type="case",
            target_id=uuid.uuid4(),
            metadata={"attempt": 2},
        )
        await session.commit()

        assert (first.sequence_number, second.sequence_number) == (1, 2)
        assert first.prev_hash == "0" * 64
        assert second.prev_hash == first.hash
        assert hash_of_entry(first) == first.hash
        assert hash_of_entry(second) == second.hash

        result = await verify_chain(session)
        assert result.valid is True
        assert result.entries_checked == 2


async def test_user_management_actions_are_audited(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    async with session_factory() as session:
        created = await create_user(
            session,
            email="new.reviewer@example.com",
            full_name="New Reviewer",
            password="Password123!",
            role=UserRole.BANK_REVIEWER,
            bank_id=seeded["bank_a"],
            actor_id=seeded["admin"],
        )
        await update_user(
            session,
            created.id,
            actor_id=seeded["admin"],
            full_name="Renamed Reviewer",
        )
        await suspend_user(session, created.id, actor_id=seeded["admin"])
        await session.commit()

    async with session_factory() as session:
        entries = (await session.scalars(select(AuditLog).order_by(AuditLog.sequence_number))).all()
        assert [entry.action for entry in entries] == [
            AuditAction.USER_CREATED.value,
            AuditAction.USER_UPDATED.value,
            AuditAction.USER_SUSPENDED.value,
        ]
        assert {entry.actor_id for entry in entries} == {seeded["admin"]}
        assert (await verify_chain(session)).valid is True


async def test_concurrent_appends_do_not_fork_the_chain(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async def append(action: str) -> int:
        async with session_factory() as session:
            entry = await record(session, action=action, target_type="test")
            await session.commit()
            return entry.sequence_number

    sequences = await asyncio.gather(*(append(f"test.concurrent.{index}") for index in range(4)))

    assert sorted(sequences) == [1, 2, 3, 4]
    async with session_factory() as session:
        result = await verify_chain(session)
        assert result.valid is True
        assert result.entries_checked == 4


async def test_database_trigger_blocks_update_and_delete(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        entry = await record(session, action="test.immutable", target_type="test")
        await session.commit()
        entry_id = entry.id.hex

    async with session_factory() as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text("UPDATE audit_logs SET action = 'tampered' WHERE id = :id"),
                {"id": entry_id},
            )
            await session.commit()
        await session.rollback()

    async with session_factory() as session:
        with pytest.raises(IntegrityError):
            await session.execute(text("DELETE FROM audit_logs WHERE id = :id"), {"id": entry_id})
            await session.commit()
        await session.rollback()

    async with session_factory() as session:
        assert len((await session.scalars(select(AuditLog))).all()) == 1


async def test_verify_chain_detects_tampering_and_reports_the_sequence(
    session_factory: async_sessionmaker[AsyncSession],
    api_client: TestClient,
    seeded: dict[str, Any],
) -> None:
    async with session_factory() as session:
        await record(session, action="test.one", target_type="test")
        await record(session, action="test.two", target_type="test")
        await session.commit()

    async with session_factory() as session:
        # Deliberately bypass the append-only trigger to simulate DB compromise.
        await session.execute(text("DROP TRIGGER trg_audit_logs_no_update"))
        await session.execute(
            text("UPDATE audit_logs SET metadata = :metadata WHERE sequence_number = 1"),
            {"metadata": json.dumps({"tampered": True})},
        )
        await session.execute(text(SQLITE_AUDIT_TRIGGERS[0]))
        await session.commit()

        result = await verify_chain(session)

    assert result.valid is False
    assert result.first_broken_sequence == 1
    assert "tampering" in (result.reason or "")

    response = api_client.get(
        "/audit/verify", headers=_headers(seeded["admin"], UserRole.PLATFORM_ADMIN)
    )
    assert response.status_code == 200
    assert response.json() == {
        "valid": False,
        "entries_checked": 1,
        "first_broken_sequence": 1,
        "reason": "entry hash mismatch (tampering detected)",
    }


@pytest.mark.parametrize(("valid", "expected_exit"), [(True, 0), (False, 1)])
def test_verify_chain_cli_exit_code_reflects_the_result(
    monkeypatch: pytest.MonkeyPatch, valid: bool, expected_exit: int
) -> None:
    class FakeSessionContext:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_: object) -> None:
            return None

    class FakeEngine:
        async def dispose(self) -> None:
            return None

    async def fake_verify(_: object) -> ChainVerification:
        return ChainVerification(valid=valid, entries_checked=1)

    monkeypatch.setattr(audit_cli, "SessionFactory", lambda: FakeSessionContext())
    monkeypatch.setattr(audit_cli, "engine", FakeEngine())
    monkeypatch.setattr(audit_cli, "verify_chain", fake_verify)

    assert audit_cli.main() == expected_exit


async def test_audit_logs_endpoint_filters_and_paginates(
    api_client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
    seeded: dict[str, Any],
) -> None:
    async with session_factory() as session:
        created = await create_user(
            session,
            email="filter.reviewer@example.com",
            full_name="Filter Reviewer",
            password="Password123!",
            role=UserRole.BANK_REVIEWER,
            bank_id=seeded["bank_a"],
            actor_id=seeded["admin"],
        )
        await session.commit()

    params = {
        "action": AuditAction.USER_CREATED.value,
        "actor": str(seeded["admin"]),
        "target": str(created.id),
        "bank_id": str(seeded["bank_a"]),
        "from": "2000-01-01T00:00:00",
        "to": "2100-01-01T00:00:00",
        "limit": 1,
        "offset": 0,
    }
    headers = _headers(seeded["auditor"], UserRole.AUDITOR)

    response = api_client.get("/audit/logs", params=params, headers=headers)
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 1
    assert rows[0]["action"] == AuditAction.USER_CREATED.value
    assert rows[0]["actor_type"] == AuditActorType.USER.value
    assert rows[0]["actor_id"] == str(seeded["admin"])
    assert rows[0]["target_id"] == str(created.id)
    assert rows[0]["bank_id"] == str(seeded["bank_a"])
    assert rows[0]["metadata"]["role"] == UserRole.BANK_REVIEWER.value

    params["offset"] = 1
    assert api_client.get("/audit/logs", params=params, headers=headers).json() == []
