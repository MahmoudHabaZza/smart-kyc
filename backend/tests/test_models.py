"""Structural guarantees: UUID PKs, UTC timestamps and tenancy markers."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import Uuid
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapper

import app.db.models as _all_models  # noqa: F401  # register every table
from app.core.enums import DocumentKind
from app.db.base import Base, PlatformManaged
from app.db.tenancy import TenantScoped, platform_scope
from app.modules.banks.models import Bank
from app.modules.cases.models import VerificationCase
from tests.conftest import assert_platform_managed_model

EXPECTED_TENANT_TABLES = {
    "ai_scenario_overrides",
    "verification_sessions",
    "consents",
    "verification_cases",
    "case_stage_attempts",
    "stage_results",
    "documents",
    "decisions",
    "decision_deliveries",
    "scoring_configs",
    "score_evaluations",
    "biometric_thresholds",
    "personal_info_corrections",
    "external_scenario_overrides",
    "review_tasks",
    "review_notifications",
    "review_notification_receipts",
    "review_actions",
}

EXPECTED_PLATFORM_TABLES = {
    "banks",
    "bank_api_keys",
    "users",
    "audit_logs",
    "audit_chain_head",
    "mock_gov_records",
    "mock_blacklist_entries",
}


def test_every_table_has_uuid_pk_and_utc_timestamps() -> None:
    for mapper in Base.registry.mappers:
        mapped: Mapper[object] = mapper
        columns = {column.key: column for column in mapped.columns}
        assert "id" in columns
        assert isinstance(columns["id"].type, Uuid)
        for timestamp in ("created_at", "updated_at"):
            assert timestamp in columns
            assert columns[timestamp].type.timezone is True


def test_tenancy_markers_match_the_expected_table_sets() -> None:
    tenant_tables = {
        mapper.local_table.name
        for mapper in Base.registry.mappers
        if issubclass(mapper.class_, TenantScoped)
    }
    platform_tables = {
        mapper.local_table.name
        for mapper in Base.registry.mappers
        if issubclass(mapper.class_, PlatformManaged)
    }

    assert tenant_tables == EXPECTED_TENANT_TABLES
    assert platform_tables == EXPECTED_PLATFORM_TABLES
    assert tenant_tables.isdisjoint(platform_tables)


def test_platform_managed_helper_enforces_the_future_mock_table_rule() -> None:
    """The shared helper accepts platform tables and rejects tenant-owned ones."""
    assert_platform_managed_model(Bank)
    with pytest.raises(AssertionError):
        assert_platform_managed_model(VerificationCase)


def test_document_kind_has_no_legacy_id_image() -> None:
    """The Step 2 legacy label is gone; Step 6.1 adds the ID portrait crop."""
    assert not hasattr(DocumentKind, "ID_IMAGE")
    assert {kind.value for kind in DocumentKind} == {
        "id_front",
        "selfie",
        "extracted_portrait",
        "id_portrait",
    }


def test_mock_prefixed_tables_must_be_platform_managed() -> None:
    """Any future ``mock_*`` table is platform reference data, never tenant-owned."""
    mock_mappers = [
        mapper for mapper in Base.registry.mappers if mapper.local_table.name.startswith("mock_")
    ]
    for mapper in mock_mappers:
        assert_platform_managed_model(mapper.class_)

    # Exercise the guard itself so it cannot silently become a no-op.
    tenant_mock = type("_TenantMockTable", (TenantScoped,), {})
    platform_mock = type("_PlatformMockTable", (PlatformManaged,), {})
    with pytest.raises(AssertionError):
        assert_platform_managed_model(tenant_mock)
    assert_platform_managed_model(platform_mock)


async def test_uuid_primary_key_default_generates_uuid4(
    session_factory: async_sessionmaker[AsyncSession], seeded: dict[str, Any]
) -> None:
    from app.modules.banks.models import Bank

    async with session_factory() as session:
        with platform_scope():
            bank = Bank(name="Default Check", code="DEF")
            session.add(bank)
            await session.flush()

    assert isinstance(bank.id, uuid.UUID)
    assert bank.id.version == 4
