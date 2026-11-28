"""add Step 9 automated verification metadata

Revision ID: f7c2a9d4b6e1
Revises: e4b7c1a9d3f2
Create Date: 2026-11-28 12:00:00.000000

Step 9 adds completeness, blacklist and government checks plus platform-owned
FAKE mock datasets. Existing banks receive validated default external gates so
no deployment is left without configuration. Enum labels added here are retained
on downgrade for the same PostgreSQL safety reason as Steps 7 and 8.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7c2a9d4b6e1"
down_revision: str | None = "e4b7c1a9d3f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_EXTERNAL_THRESHOLDS: dict[str, object] = {
    "gov_name_similarity_min": 0.80,
    "blacklist_name_only_action": "reject",
}

_NEW_CASE_STATUSES = ("automated_checks_passed",)
_NEW_STAGE_TYPES = (
    "completeness_check",
    "blacklist_screening",
    "government_check",
    "automated_checks_result",
)


def upgrade() -> None:
    """Add automated progress, external gates and FAKE reference datasets."""
    for value in _NEW_CASE_STATUSES:
        op.execute(f"ALTER TYPE case_status ADD VALUE IF NOT EXISTS '{value}'")
    for value in _NEW_STAGE_TYPES:
        op.execute(f"ALTER TYPE stage_type ADD VALUE IF NOT EXISTS '{value}'")

    op.add_column("verification_cases", sa.Column("automated_current_stage", sa.String(64)))
    op.add_column(
        "verification_cases",
        sa.Column(
            "automated_failure_codes", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
    )
    op.add_column(
        "verification_cases",
        sa.Column(
            "blacklist_status",
            sa.String(32),
            nullable=False,
            server_default=sa.text("'not_run'"),
        ),
    )
    op.add_column(
        "verification_cases",
        sa.Column(
            "government_status",
            sa.String(32),
            nullable=False,
            server_default=sa.text("'not_run'"),
        ),
    )
    for column in (
        "automated_failure_codes",
        "blacklist_status",
        "government_status",
    ):
        op.alter_column("verification_cases", column, server_default=None)

    op.add_column(
        "scoring_configs",
        sa.Column("external_thresholds", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )
    op.alter_column("scoring_configs", "external_thresholds", server_default=None)

    op.create_table(
        "external_scenario_overrides",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "bank_id",
            sa.Uuid(),
            sa.ForeignKey("banks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "case_id",
            sa.Uuid(),
            sa.ForeignKey("verification_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("component", sa.String(32), nullable=False),
        sa.Column("scenario", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", "component", name="uq_external_scenario_override_target"),
    )
    op.create_index(
        op.f("ix_external_scenario_overrides_bank_id"),
        "external_scenario_overrides",
        ["bank_id"],
    )
    op.create_index(
        op.f("ix_external_scenario_overrides_case_id"),
        "external_scenario_overrides",
        ["case_id"],
    )

    op.create_table(
        "mock_gov_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("national_id", sa.String(64), nullable=False),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("date_of_birth", sa.String(32), nullable=False),
        sa.Column("gender", sa.String(16), nullable=False),
        sa.Column("registered_address", sa.String(500), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_mock_gov_records_national_id"),
        "mock_gov_records",
        ["national_id"],
        unique=True,
    )

    op.create_table(
        "mock_blacklist_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("national_id", sa.String(64), nullable=True),
        sa.Column("full_name", sa.String(200), nullable=True),
        sa.Column("list_type", sa.String(32), nullable=False),
        sa.Column("notes", sa.String(500), nullable=True),
        sa.CheckConstraint(
            "national_id IS NOT NULL OR full_name IS NOT NULL",
            name="ck_mock_blacklist_entry_identity",
        ),
        sa.CheckConstraint(
            "list_type IN ('criminal', 'terrorism', 'financial_compliance')",
            name="ck_mock_blacklist_list_type",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_mock_blacklist_entries_national_id",
        "mock_blacklist_entries",
        ["national_id"],
    )

    connection = op.get_bind()
    bank_ids = connection.execute(sa.text("SELECT id FROM banks")).scalars().all()
    payload = json.dumps(_DEFAULT_EXTERNAL_THRESHOLDS)
    for bank_id in bank_ids:
        connection.execute(
            sa.text(
                "UPDATE scoring_configs SET external_thresholds = :thresholds "
                "WHERE bank_id = :bank_id"
            ),
            {"bank_id": str(bank_id), "thresholds": payload},
        )


def downgrade() -> None:
    """Remove Step 9 tables/columns; enum labels remain for deployed safety."""
    op.drop_index("ix_mock_blacklist_entries_national_id", table_name="mock_blacklist_entries")
    op.drop_table("mock_blacklist_entries")
    op.drop_index(op.f("ix_mock_gov_records_national_id"), table_name="mock_gov_records")
    op.drop_table("mock_gov_records")
    op.drop_index(
        op.f("ix_external_scenario_overrides_case_id"),
        table_name="external_scenario_overrides",
    )
    op.drop_index(
        op.f("ix_external_scenario_overrides_bank_id"),
        table_name="external_scenario_overrides",
    )
    op.drop_table("external_scenario_overrides")
    op.drop_column("scoring_configs", "external_thresholds")
    op.drop_column("verification_cases", "government_status")
    op.drop_column("verification_cases", "blacklist_status")
    op.drop_column("verification_cases", "automated_failure_codes")
    op.drop_column("verification_cases", "automated_current_stage")
