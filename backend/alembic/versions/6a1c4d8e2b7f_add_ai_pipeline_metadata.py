"""add AI pipeline metadata

Revision ID: 6a1c4d8e2b7f
Revises: f4a7c2e9b1d8
Create Date: 2026-11-23 14:00:00.000000

Step 6 adds the ERROR AI status, provider telemetry on stage results, and a
development-only table for per-case mock scenario overrides. The override table
is tenant-scoped because it references a case; it contains no PII, image bytes
or business data. Enum values are never removed on downgrade.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6a1c4d8e2b7f"
down_revision: str | None = "f4a7c2e9b1d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STAGE_RESULT_COLUMNS = (
    ("provider_name", "unknown"),
    ("provider_version", "unknown"),
)


def upgrade() -> None:
    """Extend stage-result telemetry and create the dev scenario table."""
    op.execute("ALTER TYPE ai_status ADD VALUE IF NOT EXISTS 'error'")

    for name, default in _STAGE_RESULT_COLUMNS:
        op.add_column(
            "stage_results",
            sa.Column(name, sa.String(length=100), nullable=False, server_default=default),
        )
        op.alter_column("stage_results", name, server_default=None)
    op.add_column(
        "stage_results",
        sa.Column("duration_ms", sa.Float(), nullable=False, server_default=sa.text("0")),
    )
    op.alter_column("stage_results", "duration_ms", server_default=None)
    op.add_column("stage_results", sa.Column("error_code", sa.String(length=64), nullable=True))

    op.create_table(
        "ai_scenario_overrides",
        sa.Column("component", sa.String(length=64), nullable=False),
        sa.Column("scenario", sa.String(length=64), nullable=False),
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
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["bank_id"], ["banks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["case_id"], ["verification_cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", "component", name="uq_ai_scenario_override_target"),
    )
    op.create_index(op.f("ix_ai_scenario_overrides_bank_id"), "ai_scenario_overrides", ["bank_id"])
    op.create_index(op.f("ix_ai_scenario_overrides_case_id"), "ai_scenario_overrides", ["case_id"])


def downgrade() -> None:
    """Reverse Step 6 columns/tables; the ERROR enum value is retained."""
    op.drop_index(op.f("ix_ai_scenario_overrides_case_id"), table_name="ai_scenario_overrides")
    op.drop_index(op.f("ix_ai_scenario_overrides_bank_id"), table_name="ai_scenario_overrides")
    op.drop_table("ai_scenario_overrides")

    op.drop_column("stage_results", "error_code")
    op.drop_column("stage_results", "duration_ms")
    for name, _default in reversed(_STAGE_RESULT_COLUMNS):
        op.drop_column("stage_results", name)
