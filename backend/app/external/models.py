"""Platform-level mock datasets and tenant-scoped dev scenario overrides.

IMPORTANT: the ``mock_*`` tables hold FAKE reference data for deterministic
tests and demos only. They must never contain real government or sanctions
records, and they are deliberately platform-managed rather than tenant-owned:
every bank queries the same shared fake registry.
"""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, PlatformManaged, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.tenancy import TenantScoped
from app.external.enums import BlacklistListType


class MockGovRecord(Base, UUIDPrimaryKeyMixin, TimestampMixin, PlatformManaged):
    """FAKE government registry row (never real personal data)."""

    __tablename__ = "mock_gov_records"

    national_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    date_of_birth: Mapped[str] = mapped_column(String(32), nullable=False)
    gender: Mapped[str] = mapped_column(String(16), nullable=False)
    registered_address: Mapped[str | None] = mapped_column(String(500))


class MockBlacklistEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin, PlatformManaged):
    """FAKE blacklist row: an ID, a name, or both (never real person data)."""

    __tablename__ = "mock_blacklist_entries"
    __table_args__ = (
        CheckConstraint(
            "national_id IS NOT NULL OR full_name IS NOT NULL",
            name="ck_mock_blacklist_entry_identity",
        ),
        CheckConstraint(
            "list_type IN ('criminal', 'terrorism', 'financial_compliance')",
            name="ck_mock_blacklist_list_type",
        ),
        Index("ix_mock_blacklist_entries_national_id", "national_id"),
    )

    national_id: Mapped[str | None] = mapped_column(String(64))
    full_name: Mapped[str | None] = mapped_column(String(200))
    list_type: Mapped[str] = mapped_column(String(32), nullable=False)
    notes: Mapped[str | None] = mapped_column(String(500))


class ExternalScenarioOverride(Base, UUIDPrimaryKeyMixin, TimestampMixin, TenantScoped):
    """A dev-only scenario selection for one case and one external service."""

    __tablename__ = "external_scenario_overrides"
    __table_args__ = (
        UniqueConstraint("case_id", "component", name="uq_external_scenario_override_target"),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    component: Mapped[str] = mapped_column(String(32), nullable=False)
    scenario: Mapped[str] = mapped_column(String(64), nullable=False)


# Kept as a module-level constant so the migration and tests agree on the
# permitted list type labels without importing a database enum type.
BLACKLIST_LIST_TYPES = tuple(item.value for item in BlacklistListType)
