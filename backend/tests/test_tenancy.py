"""Bank A can never read, modify or delete bank B's tenant-owned data."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.crypto import blind_index
from app.core.enums import DecisionOutcome, DecisionSource, DocumentKind, Gender
from app.core.errors import MissingTenantContextError, TenantAccessDeniedError
from app.db.repository import TenantRepository
from app.db.tenancy import platform_scope, tenant_scope
from app.modules.auth.models import User
from app.modules.banks.models import Bank
from app.modules.cases.models import CaseStatus, Document, VerificationCase
from app.modules.decisions.models import Decision
from app.modules.sessions.models import VerificationSession


def _case_bundle(
    bank_id: uuid.UUID, national_id: str
) -> tuple[VerificationSession, VerificationCase, Document, Decision]:
    """One complete set of tenant-owned rows for a bank."""
    session_entity = VerificationSession(
        id=uuid.uuid4(),
        bank_id=bank_id,
        token_hash=hashlib.sha256(national_id.encode()).hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    case = VerificationCase(
        id=uuid.uuid4(),
        bank_id=bank_id,
        session_id=session_entity.id,
        full_name="Ahmed Ali",
        date_of_birth="1995-05-01",
        address="Cairo, Egypt",
        national_id=national_id,
        national_id_blind_index=blind_index(national_id),
        gender=Gender.MALE,
    )
    document = Document(
        id=uuid.uuid4(),
        bank_id=bank_id,
        case_id=case.id,
        kind=DocumentKind.ID_FRONT,
        storage_key=f"encrypted/{national_id}/id.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        checksum_sha256="a" * 64,
    )
    decision = Decision(
        id=uuid.uuid4(),
        bank_id=bank_id,
        case_id=case.id,
        decision=DecisionOutcome.PENDING_MANUAL_REVIEW,
        reason_codes=["LOW_SCORE"],
        breakdown={"scores": {}, "weights": {}},
        source=DecisionSource.AUTOMATED,
    )
    return session_entity, case, document, decision


@pytest.fixture
async def cross_bank_data(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> dict[str, Any]:
    """Seed a full case for each bank."""
    bank_a = _case_bundle(seeded["bank_a"], "10000000000001")
    bank_b = _case_bundle(seeded["bank_b"], "20000000000002")
    async with session_factory() as session:
        with platform_scope():
            session.add_all([*bank_a, *bank_b])
            await session.commit()
    return {**seeded, "case_a": bank_a, "case_b": bank_b}


async def test_guessed_ids_from_another_bank_are_invisible(
    session_factory: async_sessionmaker[AsyncSession], cross_bank_data: dict[str, Any]
) -> None:
    bank_b = cross_bank_data["case_b"]
    bank_a_id = cross_bank_data["bank_a"]

    async with session_factory() as session:
        with tenant_scope(bank_a_id):
            assert await TenantRepository(session, VerificationSession).get(bank_b[0].id) is None
            assert await TenantRepository(session, VerificationCase).get(bank_b[1].id) is None
            assert await TenantRepository(session, Document).get(bank_b[2].id) is None
            assert await TenantRepository(session, Decision).get(bank_b[3].id) is None

            for model, target_id in (
                (VerificationSession, bank_b[0].id),
                (VerificationCase, bank_b[1].id),
                (Document, bank_b[2].id),
                (Decision, bank_b[3].id),
            ):
                result = await session.execute(
                    select(model).where(model.id == target_id)  # type: ignore[attr-defined]
                )
                assert result.scalar_one_or_none() is None


async def test_list_queries_only_return_the_active_banks_rows(
    session_factory: async_sessionmaker[AsyncSession], cross_bank_data: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with tenant_scope(cross_bank_data["bank_a"]):
            cases = (await session.execute(select(VerificationCase))).scalars().all()
            documents = (await session.execute(select(Document))).scalars().all()
            decisions = (await session.execute(select(Decision))).scalars().all()

    assert len(cases) == 1
    assert cases[0].id == cross_bank_data["case_a"][1].id
    assert {document.id for document in documents} == {cross_bank_data["case_a"][2].id}
    assert {decision.id for decision in decisions} == {cross_bank_data["case_a"][3].id}


async def test_modifying_or_deleting_another_banks_row_is_rejected(
    session_factory: async_sessionmaker[AsyncSession], cross_bank_data: dict[str, Any]
) -> None:
    foreign_case_id = cross_bank_data["case_b"][1].id
    bank_a_id = cross_bank_data["bank_a"]

    async with session_factory() as session:
        with platform_scope():
            foreign_case = await session.get(VerificationCase, foreign_case_id)
        assert foreign_case is not None
        with tenant_scope(bank_a_id), pytest.raises(TenantAccessDeniedError):
            foreign_case.status = CaseStatus.REJECTED
            await session.flush()

    async with session_factory() as session:
        with platform_scope():
            foreign_document = await session.get(Document, cross_bank_data["case_b"][2].id)
        assert foreign_document is not None
        with tenant_scope(bank_a_id), pytest.raises(TenantAccessDeniedError):
            await session.delete(foreign_document)
            await session.flush()


async def test_created_rows_cannot_claim_another_bank_id(
    session_factory: async_sessionmaker[AsyncSession], cross_bank_data: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with tenant_scope(cross_bank_data["bank_a"]), pytest.raises(TenantAccessDeniedError):
            session.add(
                VerificationCase(
                    id=uuid.uuid4(),
                    bank_id=cross_bank_data["bank_b"],
                    session_id=cross_bank_data["case_a"][0].id,
                    full_name="Smuggler",
                    date_of_birth="1990-01-01",
                    address="Cairo",
                    national_id="30000000000003",
                    national_id_blind_index=blind_index("30000000000003"),
                    gender=Gender.MALE,
                )
            )
            await session.flush()


async def test_query_without_tenant_context_fails_closed(
    session_factory: async_sessionmaker[AsyncSession], cross_bank_data: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with pytest.raises(MissingTenantContextError):
            await session.execute(select(VerificationCase))


async def test_platform_tables_are_not_tenant_filtered(
    session_factory: async_sessionmaker[AsyncSession], cross_bank_data: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with tenant_scope(cross_bank_data["bank_a"]):
            banks = (await session.execute(select(Bank))).scalars().all()
            users = (await session.execute(select(User))).scalars().all()

    assert len(banks) == 2
    # Platform users from every role remain visible regardless of the tenant
    # scope; the two bank reviewers must both be present.
    user_ids = {user.id for user in users}
    assert {cross_bank_data["reviewer_a"], cross_bank_data["reviewer_b"]} <= user_ids


async def test_explicit_platform_scope_can_read_all_tenants(
    session_factory: async_sessionmaker[AsyncSession], cross_bank_data: dict[str, Any]
) -> None:
    async with session_factory() as session:
        with platform_scope():
            cases = (await session.execute(select(VerificationCase))).scalars().all()

    assert len(cases) == 2
