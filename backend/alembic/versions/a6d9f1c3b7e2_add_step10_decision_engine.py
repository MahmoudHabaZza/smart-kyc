"""add Step 10 scoring evaluations and decision-in-progress status

Revision ID: a6d9f1c3b7e2
Revises: f7c2a9d4b6e1
Create Date: 2026-11-28 18:30:00.000000

Step 10 introduces a pure scoring engine, one immutable evaluation per case,
and a short ``decision_in_progress`` state. Existing scoring configurations are
migrated from the Step 6 placeholder weights to the six Step 10 components and
receive validated decision floors. Enum labels remain on downgrade for the same
PostgreSQL deployment-safety reason as earlier steps.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a6d9f1c3b7e2"
down_revision: str | None = "f7c2a9d4b6e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_WEIGHTS: dict[str, float] = {
    "image_quality": 0.15,
    "ocr_confidence": 0.15,
    "data_consistency": 0.15,
    "forgery_authenticity": 0.15,
    "liveness": 0.20,
    "face_match": 0.20,
}
_OLD_WEIGHTS: dict[str, float] = {
    "image_quality": 0.10,
    "ocr": 0.15,
    "forgery": 0.15,
    "liveness": 0.20,
    "face_match": 0.25,
    "government": 0.10,
    "blacklist": 0.05,
}
_DECISION_THRESHOLDS: dict[str, dict[str, float]] = {
    "component_floors": {
        "image_quality": 0.70,
        "ocr_confidence": 0.70,
        "data_consistency": 0.70,
        "forgery_authenticity": 0.70,
        "liveness": 0.80,
        "face_match": 0.80,
    }
}


def upgrade() -> None:
    """Add decision state, evaluation history and validated scoring defaults."""
    op.execute("ALTER TYPE case_status ADD VALUE IF NOT EXISTS 'decision_in_progress'")

    op.add_column(
        "scoring_configs",
        sa.Column("decision_thresholds", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )
    op.alter_column("scoring_configs", "decision_thresholds", server_default=None)

    op.create_table(
        "score_evaluations",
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
            "case_id",
            sa.Uuid(),
            sa.ForeignKey("verification_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "outcome",
            sa.Enum(
                "verified",
                "rejected",
                "pending_manual_review",
                "resubmission_required",
                name="decision_outcome",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("overall_score", sa.Float(), nullable=False),
        sa.Column("component_scores", sa.JSON(), nullable=False),
        sa.Column("normalized_weights", sa.JSON(), nullable=False),
        sa.Column("thresholds", sa.JSON(), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("risk_indicators", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("engine_version", sa.String(32), nullable=False, server_default="1.0"),
        sa.CheckConstraint(
            "overall_score >= 0 AND overall_score <= 1", name="ck_score_evaluation_range"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", name="uq_score_evaluations_case_id"),
    )
    op.create_index(
        op.f("ix_score_evaluations_bank_id"), "score_evaluations", ["bank_id"], unique=False
    )
    op.create_index(
        op.f("ix_score_evaluations_case_id"), "score_evaluations", ["case_id"], unique=False
    )

    connection = op.get_bind()
    for column, payload in (
        ("weights", _NEW_WEIGHTS),
        ("decision_thresholds", _DECISION_THRESHOLDS),
    ):
        connection.execute(
            sa.text(f"UPDATE scoring_configs SET {column} = :payload"),
            {"payload": json.dumps(payload)},
        )
    connection.execute(
        sa.text("ALTER TABLE score_evaluations ALTER COLUMN reason_codes DROP DEFAULT"),
    )
    connection.execute(
        sa.text("ALTER TABLE score_evaluations ALTER COLUMN risk_indicators DROP DEFAULT"),
    )
    connection.execute(
        sa.text("ALTER TABLE score_evaluations ALTER COLUMN engine_version DROP DEFAULT"),
    )


def downgrade() -> None:
    """Remove Step 10 tables/columns and restore placeholder weights."""
    op.drop_index(op.f("ix_score_evaluations_case_id"), table_name="score_evaluations")
    op.drop_index(op.f("ix_score_evaluations_bank_id"), table_name="score_evaluations")
    op.drop_table("score_evaluations")
    connection = op.get_bind()
    connection.execute(
        sa.text("UPDATE scoring_configs SET weights = :payload"),
        {"payload": json.dumps(_OLD_WEIGHTS)},
    )
    op.drop_column("scoring_configs", "decision_thresholds")
