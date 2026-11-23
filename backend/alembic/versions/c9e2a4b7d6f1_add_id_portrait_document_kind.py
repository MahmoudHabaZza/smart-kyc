"""add id portrait document kind

Revision ID: c9e2a4b7d6f1
Revises: 6a1c4d8e2b7f
Create Date: 2026-11-23 18:00:00.000000

Step 6.1 housekeeping reverses Step 6's decision to defer portrait extraction.
The encrypted crop is stored as a tenant-owned document with this new kind. The
PostgreSQL enum value is retained on downgrade, matching the project rule that
enum labels are never removed once deployed.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "c9e2a4b7d6f1"
down_revision: str | None = "6a1c4d8e2b7f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the new document kind used by the ID-portrait stage."""
    op.execute("ALTER TYPE document_kind ADD VALUE IF NOT EXISTS 'id_portrait'")


def downgrade() -> None:
    """Keep the enum label; later releases may still have rows using it."""
