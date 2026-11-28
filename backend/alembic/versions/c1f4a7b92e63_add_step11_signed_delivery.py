"""add Step 11 signed decisions and the delivery outbox

Revision ID: c1f4a7b92e63
Revises: a6d9f1c3b7e2
Create Date: 2026-11-28 20:00:00.000000

Step 11A signs every terminal decision with an environment-supplied Ed25519
key and writes one durable, tenant-scoped delivery row in the same transaction.
Legacy terminal decisions receive their session id and an eligible retry time;
manual-review decisions remain unsigned. Enum labels are kept on downgrade for
the same PostgreSQL deployment-safety reason as earlier steps.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c1f4a7b92e63"
down_revision: str | None = "a6d9f1c3b7e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DELIVERY_STATUSES = (
    "pending",
    "processing",
    "sent",
    "failed",
    "permanent_failure",
    "expired",
)
_IMMUTABILITY_FUNCTION = "fn_reject_signed_decision_mutation"
_IMMUTABILITY_TRIGGER = "trg_decisions_signed_immutable"
# Migrations must be deterministic, so this uses the documented default of
# SIGNATURE_MAX_RETRIES rather than a deployment-specific environment value.
_LEGACY_SIGNATURE_RETRY_CEILING = 5


def upgrade() -> None:
    """Add signing columns, one outbox table, and signed-row immutability."""
    op.execute("ALTER TYPE decision_outcome ADD VALUE IF NOT EXISTS 'cancelled'")
    op.execute(
        "CREATE TYPE delivery_status AS ENUM ("
        + ", ".join(f"'{s}'" for s in _DELIVERY_STATUSES)
        + ")"
    )

    op.add_column("decisions", sa.Column("payload", sa.Text(), nullable=True))
    op.add_column("decisions", sa.Column("nonce", sa.String(length=64), nullable=True))
    op.add_column("decisions", sa.Column("signing_kid", sa.String(length=64), nullable=True))
    op.add_column(
        "decisions",
        sa.Column("signature_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "decisions",
        sa.Column("signature_next_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "decisions", sa.Column("signature_error_code", sa.String(length=64), nullable=True)
    )
    op.create_index(op.f("ix_decisions_signing_kid"), "decisions", ["signing_kid"], unique=False)
    op.create_index(
        op.f("ix_decisions_signature_next_attempt_at"),
        "decisions",
        ["signature_next_attempt_at"],
        unique=False,
    )
    connection = op.get_bind()
    connection.execute(
        sa.text("ALTER TABLE decisions ALTER COLUMN signature_attempts DROP DEFAULT")
    )

    op.create_table(
        "decision_deliveries",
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
            "bank_id", sa.Uuid(), sa.ForeignKey("banks.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "decision_id",
            sa.Uuid(),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_url", sa.String(length=2048), nullable=False),
        sa.Column(
            "status",
            sa.Enum(*_DELIVERY_STATUSES, name="delivery_status", create_type=False),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status_code", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_decision_deliveries_bank_id"), "decision_deliveries", ["bank_id"], unique=False
    )
    op.create_index(
        op.f("ix_decision_deliveries_decision_id"),
        "decision_deliveries",
        ["decision_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_decision_deliveries_status"), "decision_deliveries", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_decision_deliveries_next_attempt_at"),
        "decision_deliveries",
        ["next_attempt_at"],
        unique=False,
    )
    connection.execute(sa.text("ALTER TABLE decision_deliveries ALTER COLUMN status DROP DEFAULT"))
    connection.execute(
        sa.text("ALTER TABLE decision_deliveries ALTER COLUMN attempts DROP DEFAULT")
    )

    connection.execute(
        sa.text(
            """
            UPDATE decisions AS d
            SET session_id = c.session_id
            FROM verification_cases AS c
            WHERE d.session_id IS NULL AND d.case_id = c.id
            """
        )
    )
    connection.execute(
        sa.text(
            f"""
            UPDATE decisions
            SET signature_next_attempt_at = now()
            WHERE signature IS NULL
              AND signature_next_attempt_at IS NULL
              AND signature_attempts < {_LEGACY_SIGNATURE_RETRY_CEILING}
              AND session_id IS NOT NULL
              AND decision IN ('verified', 'rejected')
            """
        )
    )

    connection.execute(
        sa.text(
            f"""
            CREATE FUNCTION {_IMMUTABILITY_FUNCTION}() RETURNS trigger AS $$
            BEGIN
                IF OLD.signature IS NOT NULL AND (
                    OLD.decision IS DISTINCT FROM NEW.decision
                    OR OLD.case_id IS DISTINCT FROM NEW.case_id
                    OR OLD.session_id IS DISTINCT FROM NEW.session_id
                    OR OLD.reason_codes IS DISTINCT FROM NEW.reason_codes
                    OR OLD.breakdown IS DISTINCT FROM NEW.breakdown
                    OR OLD.payload IS DISTINCT FROM NEW.payload
                    OR OLD.nonce IS DISTINCT FROM NEW.nonce
                    OR OLD.signature IS DISTINCT FROM NEW.signature
                    OR OLD.signing_kid IS DISTINCT FROM NEW.signing_kid
                    OR OLD.signature_algorithm IS DISTINCT FROM NEW.signature_algorithm
                    OR OLD.signed_at IS DISTINCT FROM NEW.signed_at
                    OR OLD.bank_id IS DISTINCT FROM NEW.bank_id
                ) THEN
                    RAISE EXCEPTION 'signed decisions are immutable';
                END IF;
                RETURN NEW;
            END
            $$ LANGUAGE plpgsql
            """
        )
    )
    connection.execute(
        sa.text(
            f"""
            CREATE TRIGGER {_IMMUTABILITY_TRIGGER}
            BEFORE UPDATE ON decisions
            FOR EACH ROW EXECUTE FUNCTION {_IMMUTABILITY_FUNCTION}()
            """
        )
    )


def downgrade() -> None:
    """Remove Step 11 objects while retaining enum labels for safety."""
    op.execute(f"DROP TRIGGER IF EXISTS {_IMMUTABILITY_TRIGGER} ON decisions")
    op.execute(f"DROP FUNCTION IF EXISTS {_IMMUTABILITY_FUNCTION}()")
    op.drop_index(op.f("ix_decision_deliveries_next_attempt_at"), table_name="decision_deliveries")
    op.drop_index(op.f("ix_decision_deliveries_status"), table_name="decision_deliveries")
    op.drop_index(op.f("ix_decision_deliveries_decision_id"), table_name="decision_deliveries")
    op.drop_index(op.f("ix_decision_deliveries_bank_id"), table_name="decision_deliveries")
    op.drop_table("decision_deliveries")
    op.execute("DROP TYPE IF EXISTS delivery_status")
    op.drop_index(op.f("ix_decisions_signature_next_attempt_at"), table_name="decisions")
    op.drop_index(op.f("ix_decisions_signing_kid"), table_name="decisions")
    op.drop_column("decisions", "signature_error_code")
    op.drop_column("decisions", "signature_next_attempt_at")
    op.drop_column("decisions", "signature_attempts")
    op.drop_column("decisions", "signing_kid")
    op.drop_column("decisions", "nonce")
    op.drop_column("decisions", "payload")
