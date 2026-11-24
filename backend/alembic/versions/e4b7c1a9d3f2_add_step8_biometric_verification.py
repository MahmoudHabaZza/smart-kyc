"""add Step 8 biometric verification metadata

Revision ID: e4b7c1a9d3f2
Revises: d7e9b4c1a3f6
Create Date: 2026-11-24 13:00:00.000000

Step 8 adds a single encrypted selfie flow, explicit biometric stages and
per-bank confidence gates. Existing banks receive safe default thresholds so
no deployment is left with a missing configuration. Enum labels added here are
retained on downgrade for the same PostgreSQL safety reason as Step 7.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e4b7c1a9d3f2"
down_revision: str | None = "d7e9b4c1a3f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_BIOMETRIC_THRESHOLDS: dict[str, float] = {
    "selfie_quality_min_score": 0.70,
    "face_visibility_min": 0.70,
    "resolution_min": 0.70,
    "lighting_min": 0.70,
    "blur_min": 0.70,
    "position_min": 0.70,
    "presence_min": 0.70,
    "liveness_pass_min": 0.80,
    "liveness_suspicious_max": 0.40,
    "face_match_match_min": 0.80,
    "face_match_ambiguous_min": 0.60,
}

_NEW_CASE_STATUSES = ("biometric_awaiting_selfie", "biometric_verification_in_progress")
_NEW_RETRY_STAGES = ("selfie_upload",)
_NEW_STAGE_TYPES = ("selfie_upload", "biometric_result")


def upgrade() -> None:
    """Add biometric progress columns, stages and seeded per-bank thresholds."""
    for value in _NEW_CASE_STATUSES:
        op.execute(f"ALTER TYPE case_status ADD VALUE IF NOT EXISTS '{value}'")
    for value in _NEW_RETRY_STAGES:
        op.execute(f"ALTER TYPE retry_stage ADD VALUE IF NOT EXISTS '{value}'")
    for value in _NEW_STAGE_TYPES:
        op.execute(f"ALTER TYPE stage_type ADD VALUE IF NOT EXISTS '{value}'")

    op.add_column("verification_cases", sa.Column("resubmission_group", sa.String(32)))
    op.add_column("verification_cases", sa.Column("biometric_current_stage", sa.String(64)))
    op.add_column(
        "verification_cases",
        sa.Column(
            "biometric_failure_codes", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
    )
    op.add_column(
        "verification_cases",
        sa.Column("selfie_upload_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.alter_column("verification_cases", "biometric_failure_codes", server_default=None)
    op.alter_column("verification_cases", "selfie_upload_count", server_default=None)
    # One active selfie per case, across workers and restarts.
    op.execute(
        "CREATE UNIQUE INDEX uq_documents_active_selfie_per_case ON documents (case_id) "
        "WHERE kind = 'selfie' AND status = 'active'"
    )

    op.create_table(
        "biometric_thresholds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "bank_id",
            sa.Uuid(),
            sa.ForeignKey("banks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "thresholds",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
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
    op.create_index(
        op.f("ix_biometric_thresholds_bank_id"),
        "biometric_thresholds",
        ["bank_id"],
        unique=True,
    )
    op.alter_column("biometric_thresholds", "thresholds", server_default=None)

    connection = op.get_bind()
    bank_ids = connection.execute(sa.text("SELECT id FROM banks")).scalars().all()
    payload = json.dumps(_DEFAULT_BIOMETRIC_THRESHOLDS)
    for bank_id in bank_ids:
        connection.execute(
            sa.text(
                "INSERT INTO biometric_thresholds (id, bank_id, thresholds) "
                "VALUES (:id, :bank_id, :thresholds)"
            ),
            {"id": str(uuid.uuid4()), "bank_id": str(bank_id), "thresholds": payload},
        )


def downgrade() -> None:
    """Remove Step 8 tables/columns; enum labels remain for deployed safety."""
    op.execute("DROP INDEX IF EXISTS uq_documents_active_selfie_per_case")
    op.drop_index(op.f("ix_biometric_thresholds_bank_id"), table_name="biometric_thresholds")
    op.drop_table("biometric_thresholds")
    op.drop_column("verification_cases", "selfie_upload_count")
    op.drop_column("verification_cases", "biometric_failure_codes")
    op.drop_column("verification_cases", "biometric_current_stage")
    op.drop_column("verification_cases", "resubmission_group")
