"""add auth and audit log

Revision ID: 5bfb63da55a7
Revises: 9f1c2a7b4d3e
Create Date: 2026-11-22 22:46:00.477175

The users table already exists from the initial migration; this revision adds
the tamper-evident audit tables, seeds the singleton chain head and installs
database-level triggers that make ``audit_logs`` append-only.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5bfb63da55a7"
down_revision: str | None = "9f1c2a7b4d3e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHAIN_HEAD_ID = "00000000-0000-0000-0000-000000000001"


def upgrade() -> None:
    """Create the audit tables, chain head and append-only triggers."""
    op.create_table(
        "audit_chain_head",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.BigInteger(), nullable=False),
        sa.Column("last_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "audit_logs",
        sa.Column("sequence_number", sa.BigInteger(), nullable=False),
        sa.Column(
            "actor_type",
            sa.Enum("user", "bank_app", "system", name="audit_actor_type"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("bank_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("ip", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["bank_id"], ["banks.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_audit_logs_action"), "audit_logs", ["action"], unique=False)
    op.create_index(op.f("ix_audit_logs_actor_id"), "audit_logs", ["actor_id"], unique=False)
    op.create_index(op.f("ix_audit_logs_bank_id"), "audit_logs", ["bank_id"], unique=False)
    op.create_index(op.f("ix_audit_logs_hash"), "audit_logs", ["hash"], unique=False)
    op.create_index(
        op.f("ix_audit_logs_sequence_number"),
        "audit_logs",
        ["sequence_number"],
        unique=True,
    )
    op.create_index(op.f("ix_audit_logs_target_id"), "audit_logs", ["target_id"], unique=False)

    op.execute(
        f"""
        INSERT INTO audit_chain_head (id, sequence_number, last_hash)
        VALUES ('{_CHAIN_HEAD_ID}', 0, repeat('0', 64))
        ON CONFLICT (id) DO NOTHING
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION forbid_audit_log_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_logs_no_update
        BEFORE UPDATE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION forbid_audit_log_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_logs_no_delete
        BEFORE DELETE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION forbid_audit_log_mutation()
        """
    )


def downgrade() -> None:
    """Remove the audit tables, triggers and native enum."""
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete ON audit_logs")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_update ON audit_logs")
    op.execute("DROP FUNCTION IF EXISTS forbid_audit_log_mutation()")

    op.drop_index(op.f("ix_audit_logs_target_id"), table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_sequence_number"), table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_hash"), table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_bank_id"), table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_actor_id"), table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_action"), table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_table("audit_chain_head")
    sa.Enum(name="audit_actor_type").drop(op.get_bind(), checkfirst=True)
