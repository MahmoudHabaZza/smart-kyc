"""add Step 7 ID verification metadata

Revision ID: d7e9b4c1a3f6
Revises: b3f8d5a1c7e2
Create Date: 2026-11-24 12:00:00.000000

Step 7 adds explicit stage labels, per-bank ID thresholds, non-sensitive ID
progress columns on each case, and an encrypted correction-history table.
PostgreSQL enum labels are retained on downgrade. The JSON/Float scoring model
from earlier steps is unchanged apart from the new per-bank gate map.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7e9b4c1a3f6"
down_revision: str | None = "b3f8d5a1c7e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_ID_THRESHOLDS: dict[str, float] = {
    "image_quality_min_score": 0.70,
    "image_blur_min": 0.70,
    "image_resolution_min": 0.70,
    "image_brightness_min": 0.70,
    "image_contrast_min": 0.70,
    "document_visibility_min": 0.70,
    "document_completeness_min": 0.70,
    "ocr_min_confidence": 0.70,
    "forgery_risk_max": 0.50,
    "portrait_detection_min_confidence": 0.70,
}

_NEW_STAGES = (
    "ocr_extraction",
    "data_comparison",
    "forgery_detection",
    "portrait_extraction",
    "id_result",
)


def upgrade() -> None:
    """Add stage labels, threshold storage, progress fields and corrections."""
    for value in _NEW_STAGES:
        op.execute(f"ALTER TYPE stage_type ADD VALUE IF NOT EXISTS '{value}'")

    op.add_column(
        "scoring_configs",
        sa.Column("id_thresholds", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )
    op.get_bind().execute(
        sa.text("UPDATE scoring_configs SET id_thresholds = :thresholds"),
        {"thresholds": json.dumps(_DEFAULT_ID_THRESHOLDS)},
    )
    op.alter_column("scoring_configs", "id_thresholds", server_default=None)

    op.add_column("verification_cases", sa.Column("id_current_stage", sa.String(64)))
    op.add_column(
        "verification_cases",
        sa.Column("id_failure_codes", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "verification_cases",
        sa.Column(
            "id_mismatched_fields", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
    )
    op.add_column(
        "verification_cases",
        sa.Column("id_upload_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.alter_column("verification_cases", "id_failure_codes", server_default=None)
    op.alter_column("verification_cases", "id_mismatched_fields", server_default=None)
    op.alter_column("verification_cases", "id_upload_count", server_default=None)

    op.create_table(
        "personal_info_corrections",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "bank_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("banks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "case_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("verification_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("reason_code", sa.String(64)),
        sa.Column("changed_fields", sa.JSON(), nullable=False),
        sa.Column("previous_values", sa.Text(), nullable=False),
        sa.Column("corrected_values", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("case_id", "version", name="uq_personal_info_correction_version"),
    )
    op.create_index(
        op.f("ix_personal_info_corrections_case_id"),
        "personal_info_corrections",
        ["case_id"],
    )
    op.create_index(
        op.f("ix_personal_info_corrections_bank_id"),
        "personal_info_corrections",
        ["bank_id"],
    )


def downgrade() -> None:
    """Remove Step 7 columns/table; enum labels remain for deployed safety."""
    op.drop_index(op.f("ix_personal_info_corrections_bank_id"), "personal_info_corrections")
    op.drop_index(op.f("ix_personal_info_corrections_case_id"), "personal_info_corrections")
    op.drop_table("personal_info_corrections")
    op.drop_column("verification_cases", "id_upload_count")
    op.drop_column("verification_cases", "id_mismatched_fields")
    op.drop_column("verification_cases", "id_failure_codes")
    op.drop_column("verification_cases", "id_current_stage")
    op.drop_column("scoring_configs", "id_thresholds")
