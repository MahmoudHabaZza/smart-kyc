"""add manual review tasks, polling notifications and history

Revision ID: d3b8a19f5c42
Revises: e2b8c4f6a1d9
Create Date: 2026-12-04 22:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d3b8a19f5c42"
down_revision: str | None = "e2b8c4f6a1d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add centralized review context and tenant scoped review records."""
    bind = op.get_bind()
    origin = postgresql.ENUM(
        "id",
        "biometric",
        "automated",
        "decision",
        "signing",
        name="review_origin",
        create_type=False,
    )
    status = postgresql.ENUM("OPEN", "RESOLVED", name="review_task_status", create_type=False)
    resolution = postgresql.ENUM(
        "APPROVED",
        "REJECTED",
        "RESUBMISSION_REQUESTED",
        name="review_resolution",
        create_type=False,
    )
    for enum in (origin, status, resolution):
        enum.create(bind, checkfirst=True)

    op.add_column("verification_cases", sa.Column("review_origin", sa.String(16), nullable=True))
    op.add_column(
        "verification_cases",
        sa.Column("review_reason_codes", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.alter_column("verification_cases", "review_reason_codes", server_default=None)

    op.create_table(
        "review_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("status", status, nullable=False, server_default="OPEN"),
        sa.Column("origin", origin, nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.Column("resolution", resolution, nullable=True),
        sa.ForeignKeyConstraint(["bank_id"], ["banks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["case_id"], ["verification_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_review_tasks_case_id", "review_tasks", ["case_id"])
    op.create_index(
        "uq_review_tasks_open_case",
        "review_tasks",
        ["case_id"],
        unique=True,
        postgresql_where=sa.text("status = 'OPEN'"),
        sqlite_where=sa.text("status = 'OPEN'"),
    )
    op.create_table(
        "review_notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("origin", origin, nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["bank_id"], ["banks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["review_tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["case_id"], ["verification_cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_review_notifications_task_id", "review_notifications", ["task_id"])
    op.create_index("ix_review_notifications_case_id", "review_notifications", ["case_id"])
    op.create_index("ix_review_notifications_bank_id", "review_notifications", ["bank_id"])
    op.create_table(
        "review_notification_receipts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("notification_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["bank_id"], ["banks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["notification_id"], ["review_notifications.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("notification_id", "user_id", name="uq_review_receipt_user"),
    )
    op.create_index(
        "ix_review_notification_receipts_notification_id",
        "review_notification_receipts",
        ["notification_id"],
    )
    op.create_index(
        "ix_review_notification_receipts_bank_id", "review_notification_receipts", ["bank_id"]
    )
    op.create_table(
        "review_actions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_user_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("reason_code", sa.String(64), nullable=False),
        sa.Column("justification", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["bank_id"], ["banks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["review_tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["case_id"], ["verification_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewer_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for table, column in (
        ("review_actions", "task_id"),
        ("review_actions", "case_id"),
        ("review_actions", "reviewer_user_id"),
    ):
        op.create_index(f"ix_review_actions_{column}", table, [column])
    op.create_index("ix_review_actions_bank_id", "review_actions", ["bank_id"])
    op.create_index("ix_review_tasks_bank_id", "review_tasks", ["bank_id"])


def downgrade() -> None:
    """Remove review records while retaining the prior case model."""
    op.drop_index("ix_review_tasks_bank_id", table_name="review_tasks")
    op.drop_index("ix_review_actions_bank_id", table_name="review_actions")
    op.drop_index("ix_review_actions_reviewer_user_id", table_name="review_actions")
    op.drop_index("ix_review_actions_case_id", table_name="review_actions")
    op.drop_index("ix_review_actions_task_id", table_name="review_actions")
    op.drop_table("review_actions")
    op.drop_index(
        "ix_review_notification_receipts_notification_id",
        table_name="review_notification_receipts",
    )
    op.drop_index(
        "ix_review_notification_receipts_bank_id", table_name="review_notification_receipts"
    )
    op.drop_table("review_notification_receipts")
    op.drop_index("ix_review_notifications_case_id", table_name="review_notifications")
    op.drop_index("ix_review_notifications_task_id", table_name="review_notifications")
    op.drop_index("ix_review_notifications_bank_id", table_name="review_notifications")
    op.drop_table("review_notifications")
    op.drop_index("uq_review_tasks_open_case", table_name="review_tasks")
    op.drop_index("ix_review_tasks_case_id", table_name="review_tasks")
    op.drop_table("review_tasks")
    op.drop_column("verification_cases", "review_reason_codes")
    op.drop_column("verification_cases", "review_origin")
    bind = op.get_bind()
    for name in ("review_resolution", "review_task_status", "review_origin"):
        sa.Enum(name=name).drop(bind, checkfirst=True)
