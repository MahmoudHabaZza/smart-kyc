"""add bank integration and client flow

Revision ID: b9e4a1c7d2f8
Revises: 5bfb63da55a7
Create Date: 2026-11-22 23:40:00.000000

Step 4 adds bank redirect/callback settings, client-reference idempotency for
sessions, consent notice provenance, and allows a Decision to exist for a
pre-case rejection (session only). PostgreSQL cannot remove an enum value on
downgrade, so ``rejected`` intentionally survives a downgrade.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b9e4a1c7d2f8"
down_revision: str | None = "5bfb63da55a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the Step 4 schema."""
    op.add_column(
        "banks",
        sa.Column(
            "allowed_redirect_urls",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )
    op.alter_column("banks", "allowed_redirect_urls", server_default=None)
    op.add_column("banks", sa.Column("callback_url", sa.String(length=2048), nullable=True))
    op.add_column(
        "banks",
        sa.Column(
            "default_language",
            sa.String(length=8),
            nullable=False,
            server_default=sa.text("'ar'"),
        ),
    )
    op.alter_column("banks", "default_language", server_default=None)

    op.add_column(
        "verification_sessions", sa.Column("client_reference", sa.String(length=255), nullable=True)
    )
    op.add_column(
        "verification_sessions",
        sa.Column(
            "language",
            sa.String(length=8),
            nullable=False,
            server_default=sa.text("'ar'"),
        ),
    )
    op.alter_column("verification_sessions", "language", server_default=None)
    op.create_index(
        op.f("ix_verification_sessions_client_reference"),
        "verification_sessions",
        ["client_reference"],
        unique=False,
    )
    op.create_unique_constraint(
        "uq_session_bank_client_reference",
        "verification_sessions",
        ["bank_id", "client_reference"],
    )
    op.execute("ALTER TYPE session_status ADD VALUE IF NOT EXISTS 'rejected'")

    op.add_column("consents", sa.Column("notice_hash", sa.String(length=64), nullable=True))
    op.add_column("consents", sa.Column("language", sa.String(length=8), nullable=True))

    op.drop_constraint("decisions_case_id_key", "decisions", type_="unique")
    op.alter_column("decisions", "case_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column("decisions", sa.Column("session_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_decisions_session_id",
        "decisions",
        "verification_sessions",
        ["session_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint("uq_decisions_case_id", "decisions", ["case_id"])
    op.create_unique_constraint("uq_decisions_session_id", "decisions", ["session_id"])
    op.create_check_constraint(
        "ck_decision_target", "decisions", "case_id IS NOT NULL OR session_id IS NOT NULL"
    )


def downgrade() -> None:
    """Reverse the Step 4 schema (the enum value cannot be removed safely)."""
    op.drop_constraint("ck_decision_target", "decisions", type_="check")
    op.drop_constraint("uq_decisions_session_id", "decisions", type_="unique")
    op.drop_constraint("uq_decisions_case_id", "decisions", type_="unique")
    op.drop_constraint("fk_decisions_session_id", "decisions", type_="foreignkey")
    op.drop_column("decisions", "session_id")
    op.alter_column("decisions", "case_id", existing_type=sa.Uuid(), nullable=False)
    op.create_unique_constraint("decisions_case_id_key", "decisions", ["case_id"])

    op.drop_column("consents", "language")
    op.drop_column("consents", "notice_hash")

    op.drop_constraint("uq_session_bank_client_reference", "verification_sessions", type_="unique")
    op.drop_index(
        op.f("ix_verification_sessions_client_reference"), table_name="verification_sessions"
    )
    op.drop_column("verification_sessions", "language")
    op.drop_column("verification_sessions", "client_reference")

    op.drop_column("banks", "default_language")
    op.drop_column("banks", "callback_url")
    op.drop_column("banks", "allowed_redirect_urls")
