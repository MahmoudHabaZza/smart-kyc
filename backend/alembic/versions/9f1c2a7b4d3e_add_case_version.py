"""add case version

Revision ID: 9f1c2a7b4d3e
Revises: e7842d51544d
Create Date: 2026-11-22 23:05:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9f1c2a7b4d3e"
down_revision: str | None = "e7842d51544d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the optimistic-concurrency version column to verification cases."""
    op.add_column(
        "verification_cases",
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
    )


def downgrade() -> None:
    """Remove the optimistic-concurrency version column."""
    op.drop_column("verification_cases", "version")
