"""add case redispatch count

Revision ID: b3f8d5a1c7e2
Revises: c9e2a4b7d6f1
Create Date: 2026-11-23 18:30:00.000000

Step 6.1 housekeeping adds a per-case watchdog counter so a lost broker publish
can be retried a bounded number of times before the case fails safe to manual
review. No PII or provider data is stored in this column.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3f8d5a1c7e2"
down_revision: str | None = "c9e2a4b7d6f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Backfill existing cases with zero redispatches and drop the default."""
    op.add_column(
        "verification_cases",
        sa.Column("redispatch_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.alter_column("verification_cases", "redispatch_count", server_default=None)


def downgrade() -> None:
    """Remove the watchdog counter."""
    op.drop_column("verification_cases", "redispatch_count")
