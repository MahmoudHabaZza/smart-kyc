"""remove legacy document kind

Revision ID: f4a7c2e9b1d8
Revises: c7f3a9b12e64
Create Date: 2026-11-23 13:00:00.000000

Step 5.1 retires the Step 2 ``id_image`` document kind. Existing rows are
rewritten to ``id_front`` (the Step 5 upload path already writes that value),
then the PostgreSQL enum type is rebuilt without the legacy label. Downgrade
restores the label but deliberately does NOT rewrite ``id_front`` rows back to
``id_image``: such rows are valid under both revisions, and a blind rewrite
would corrupt documents created after Step 5.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "f4a7c2e9b1d8"
down_revision: str | None = "c7f3a9b12e64"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KEPT_VALUES = ("id_front", "selfie", "extracted_portrait")
_RESTORED_VALUES = ("id_image", *_KEPT_VALUES)


def _rebuild_enum(values: tuple[str, ...], temporary_name: str) -> None:
    """Replace ``document_kind`` with an enum containing exactly ``values``."""
    labels = ", ".join(f"'{value}'" for value in values)
    op.execute(f"CREATE TYPE {temporary_name} AS ENUM ({labels})")
    op.execute(
        "ALTER TABLE documents ALTER COLUMN kind "
        f"TYPE {temporary_name} USING kind::text::{temporary_name}"
    )
    op.execute("DROP TYPE document_kind")
    op.execute(f"ALTER TYPE {temporary_name} RENAME TO document_kind")


def upgrade() -> None:
    """Fold legacy rows into ``id_front`` and drop the obsolete enum label."""
    # PostgreSQL forbids using an enum value added in an earlier migration until
    # that migration's transaction commits. Alembic runs all revisions of one
    # ``upgrade`` command in a single transaction, so operate on text here and
    # rebuild the enum from its full definition below.
    op.execute("ALTER TABLE documents ALTER COLUMN kind TYPE text")
    op.execute("UPDATE documents SET kind = 'id_front' WHERE kind = 'id_image'")
    _rebuild_enum(_KEPT_VALUES, "document_kind_step51")


def downgrade() -> None:
    """Restore the legacy label without rewriting current ``id_front`` rows."""
    _rebuild_enum(_RESTORED_VALUES, "document_kind_legacy")
