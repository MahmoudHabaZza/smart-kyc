from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c45a91e8b732"
down_revision: str | None = "b14f22c9d730"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_outbox",
        sa.Column("outbox_seq", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "enqueued_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("bank_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("ip", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("event_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("outbox_seq"),
        sa.UniqueConstraint("id"),
    )
    op.create_index("ix_audit_outbox_enqueued_at", "audit_outbox", ["enqueued_at"])
    op.execute(
        """
        CREATE FUNCTION guard_audit_outbox_mutation() RETURNS trigger AS $$
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            RAISE EXCEPTION 'audit outbox rows are immutable';
          END IF;
          IF TG_OP = 'DELETE'
             AND current_setting('app.audit_outbox_drain', true) IS DISTINCT FROM 'on' THEN
            RAISE EXCEPTION 'audit outbox deletion requires chainer context';
          END IF;
          RETURN OLD;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER audit_outbox_guard BEFORE UPDATE OR DELETE ON audit_outbox "
        "FOR EACH ROW EXECUTE FUNCTION guard_audit_outbox_mutation()"
    )


def downgrade() -> None:
    connection = op.get_bind()
    pending = connection.execute(sa.text("SELECT count(*) FROM audit_outbox")).scalar_one()
    if pending:
        raise RuntimeError("drain audit_outbox before downgrading")
    op.drop_table("audit_outbox")
    op.execute("DROP FUNCTION guard_audit_outbox_mutation()")
